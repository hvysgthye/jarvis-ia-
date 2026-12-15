"""
Consolidador Epistémico y Detector de Conflictos para Memory Engine 2.0 (ADR-015, ADR-018, CONST-002).

Gestiona el ciclo de validación de afirmaciones por tupla `(workspace_id, user_id)`:
- VERIFIED: afirmación confirmada explícitamente por el usuario o corroborada.
- PROVISIONAL: afirmación inferida u observada pendiente de corroboración.
- CONTESTED: conflicto activo entre dos afirmaciones incompatibles sin resolución explícita.
- SUPERSEDED: afirmación reemplazada por evidencia más reciente o confirmación explícita.
"""

from dataclasses import dataclass, replace
import os
import sqlite3
import threading
import time
from typing import Dict, List, Optional, Tuple
import uuid

from .contracts import (
    MemoryGovernanceMeta,
    MemoryProvenance,
    PrivacyClassification,
    ValidationStatus,
)


@dataclass(frozen=True)
class EpistemicClaim:
    claim_key: str
    claim_value: str
    memory_id: str
    workspace_id: str
    user_id: str
    validation_status: ValidationStatus
    provenance: MemoryProvenance
    privacy_classification: PrivacyClassification = PrivacyClassification.PRIVATE
    timestamp: float = 0.0
    confidence: float = 1.0


@dataclass(frozen=True)
class ConflictRecord:
    conflict_id: str
    workspace_id: str
    user_id: str
    claim_key: str
    existing_memory_id: str
    incoming_memory_id: str
    existing_value: str
    incoming_value: str
    detected_at: float
    resolved: bool = False


@dataclass(frozen=True)
class ConsolidationReport:
    workspace_id: str
    user_id: str
    claim_key: str
    evaluated_memory_id: str
    assigned_status: ValidationStatus
    superseded_memory_ids: Tuple[str, ...]
    contested_memory_ids: Tuple[str, ...]
    conflicts: Tuple[ConflictRecord, ...]
    reason: str


def _normalize_key(value: str) -> str:
    return " ".join((value or "").strip().lower().split())


def _normalize_value(value: str) -> str:
    return " ".join((value or "").strip().lower().split())


class MemoryConsolidator:
    """Consolida estados epistémicos y detecta/resuelve conflictos por `(workspace_id, user_id)`."""

    def __init__(self, db_path: Optional[str] = None):
        self.db_path = os.path.abspath(db_path) if db_path and db_path != ":memory:" else None
        self._lock = threading.RLock()
        # (workspace_id, user_id, normalized_claim_key) -> List[EpistemicClaim]
        self._claims_by_key: Dict[Tuple[str, str, str], List[EpistemicClaim]] = {}
        # (workspace_id, memory_id) -> MemoryGovernanceMeta
        self._governance_index: Dict[Tuple[str, str], MemoryGovernanceMeta] = {}
        # conflict_id -> ConflictRecord
        self._conflicts: Dict[str, ConflictRecord] = {}

    @staticmethod
    def _table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
        row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
            (table_name,),
        ).fetchone()
        return row is not None

    def _persist_governance_meta(self, meta: MemoryGovernanceMeta) -> None:
        if not self.db_path or not os.path.exists(self.db_path):
            return
        from .sqlite_utils import open_sqlite

        conn = open_sqlite(self.db_path, timeout=15.0)
        try:
            if not self._table_exists(conn, "memory_record_keys"):
                return
            now = meta.updated_at or time.time()
            with conn:
                existing = conn.execute(
                    "SELECT 1 FROM memory_record_keys WHERE memory_id = ? AND workspace_id = ?",
                    (meta.memory_id, meta.workspace_id),
                ).fetchone()
                if existing:
                    conn.execute(
                        """
                        UPDATE memory_record_keys
                        SET user_id = ?,
                            dek_epoch = ?,
                            privacy_classification = ?,
                            provenance = ?,
                            validation_status = ?,
                            updated_at = ?
                        WHERE memory_id = ? AND workspace_id = ?
                        """,
                        (
                            meta.user_id,
                            meta.dek_epoch,
                            meta.privacy_classification.value,
                            meta.provenance.value,
                            meta.validation_status.value,
                            now,
                            meta.memory_id,
                            meta.workspace_id,
                        ),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO memory_record_keys (
                            memory_id, workspace_id, user_id, dek_epoch,
                            privacy_classification, provenance, validation_status,
                            created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            meta.memory_id,
                            meta.workspace_id,
                            meta.user_id,
                            meta.dek_epoch,
                            meta.privacy_classification.value,
                            meta.provenance.value,
                            meta.validation_status.value,
                            now,
                            now,
                        ),
                    )
        finally:
            conn.close()

    def _persist_relation(
        self,
        *,
        workspace_id: str,
        source_memory_id: str,
        target_memory_id: str,
        relation_type: str,
        weight: float = 1.0,
    ) -> None:
        if not self.db_path or not os.path.exists(self.db_path):
            return
        from .sqlite_utils import open_sqlite

        conn = open_sqlite(self.db_path, timeout=15.0)
        try:
            if not self._table_exists(conn, "memory_relations"):
                return
            with conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO memory_relations (
                        relation_id, workspace_id, source_memory_id,
                        target_memory_id, relation_type, weight, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        f"rel_{uuid.uuid4().hex[:12]}",
                        workspace_id,
                        source_memory_id,
                        target_memory_id,
                        relation_type,
                        float(weight),
                        time.time(),
                    ),
                )
        finally:
            conn.close()

    def register_governance_meta(self, meta: MemoryGovernanceMeta) -> None:
        """Registra metadatos de gobernanza en índice local y opcionalmente en SQLite."""
        with self._lock:
            self._governance_index[(meta.workspace_id, meta.memory_id)] = meta
            self._persist_governance_meta(meta)

    def get_governance_meta(
        self, workspace_id: str, memory_id: str
    ) -> Optional[MemoryGovernanceMeta]:
        with self._lock:
            return self._governance_index.get((workspace_id, memory_id))

    def get_validation_status(
        self, workspace_id: str, memory_id: str
    ) -> Optional[ValidationStatus]:
        meta = self.get_governance_meta(workspace_id, memory_id)
        return meta.validation_status if meta is not None else None

    def consolidate_claim(
        self,
        *,
        workspace_id: str,
        user_id: str,
        memory_id: str,
        claim_key: str,
        claim_value: str,
        provenance: MemoryProvenance = MemoryProvenance.USER_EXPLICIT,
        privacy_classification: PrivacyClassification = PrivacyClassification.PRIVATE,
        timestamp: Optional[float] = None,
        explicit_supersede: bool = False,
        confidence: float = 1.0,
    ) -> ConsolidationReport:
        """Evalúa una afirmación entrante contra afirmaciones activas y asigna su estado epistémico."""
        norm_key = _normalize_key(claim_key)
        norm_val = _normalize_value(claim_value)
        if not norm_key or not norm_val:
            raise ValueError("claim_key y claim_value no pueden estar vacíos.")

        ts = time.time() if timestamp is None else float(timestamp)
        bucket_key = (workspace_id, user_id, norm_key)

        with self._lock:
            existing_list = self._claims_by_key.setdefault(bucket_key, [])
            active_claims = [
                c
                for c in existing_list
                if c.validation_status != ValidationStatus.SUPERSEDED
                and c.memory_id != memory_id
            ]

            superseded_ids: List[str] = []
            contested_ids: List[str] = []
            new_conflicts: List[ConflictRecord] = []

            if not active_claims:
                assigned = (
                    ValidationStatus.VERIFIED
                    if provenance == MemoryProvenance.USER_EXPLICIT
                    else ValidationStatus.PROVISIONAL
                )
                reason = "new_claim_registered"
            else:
                matching = [c for c in active_claims if _normalize_value(c.claim_value) == norm_val]
                conflicting = [c for c in active_claims if _normalize_value(c.claim_value) != norm_val]

                if not conflicting:
                    # Corroboración: confirma como VERIFIED si existe evidencia explícita o >= 2 fuentes
                    assigned = ValidationStatus.VERIFIED
                    for idx, claim in enumerate(existing_list):
                        if claim in matching and claim.validation_status == ValidationStatus.PROVISIONAL:
                            updated = replace(claim, validation_status=ValidationStatus.VERIFIED)
                            existing_list[idx] = updated
                            self._sync_claim_meta(updated)
                    reason = "claim_corroborated_verified"
                else:
                    newest_existing_ts = max(c.timestamp for c in conflicting)
                    can_supersede = explicit_supersede or (
                        provenance == MemoryProvenance.USER_EXPLICIT and ts > newest_existing_ts
                    )
                    if can_supersede:
                        assigned = ValidationStatus.VERIFIED
                        for idx, claim in enumerate(existing_list):
                            if claim in conflicting:
                                updated = replace(claim, validation_status=ValidationStatus.SUPERSEDED)
                                existing_list[idx] = updated
                                self._sync_claim_meta(updated)
                                superseded_ids.append(claim.memory_id)
                                self._persist_relation(
                                    workspace_id=workspace_id,
                                    source_memory_id=memory_id,
                                    target_memory_id=claim.memory_id,
                                    relation_type="SUPERSEDES",
                                )
                        reason = "superseded_by_authoritative_claim"
                    else:
                        assigned = ValidationStatus.CONTESTED
                        for idx, claim in enumerate(existing_list):
                            if claim in conflicting:
                                updated = replace(claim, validation_status=ValidationStatus.CONTESTED)
                                existing_list[idx] = updated
                                self._sync_claim_meta(updated)
                                contested_ids.append(claim.memory_id)
                                conflict = ConflictRecord(
                                    conflict_id=f"cfl_{uuid.uuid4().hex[:10]}",
                                    workspace_id=workspace_id,
                                    user_id=user_id,
                                    claim_key=norm_key,
                                    existing_memory_id=claim.memory_id,
                                    incoming_memory_id=memory_id,
                                    existing_value=claim.claim_value,
                                    incoming_value=claim_value,
                                    detected_at=ts,
                                    resolved=False,
                                )
                                self._conflicts[conflict.conflict_id] = conflict
                                new_conflicts.append(conflict)
                                self._persist_relation(
                                    workspace_id=workspace_id,
                                    source_memory_id=memory_id,
                                    target_memory_id=claim.memory_id,
                                    relation_type="CONFLICTS_WITH",
                                )
                        reason = "conflict_detected_marked_contested"

            incoming_claim = EpistemicClaim(
                claim_key=norm_key,
                claim_value=claim_value,
                memory_id=memory_id,
                workspace_id=workspace_id,
                user_id=user_id,
                validation_status=assigned,
                provenance=provenance,
                privacy_classification=privacy_classification,
                timestamp=ts,
                confidence=confidence,
            )
            existing_list.append(incoming_claim)
            self._sync_claim_meta(incoming_claim)

            return ConsolidationReport(
                workspace_id=workspace_id,
                user_id=user_id,
                claim_key=norm_key,
                evaluated_memory_id=memory_id,
                assigned_status=assigned,
                superseded_memory_ids=tuple(superseded_ids),
                contested_memory_ids=tuple(contested_ids),
                conflicts=tuple(new_conflicts),
                reason=reason,
            )

    def resolve_conflict(
        self,
        *,
        workspace_id: str,
        user_id: str,
        claim_key: str,
        winning_memory_id: str,
    ) -> ConsolidationReport:
        """Resuelve un conflicto promoviendo el recuerdo ganador a VERIFIED y los demás a SUPERSEDED."""
        norm_key = _normalize_key(claim_key)
        bucket_key = (workspace_id, user_id, norm_key)

        with self._lock:
            claims = self._claims_by_key.get(bucket_key, [])
            if not any(c.memory_id == winning_memory_id for c in claims):
                raise KeyError(
                    f"No se encontró winning_memory_id={winning_memory_id} para claim_key={norm_key}"
                )

            superseded_ids: List[str] = []
            for idx, claim in enumerate(claims):
                if claim.memory_id == winning_memory_id:
                    updated = replace(claim, validation_status=ValidationStatus.VERIFIED)
                else:
                    updated = replace(claim, validation_status=ValidationStatus.SUPERSEDED)
                    superseded_ids.append(claim.memory_id)
                    self._persist_relation(
                        workspace_id=workspace_id,
                        source_memory_id=winning_memory_id,
                        target_memory_id=claim.memory_id,
                        relation_type="SUPERSEDES",
                    )
                claims[idx] = updated
                self._sync_claim_meta(updated)

            for cfl_id, cfl in list(self._conflicts.items()):
                if (
                    cfl.workspace_id == workspace_id
                    and cfl.user_id == user_id
                    and cfl.claim_key == norm_key
                ):
                    self._conflicts[cfl_id] = replace(cfl, resolved=True)

            return ConsolidationReport(
                workspace_id=workspace_id,
                user_id=user_id,
                claim_key=norm_key,
                evaluated_memory_id=winning_memory_id,
                assigned_status=ValidationStatus.VERIFIED,
                superseded_memory_ids=tuple(superseded_ids),
                contested_memory_ids=(),
                conflicts=(),
                reason="conflict_resolved_explicitly",
            )

    def list_conflicts(
        self,
        workspace_id: str,
        *,
        user_id: Optional[str] = None,
        only_unresolved: bool = True,
    ) -> Tuple[ConflictRecord, ...]:
        with self._lock:
            results = []
            for cfl in self._conflicts.values():
                if cfl.workspace_id != workspace_id:
                    continue
                if user_id is not None and cfl.user_id != user_id:
                    continue
                if only_unresolved and cfl.resolved:
                    continue
                results.append(cfl)
            return tuple(results)

    def _sync_claim_meta(self, claim: EpistemicClaim) -> None:
        meta = MemoryGovernanceMeta(
            memory_id=claim.memory_id,
            workspace_id=claim.workspace_id,
            user_id=claim.user_id,
            provenance=claim.provenance,
            privacy_classification=claim.privacy_classification,
            validation_status=claim.validation_status,
            updated_at=claim.timestamp or time.time(),
        )
        self._governance_index[(claim.workspace_id, claim.memory_id)] = meta
        self._persist_governance_meta(meta)
