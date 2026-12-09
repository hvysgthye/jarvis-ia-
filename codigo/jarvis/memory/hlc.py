"""
Reloj Lógico Híbrido (HLC) y Reconciliador Determinista de Conflictos (ADR-025 / Etapa 13.2).

Garantías:
- Contratos 100% inmutables (`@dataclass(frozen=True)` y `Enum`):
  `HybridLogicalClock`, `ClockDriftViolationError`, `ConflictResolutionOutcome`,
  `ConflictRecord`, `ReplicatedClaimState`, `ReconciliationResult`.
- `HLCClockManager` thread-safe con generación local (`tick`) y fusión remota (`receive`)
  rechazando saltos de reloj físico excesivos (`max_clock_drift_ms`, default 60,000 ms).
- `DeterministicConflictResolver`:
  1. Prioridad absoluta de `TombstoneRecord` (`ADR-016` / `ADR-023`), ejecutando `hard_delete`
     y bloqueando cualquier intento de resurrección.
  2. Consolidación causal cuando existe autoridad `USER_EXPLICIT` ordenada por HLC.
  3. Marcación explícita `CONTESTED` con emisión de `ConflictRecord` ante ediciones
     concurrentes sin autoridad explícita.
  4. Orden total determinista sobre `(physical_ms, logical_counter, device_id)` garantizando
     convergencia idéntica sin importar el orden de llegada de los deltas.
"""

from dataclasses import dataclass, replace
from enum import Enum
import threading
import time
from typing import Dict, List, Optional, Sequence, Tuple
import uuid

from .consolidator import MemoryConsolidator
from .contracts import MemoryProvenance, PrivacyClassification, ValidationStatus
from .governance import MemoryGovernanceController, TombstoneRecord

DEFAULT_MAX_CLOCK_DRIFT_MS = 60_000


class ClockDriftViolationError(ValueError):
    """Error fail-closed cuando un HLC remoto excede la deriva física máxima permitida."""

    def __init__(
        self,
        message: str,
        *,
        remote_physical_ms: int = 0,
        local_physical_ms: int = 0,
        max_clock_drift_ms: int = DEFAULT_MAX_CLOCK_DRIFT_MS,
    ) -> None:
        super().__init__(message)
        self.remote_physical_ms = remote_physical_ms
        self.local_physical_ms = local_physical_ms
        self.max_clock_drift_ms = max_clock_drift_ms


class ConflictResolutionOutcome(str, Enum):
    """Resultado determinista de reconciliación causal sobre un registro o tombstone."""

    APPLIED = "APPLIED"
    TOMBSTONE_PURGED = "TOMBSTONE_PURGED"
    CONTESTED = "CONTESTED"
    IGNORED_STALE = "IGNORED_STALE"


@dataclass(frozen=True)
class HybridLogicalClock:
    """Marca causal inmutable `(physical_ms, logical_counter, device_id)` con orden total determinista."""

    physical_ms: int
    logical_counter: int
    device_id: str

    def __post_init__(self) -> None:
        if int(self.physical_ms) < 0:
            raise ValueError("physical_ms debe ser >= 0.")
        if int(self.logical_counter) < 0:
            raise ValueError("logical_counter debe ser >= 0.")
        if not isinstance(self.device_id, str) or not self.device_id.strip():
            raise ValueError("device_id no puede estar vacío.")

    def sort_key(self) -> Tuple[int, int, str]:
        return (int(self.physical_ms), int(self.logical_counter), self.device_id)

    def __lt__(self, other: object) -> bool:
        if not isinstance(other, HybridLogicalClock):
            return NotImplemented
        return self.sort_key() < other.sort_key()

    def __le__(self, other: object) -> bool:
        if not isinstance(other, HybridLogicalClock):
            return NotImplemented
        return self.sort_key() <= other.sort_key()

    def __gt__(self, other: object) -> bool:
        if not isinstance(other, HybridLogicalClock):
            return NotImplemented
        return self.sort_key() > other.sort_key()

    def __ge__(self, other: object) -> bool:
        if not isinstance(other, HybridLogicalClock):
            return NotImplemented
        return self.sort_key() >= other.sort_key()


@dataclass(frozen=True)
class ConflictRecord:
    """Registro inmutable de conflicto epistémico detectado durante reconciliación HLC."""

    conflict_id: str
    workspace_id: str
    claim_key: str
    local_memory_id: str
    remote_memory_id: str
    local_hlc: HybridLogicalClock
    remote_hlc: HybridLogicalClock
    status: ConflictResolutionOutcome
    detected_at_utc: float


@dataclass(frozen=True)
class ReplicatedClaimState:
    """Estado inmutable de una afirmación replicable etiquetada con HLC."""

    memory_id: str
    workspace_id: str
    user_id: str
    claim_key: str
    claim_value: str
    provenance: MemoryProvenance
    hlc: HybridLogicalClock
    privacy_classification: PrivacyClassification = PrivacyClassification.PRIVATE
    validation_status: ValidationStatus = ValidationStatus.PROVISIONAL


@dataclass(frozen=True)
class ReconciliationResult:
    """Resultado auditable e inmutable de aplicar un cambio remoto o tombstone."""

    outcome: ConflictResolutionOutcome
    workspace_id: str
    claim_key: str
    winning_memory_id: Optional[str]
    conflict_record: Optional[ConflictRecord] = None
    detail: str = ""


class HLCClockManager:
    """Motor thread-safe de Reloj Lógico Híbrido (tick local y fusión remota acotada)."""

    def __init__(
        self,
        device_id: str,
        *,
        initial_physical_ms: int = 0,
        initial_logical: int = 0,
        max_clock_drift_ms: int = DEFAULT_MAX_CLOCK_DRIFT_MS,
    ) -> None:
        if not isinstance(device_id, str) or not device_id.strip():
            raise ValueError("device_id no puede estar vacío.")
        if int(max_clock_drift_ms) < 0:
            raise ValueError("max_clock_drift_ms debe ser >= 0.")
        self.device_id = device_id.strip()
        self.max_clock_drift_ms = int(max_clock_drift_ms)
        self._lock = threading.RLock()
        self._current = HybridLogicalClock(
            physical_ms=int(initial_physical_ms),
            logical_counter=int(initial_logical),
            device_id=self.device_id,
        )

    def current(self) -> HybridLogicalClock:
        with self._lock:
            return self._current

    def tick(self, now_ms: Optional[int] = None) -> HybridLogicalClock:
        """Avanza el HLC para un evento local."""
        pt = int(time.time() * 1000) if now_ms is None else int(now_ms)
        with self._lock:
            last = self._current
            if pt > last.physical_ms:
                next_hlc = HybridLogicalClock(
                    physical_ms=pt,
                    logical_counter=0,
                    device_id=self.device_id,
                )
            else:
                next_hlc = HybridLogicalClock(
                    physical_ms=last.physical_ms,
                    logical_counter=last.logical_counter + 1,
                    device_id=self.device_id,
                )
            self._current = next_hlc
            return next_hlc

    def receive(
        self,
        remote_hlc: HybridLogicalClock,
        now_ms: Optional[int] = None,
        *,
        max_clock_drift_ms: Optional[int] = None,
    ) -> HybridLogicalClock:
        """Fusiona un HLC remoto rechazando saltos físicos excesivos (`ClockDriftViolationError`)."""
        pt = int(time.time() * 1000) if now_ms is None else int(now_ms)
        drift_limit = self.max_clock_drift_ms if max_clock_drift_ms is None else int(max_clock_drift_ms)
        if drift_limit < 0:
            raise ValueError("max_clock_drift_ms debe ser >= 0.")

        if (remote_hlc.physical_ms - pt) > drift_limit:
            raise ClockDriftViolationError(
                f"Deriva de reloj físico excesiva en HLC remoto de '{remote_hlc.device_id}': "
                f"remote={remote_hlc.physical_ms}ms vs local={pt}ms (límite={drift_limit}ms).",
                remote_physical_ms=remote_hlc.physical_ms,
                local_physical_ms=pt,
                max_clock_drift_ms=drift_limit,
            )

        with self._lock:
            last = self._current
            l_new = max(last.physical_ms, remote_hlc.physical_ms, pt)
            if l_new == last.physical_ms and l_new == remote_hlc.physical_ms:
                c_new = max(last.logical_counter, remote_hlc.logical_counter) + 1
            elif l_new == last.physical_ms:
                c_new = last.logical_counter + 1
            elif l_new == remote_hlc.physical_ms:
                c_new = remote_hlc.logical_counter + 1
            else:
                c_new = 0

            next_hlc = HybridLogicalClock(
                physical_ms=l_new,
                logical_counter=c_new,
                device_id=self.device_id,
            )
            self._current = next_hlc
            return next_hlc


def _norm_key(value: str) -> str:
    return " ".join((value or "").strip().lower().split())


def _norm_val(value: str) -> str:
    return " ".join((value or "").strip().lower().split())


class DeterministicConflictResolver:
    """
    Reconciliador determinista independiente del orden de llegada de deltas E2EE (ADR-025 §4).

    Reglas:
    1. Prioridad absoluta de tombstones (`ADR-016`): un `TombstoneRecord` purga el `memory_id`
       mediante `MemoryGovernanceController.hard_delete()` (si está adjunto) y bloquea
       cualquier intento futuro de resurrección.
    2. `USER_EXPLICIT` con mayor orden HLC `(physical_ms, logical_counter, device_id)`
       prevalece causalmente sobre valores anteriores.
    3. Ediciones conflictivas sin autoridad `USER_EXPLICIT` quedan marcadas como `CONTESTED`
       emitiendo un `ConflictRecord` determinista (ordenado por HLC para desempate idéntico).
    """

    def __init__(
        self,
        *,
        governance_controller: Optional[MemoryGovernanceController] = None,
        consolidator: Optional[MemoryConsolidator] = None,
    ) -> None:
        self._governance = governance_controller
        self._consolidator = consolidator
        self._lock = threading.RLock()
        # (workspace_id, memory_id) -> TombstoneRecord
        self._tombstones: Dict[Tuple[str, str], TombstoneRecord] = {}
        # (workspace_id, user_id, norm_claim_key) -> Dict[memory_id, ReplicatedClaimState]
        self._claims: Dict[Tuple[str, str, str], Dict[str, ReplicatedClaimState]] = {}
        # conflict_id -> ConflictRecord
        self._conflicts: Dict[str, ConflictRecord] = {}

    def is_tombstoned(self, workspace_id: str, memory_id: str) -> bool:
        with self._lock:
            return (workspace_id, memory_id) in self._tombstones

    def apply_tombstone(
        self,
        tombstone: TombstoneRecord,
        *,
        witness_strings: Sequence[str] = (),
    ) -> ReconciliationResult:
        """Aplica un tombstone con prioridad absoluta, ejecutando `hard_delete` físico si aplica."""
        with self._lock:
            self._tombstones[(tombstone.workspace_id, tombstone.memory_id)] = tombstone

            removed_keys: List[str] = []
            for bucket_key, bucket in list(self._claims.items()):
                if bucket_key[0] == tombstone.workspace_id and tombstone.memory_id in bucket:
                    bucket.pop(tombstone.memory_id, None)
                    removed_keys.append(bucket_key[2])

            if self._governance is not None:
                self._governance.hard_delete(
                    tombstone.workspace_id,
                    tombstone.memory_id,
                    epoch=tombstone.epoch,
                    witness_strings=witness_strings,
                )

            return ReconciliationResult(
                outcome=ConflictResolutionOutcome.TOMBSTONE_PURGED,
                workspace_id=tombstone.workspace_id,
                claim_key=removed_keys[0] if removed_keys else "",
                winning_memory_id=None,
                conflict_record=None,
                detail=f"Tombstone aplicado con prioridad absoluta para memory_id={tombstone.memory_id}.",
            )

    def reconcile_claim(
        self,
        incoming: ReplicatedClaimState,
        *,
        detected_at_utc: Optional[float] = None,
    ) -> ReconciliationResult:
        """Reconcilia un estado remoto/local manteniendo convergencia idéntica sin importar el orden."""
        if incoming.privacy_classification == PrivacyClassification.LOCAL_ONLY:
            raise ValueError("Violación ADR-015: registro LOCAL_ONLY no puede entrar a reconciliación sync.")

        norm_key = _norm_key(incoming.claim_key)
        norm_val = _norm_val(incoming.claim_value)
        if not norm_key or not norm_val:
            raise ValueError("claim_key y claim_value no pueden estar vacíos.")

        ts = time.time() if detected_at_utc is None else float(detected_at_utc)
        bucket_key = (incoming.workspace_id, incoming.user_id, norm_key)

        with self._lock:
            # 1. Regla anti-resurrección (ADR-016 / ADR-023): tombstone siempre gana.
            if (incoming.workspace_id, incoming.memory_id) in self._tombstones:
                return ReconciliationResult(
                    outcome=ConflictResolutionOutcome.TOMBSTONE_PURGED,
                    workspace_id=incoming.workspace_id,
                    claim_key=norm_key,
                    winning_memory_id=None,
                    conflict_record=None,
                    detail=f"Resurrección bloqueada: memory_id={incoming.memory_id} posee tombstone vigente.",
                )

            bucket = self._claims.setdefault(bucket_key, {})
            active = [
                c
                for c in bucket.values()
                if c.validation_status != ValidationStatus.SUPERSEDED
                and c.memory_id != incoming.memory_id
            ]

            if not active:
                initial_status = (
                    ValidationStatus.VERIFIED
                    if incoming.provenance == MemoryProvenance.USER_EXPLICIT
                    else ValidationStatus.PROVISIONAL
                )
                stored = replace(incoming, claim_key=norm_key, validation_status=initial_status)
                bucket[stored.memory_id] = stored
                self._sync_consolidator(stored)
                return ReconciliationResult(
                    outcome=ConflictResolutionOutcome.APPLIED,
                    workspace_id=incoming.workspace_id,
                    claim_key=norm_key,
                    winning_memory_id=stored.memory_id,
                    detail="Primer estado activo registrado para claim_key.",
                )

            conflicting = [c for c in active if _norm_val(c.claim_value) != norm_val]
            if not conflicting:
                # Mismo valor: actualizar si llega un HLC mayor, o marcar VERIFIED por corroboración.
                newest = max(active, key=lambda c: c.hlc.sort_key())
                if incoming.hlc.sort_key() <= newest.hlc.sort_key() and incoming.memory_id in bucket:
                    return ReconciliationResult(
                        outcome=ConflictResolutionOutcome.IGNORED_STALE,
                        workspace_id=incoming.workspace_id,
                        claim_key=norm_key,
                        winning_memory_id=newest.memory_id,
                        detail="Estado idéntico con HLC anterior ignorado.",
                    )
                stored = replace(incoming, claim_key=norm_key, validation_status=ValidationStatus.VERIFIED)
                bucket[stored.memory_id] = stored
                self._sync_consolidator(stored)
                winner = max(
                    (c for c in bucket.values() if c.validation_status != ValidationStatus.SUPERSEDED),
                    key=lambda c: c.hlc.sort_key(),
                )
                return ReconciliationResult(
                    outcome=ConflictResolutionOutcome.APPLIED,
                    workspace_id=incoming.workspace_id,
                    claim_key=norm_key,
                    winning_memory_id=winner.memory_id,
                    detail="Valor corroborado y consolidado como VERIFIED.",
                )

            # Hay conflicto real de valores sobre el mismo claim_key.
            # Si existe autoridad USER_EXPLICIT, el HLC total mayor gana causalmente (independiente del orden de llegada).
            all_candidates = conflicting + [incoming]
            explicit_candidates = [
                c for c in all_candidates if c.provenance == MemoryProvenance.USER_EXPLICIT
            ]

            if explicit_candidates:
                winner = max(explicit_candidates, key=lambda c: c.hlc.sort_key())
                if winner.memory_id == incoming.memory_id:
                    for old in conflicting:
                        bucket[old.memory_id] = replace(old, validation_status=ValidationStatus.SUPERSEDED)
                    stored = replace(incoming, claim_key=norm_key, validation_status=ValidationStatus.VERIFIED)
                    bucket[stored.memory_id] = stored
                    self._sync_consolidator(stored, explicit_supersede=True)
                    return ReconciliationResult(
                        outcome=ConflictResolutionOutcome.APPLIED,
                        workspace_id=incoming.workspace_id,
                        claim_key=norm_key,
                        winning_memory_id=stored.memory_id,
                        detail="Actualización USER_EXPLICIT con HLC mayor consolidada.",
                    )
                # El entrante tiene HLC menor (o carece de autoridad frente a un USER_EXPLICIT más nuevo).
                bucket[incoming.memory_id] = replace(
                    incoming, claim_key=norm_key, validation_status=ValidationStatus.SUPERSEDED
                )
                return ReconciliationResult(
                    outcome=ConflictResolutionOutcome.IGNORED_STALE,
                    workspace_id=incoming.workspace_id,
                    claim_key=norm_key,
                    winning_memory_id=winner.memory_id,
                    detail="Delta obsoleto ignorado frente a estado USER_EXPLICIT con HLC superior.",
                )

            # Ediciones concurrentes sin autoridad USER_EXPLICIT -> CONTESTED + ConflictRecord determinista.
            for old in conflicting:
                bucket[old.memory_id] = replace(old, validation_status=ValidationStatus.CONTESTED)
            stored = replace(incoming, claim_key=norm_key, validation_status=ValidationStatus.CONTESTED)
            bucket[stored.memory_id] = stored

            ordered = sorted(
                (c for c in bucket.values() if c.validation_status == ValidationStatus.CONTESTED),
                key=lambda c: c.hlc.sort_key(),
            )
            primary = ordered[-1]
            secondary = ordered[0]
            pair_seed = f"{incoming.workspace_id}|{norm_key}|{secondary.memory_id}|{primary.memory_id}"
            conflict_id = f"cfl_{uuid.uuid5(uuid.NAMESPACE_OID, pair_seed).hex[:12]}"
            conflict_rec = ConflictRecord(
                conflict_id=conflict_id,
                workspace_id=incoming.workspace_id,
                claim_key=norm_key,
                local_memory_id=secondary.memory_id,
                remote_memory_id=primary.memory_id,
                local_hlc=secondary.hlc,
                remote_hlc=primary.hlc,
                status=ConflictResolutionOutcome.CONTESTED,
                detected_at_utc=ts,
            )
            self._conflicts[conflict_id] = conflict_rec
            self._sync_consolidator(stored)

            return ReconciliationResult(
                outcome=ConflictResolutionOutcome.CONTESTED,
                workspace_id=incoming.workspace_id,
                claim_key=norm_key,
                winning_memory_id=primary.memory_id,
                conflict_record=conflict_rec,
                detail="Ediciones concurrentes sin autoridad explícita marcadas como CONTESTED.",
            )

    def _sync_consolidator(
        self,
        state: ReplicatedClaimState,
        *,
        explicit_supersede: bool = False,
    ) -> None:
        if self._consolidator is None:
            return
        self._consolidator.consolidate_claim(
            workspace_id=state.workspace_id,
            user_id=state.user_id,
            memory_id=state.memory_id,
            claim_key=state.claim_key,
            claim_value=state.claim_value,
            provenance=state.provenance,
            privacy_classification=state.privacy_classification,
            timestamp=state.hlc.physical_ms / 1000.0,
            explicit_supersede=explicit_supersede,
        )

    def get_active_claims(
        self,
        workspace_id: str,
        user_id: str,
        claim_key: str,
    ) -> Tuple[ReplicatedClaimState, ...]:
        """Retorna afirmaciones activas ordenadas deterministamente por `(physical_ms, logical_counter, device_id)`."""
        norm_key = _norm_key(claim_key)
        with self._lock:
            bucket = self._claims.get((workspace_id, user_id, norm_key), {})
            active = [c for c in bucket.values() if c.validation_status != ValidationStatus.SUPERSEDED]
            active.sort(key=lambda c: c.hlc.sort_key())
            return tuple(active)

    def get_canonical_winner(
        self,
        workspace_id: str,
        user_id: str,
        claim_key: str,
    ) -> Optional[ReplicatedClaimState]:
        active = self.get_active_claims(workspace_id, user_id, claim_key)
        return active[-1] if active else None

    def list_conflicts(self, workspace_id: Optional[str] = None) -> Tuple[ConflictRecord, ...]:
        with self._lock:
            items = [
                c for c in self._conflicts.values() if workspace_id is None or c.workspace_id == workspace_id
            ]
            items.sort(key=lambda c: (c.remote_hlc.sort_key(), c.conflict_id))
            return tuple(items)


__all__ = [
    "ClockDriftViolationError",
    "ConflictRecord",
    "ConflictResolutionOutcome",
    "DEFAULT_MAX_CLOCK_DRIFT_MS",
    "DeterministicConflictResolver",
    "HLCClockManager",
    "HybridLogicalClock",
    "ReconciliationResult",
    "ReplicatedClaimState",
]
