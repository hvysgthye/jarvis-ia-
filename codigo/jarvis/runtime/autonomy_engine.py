"""
Motor de Autonomía Conservador (`AutonomyEngine`) con Circuit-Breaker y Subordinación ADR-002 (ADR-021 / G06).

Garantías:
- Integración con `AutonomyCadenceAndIdempotencyStore` (cadencias >= 300s en N2 y >= 900s en N3,
  deduplicación persistente 24h por `step_idempotency_key`, límites de pasos y tiempo por tick).
- Circuit-breaker determinista: `CLOSED` -> `OPEN` exactamente tras `max_consecutive_failures` (2) fallos
  consecutivos -> `HALF_OPEN` tras enfriamiento -> `CLOSED` al sanar (o re-abre `OPEN` si la sonda falla).
- Subordinación estricta a `ADR-002`: bloqueo fail-closed de toda acción mutante o sensible (`is_mutating=True`)
  si no cuenta con un `HumanApprovalReceipt` válido, vigente y coincidente en alcance y clave.
"""

from dataclasses import dataclass
from enum import Enum
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
import uuid

from .autonomy_store import (
    AutonomyCadenceAndIdempotencyStore,
    AutonomyLevel,
    AutonomyPolicy,
    HeartbeatCadenceDecision,
    compute_step_idempotency_key,
)


class CircuitState(Enum):
    CLOSED = "CLOSED"
    OPEN = "OPEN"
    HALF_OPEN = "HALF_OPEN"


@dataclass(frozen=True)
class CircuitBreakerState:
    """Instantánea inmutable del estado del circuit-breaker determinista por `(workspace_id, level)`."""

    workspace_id: str
    level: AutonomyLevel
    state: CircuitState
    consecutive_failures: int
    opened_at: Optional[float]
    cooldown_seconds: float
    next_probe_at: Optional[float]


@dataclass(frozen=True)
class AutonomyCandidateAction:
    """Acción candidata evaluada durante un tick del AutonomyEngine."""

    action_id: str
    action_name: str
    workspace_id: str
    window_bucket: str
    payload_fingerprint: str = ""
    is_mutating: bool = False
    requires_human_approval: bool = False
    description: str = ""
    step_idempotency_key: Optional[str] = None

    def resolve_idempotency_key(self) -> str:
        if self.step_idempotency_key and self.step_idempotency_key.strip():
            return self.step_idempotency_key.strip()
        return compute_step_idempotency_key(
            workspace_id=self.workspace_id,
            action_name=self.action_name,
            window_bucket=self.window_bucket,
            payload_fingerprint=self.payload_fingerprint,
        )


@dataclass(frozen=True)
class HumanApprovalReceipt:
    """Comprobante verificable de confirmación humana explícita conforme a ADR-002."""

    approval_id: str
    workspace_id: str
    action_id: str
    step_idempotency_key: str
    approved_by: str
    approved: bool
    approved_at: float
    expires_at: float

    def is_valid_for(
        self,
        *,
        workspace_id: str,
        action_id: str,
        step_idempotency_key: str,
        now: float,
    ) -> bool:
        if not self.approved:
            return False
        if not isinstance(self.approved_by, str) or not self.approved_by.strip():
            return False
        if self.workspace_id != workspace_id:
            return False
        if self.action_id != action_id:
            return False
        if self.step_idempotency_key != step_idempotency_key:
            return False
        if float(now) > float(self.expires_at):
            return False
        return True


@dataclass(frozen=True)
class AutonomyActionOutcome:
    """Resultado inmutable de la evaluación/ejecución de una acción candidata."""

    action_id: str
    action_name: str
    step_idempotency_key: str
    status: str
    executed: bool
    reason: str
    error: Optional[str] = None


@dataclass(frozen=True)
class AutonomyTickReport:
    """Reporte auditable inmutable de un ciclo completo de tick del AutonomyEngine."""

    tick_id: str
    workspace_id: str
    level: AutonomyLevel
    admitted: bool
    reason: str
    cadence_decision: Optional[HeartbeatCadenceDecision]
    circuit_state: CircuitBreakerState
    outcomes: Tuple[AutonomyActionOutcome, ...]
    executed_count: int
    blocked_adr002_count: int
    duplicate_skipped_count: int
    failed_count: int
    elapsed_ms: float
    evaluated_at: float


class AutonomyEngine:
    """Orquestador conservador de ticks autónomos con circuit-breaker determinista y guardia ADR-002."""

    def __init__(
        self,
        store: AutonomyCadenceAndIdempotencyStore,
        *,
        policy: Optional[AutonomyPolicy] = None,
        max_steps_per_tick: int = 3,
        max_tick_wall_time_s: float = 10.0,
        circuit_cooldown_s: float = 600.0,
        clock: Optional[Callable[[], float]] = None,
    ) -> None:
        if int(max_steps_per_tick) < 1:
            raise ValueError("max_steps_per_tick debe ser >= 1.")
        if float(max_tick_wall_time_s) <= 0.0:
            raise ValueError("max_tick_wall_time_s debe ser > 0.")
        if float(circuit_cooldown_s) <= 0.0:
            raise ValueError("circuit_cooldown_s debe ser > 0.")

        self._store = store
        self._policy = policy or store.policy
        self._max_steps_per_tick = int(max_steps_per_tick)
        self._max_tick_wall_time_s = float(max_tick_wall_time_s)
        self._circuit_cooldown_s = float(circuit_cooldown_s)
        self._clock: Callable[[], float] = clock or time.time
        self._lock = threading.RLock()
        self._circuits: Dict[Tuple[str, AutonomyLevel], CircuitBreakerState] = {}

    def get_circuit_state(
        self,
        workspace_id: str,
        level: Optional[AutonomyLevel] = None,
        *,
        now: Optional[float] = None,
    ) -> CircuitBreakerState:
        """Retorna el estado actual del circuit-breaker (promoviendo OPEN -> HALF_OPEN si venció el cooldown)."""
        eff_level = level or self._policy.level
        ts = float(self._clock()) if now is None else float(now)
        key = (workspace_id.strip(), eff_level)

        with self._lock:
            current = self._circuits.get(key)
            if current is None:
                current = CircuitBreakerState(
                    workspace_id=workspace_id.strip(),
                    level=eff_level,
                    state=CircuitState.CLOSED,
                    consecutive_failures=0,
                    opened_at=None,
                    cooldown_seconds=self._circuit_cooldown_s,
                    next_probe_at=None,
                )
                self._circuits[key] = current
                return current

            if (
                current.state == CircuitState.OPEN
                and current.next_probe_at is not None
                and ts >= current.next_probe_at
            ):
                half_open = CircuitBreakerState(
                    workspace_id=current.workspace_id,
                    level=current.level,
                    state=CircuitState.HALF_OPEN,
                    consecutive_failures=current.consecutive_failures,
                    opened_at=current.opened_at,
                    cooldown_seconds=current.cooldown_seconds,
                    next_probe_at=current.next_probe_at,
                )
                self._circuits[key] = half_open
                return half_open
            return current

    def _transition_on_success(
        self, workspace_id: str, level: AutonomyLevel, ts: float
    ) -> CircuitBreakerState:
        key = (workspace_id, level)
        with self._lock:
            closed = CircuitBreakerState(
                workspace_id=workspace_id,
                level=level,
                state=CircuitState.CLOSED,
                consecutive_failures=0,
                opened_at=None,
                cooldown_seconds=self._circuit_cooldown_s,
                next_probe_at=None,
            )
            self._circuits[key] = closed
        self._store.record_tick_outcome(workspace_id, level, success=True, now=ts)
        return closed

    def _transition_on_failure(
        self, workspace_id: str, level: AutonomyLevel, ts: float
    ) -> CircuitBreakerState:
        key = (workspace_id, level)
        with self._lock:
            current = self._circuits.get(key)
            prev_failures = current.consecutive_failures if current is not None else 0
            was_half_open = current is not None and current.state == CircuitState.HALF_OPEN
            next_failures = prev_failures + 1

            should_open = was_half_open or (next_failures >= self._policy.max_consecutive_failures)
            if should_open:
                next_state = CircuitBreakerState(
                    workspace_id=workspace_id,
                    level=level,
                    state=CircuitState.OPEN,
                    consecutive_failures=next_failures,
                    opened_at=ts,
                    cooldown_seconds=self._circuit_cooldown_s,
                    next_probe_at=ts + self._circuit_cooldown_s,
                )
            else:
                next_state = CircuitBreakerState(
                    workspace_id=workspace_id,
                    level=level,
                    state=CircuitState.CLOSED,
                    consecutive_failures=next_failures,
                    opened_at=None,
                    cooldown_seconds=self._circuit_cooldown_s,
                    next_probe_at=None,
                )
            self._circuits[key] = next_state

        self._store.record_tick_outcome(workspace_id, level, success=False, now=ts)
        return next_state

    @staticmethod
    def _has_valid_approval(
        approvals: Sequence[HumanApprovalReceipt],
        *,
        workspace_id: str,
        action_id: str,
        step_idempotency_key: str,
        now: float,
    ) -> bool:
        return any(
            receipt.is_valid_for(
                workspace_id=workspace_id,
                action_id=action_id,
                step_idempotency_key=step_idempotency_key,
                now=now,
            )
            for receipt in approvals
        )

    def run_tick(
        self,
        workspace_id: str,
        candidates: Sequence[AutonomyCandidateAction],
        executor: Callable[[AutonomyCandidateAction], Any],
        *,
        level: Optional[AutonomyLevel] = None,
        approvals: Sequence[HumanApprovalReceipt] = (),
        now: Optional[float] = None,
    ) -> AutonomyTickReport:
        """Ejecuta un tick gobernado aplicando circuit-breaker, cadencia N2/N3, ADR-002 e idempotencia 24h."""
        ws = (workspace_id or "").strip()
        if not ws:
            raise ValueError("workspace_id no puede estar vacío.")

        eff_level = level or self._policy.level
        ts = float(self._clock()) if now is None else float(now)
        tick_start_wall = float(self._clock())
        t0_perf = time.perf_counter()
        tick_id = f"tick_{uuid.uuid4().hex[:12]}"

        # 1. Evaluar circuit-breaker (CLOSED / OPEN / HALF_OPEN tras cooldown)
        circuit = self.get_circuit_state(ws, eff_level, now=ts)
        if circuit.state == CircuitState.OPEN:
            return AutonomyTickReport(
                tick_id=tick_id,
                workspace_id=ws,
                level=eff_level,
                admitted=False,
                reason="circuit_breaker_open",
                cadence_decision=None,
                circuit_state=circuit,
                outcomes=(),
                executed_count=0,
                blocked_adr002_count=0,
                duplicate_skipped_count=0,
                failed_count=0,
                elapsed_ms=round((time.perf_counter() - t0_perf) * 1000.0, 4),
                evaluated_at=ts,
            )

        # En HALF_OPEN limpiamos el contador del store para permitir la sonda única tras cooldown
        if circuit.state == CircuitState.HALF_OPEN:
            self._store.reset_failures(ws, eff_level)

        # 2. Evaluar cadencia mínima (N0 bloqueado, N2 >= 300s, N3 >= 900s)
        cadence_decision = self._store.evaluate_and_record_tick(
            ws, eff_level, now=ts, policy=self._policy, commit_tick=True
        )
        if not cadence_decision.allowed:
            return AutonomyTickReport(
                tick_id=tick_id,
                workspace_id=ws,
                level=eff_level,
                admitted=False,
                reason=cadence_decision.reason,
                cadence_decision=cadence_decision,
                circuit_state=circuit,
                outcomes=(),
                executed_count=0,
                blocked_adr002_count=0,
                duplicate_skipped_count=0,
                failed_count=0,
                elapsed_ms=round((time.perf_counter() - t0_perf) * 1000.0, 4),
                evaluated_at=ts,
            )

        # 3. Procesar acciones candidatas respetando límites de pasos, tiempo, ADR-002 e idempotencia
        outcomes: List[AutonomyActionOutcome] = []
        executed_count = 0
        blocked_adr002_count = 0
        duplicate_skipped_count = 0
        failed_count = 0
        steps_attempted = 0

        for cand in candidates:
            idem_key = cand.resolve_idempotency_key()

            if cand.workspace_id != ws:
                outcomes.append(
                    AutonomyActionOutcome(
                        action_id=cand.action_id,
                        action_name=cand.action_name,
                        step_idempotency_key=idem_key,
                        status="BLOCKED_WORKSPACE_MISMATCH",
                        executed=False,
                        reason="Acción candidata pertenece a otro workspace.",
                    )
                )
                continue

            if eff_level == AutonomyLevel.N1_OBSERVE:
                outcomes.append(
                    AutonomyActionOutcome(
                        action_id=cand.action_id,
                        action_name=cand.action_name,
                        step_idempotency_key=idem_key,
                        status="OBSERVED_ONLY",
                        executed=False,
                        reason="Nivel N1_OBSERVE solo observa sin ejecutar efectos.",
                    )
                )
                continue

            if steps_attempted >= self._max_steps_per_tick:
                outcomes.append(
                    AutonomyActionOutcome(
                        action_id=cand.action_id,
                        action_name=cand.action_name,
                        step_idempotency_key=idem_key,
                        status="SKIPPED_STEP_LIMIT",
                        executed=False,
                        reason=f"Límite máximo de pasos por tick alcanzado ({self._max_steps_per_tick}).",
                    )
                )
                continue

            elapsed_tick_s = max(0.0, float(self._clock()) - tick_start_wall)
            if elapsed_tick_s >= self._max_tick_wall_time_s:
                outcomes.append(
                    AutonomyActionOutcome(
                        action_id=cand.action_id,
                        action_name=cand.action_name,
                        step_idempotency_key=idem_key,
                        status="SKIPPED_TIME_LIMIT",
                        executed=False,
                        reason=f"Presupuesto de tiempo por tick agotado ({elapsed_tick_s:.3f}s >= {self._max_tick_wall_time_s:.3f}s).",
                    )
                )
                continue

            # Guardia estricta ADR-002 (fail-closed)
            needs_approval = bool(
                (cand.is_mutating or cand.requires_human_approval)
                and self._policy.require_adr002_confirmation_on_mutation
            )
            if needs_approval and not self._has_valid_approval(
                approvals,
                workspace_id=ws,
                action_id=cand.action_id,
                step_idempotency_key=idem_key,
                now=ts,
            ):
                blocked_adr002_count += 1
                outcomes.append(
                    AutonomyActionOutcome(
                        action_id=cand.action_id,
                        action_name=cand.action_name,
                        step_idempotency_key=idem_key,
                        status="BLOCKED_ADR002",
                        executed=False,
                        reason="Acción mutante/sensible bloqueada fail-closed: falta HumanApprovalReceipt válido (ADR-002).",
                    )
                )
                continue

            # Deduplicación 24h por step_idempotency_key en SQLite WAL
            receipt = self._store.claim_idempotency_key(
                ws,
                idem_key,
                cand.action_name,
                eff_level,
                now=ts,
            )
            if receipt.duplicate or not receipt.accepted:
                duplicate_skipped_count += 1
                outcomes.append(
                    AutonomyActionOutcome(
                        action_id=cand.action_id,
                        action_name=cand.action_name,
                        step_idempotency_key=idem_key,
                        status="DUPLICATE_SKIPPED",
                        executed=False,
                        reason=f"Duplicado en ventana 24h ({receipt.status}).",
                    )
                )
                continue

            steps_attempted += 1
            try:
                executor(cand)
                self._store.mark_idempotency_status(idem_key, "COMPLETED")
                executed_count += 1
                outcomes.append(
                    AutonomyActionOutcome(
                        action_id=cand.action_id,
                        action_name=cand.action_name,
                        step_idempotency_key=idem_key,
                        status="EXECUTED",
                        executed=True,
                        reason="Acción ejecutada exitosamente.",
                    )
                )
            except Exception as exc:
                self._store.mark_idempotency_status(idem_key, "FAILED")
                failed_count += 1
                outcomes.append(
                    AutonomyActionOutcome(
                        action_id=cand.action_id,
                        action_name=cand.action_name,
                        step_idempotency_key=idem_key,
                        status="FAILED",
                        executed=False,
                        reason="Error durante ejecución de la acción.",
                        error=str(exc),
                    )
                )
                break

        # 4. Actualizar estado del circuit-breaker
        if failed_count > 0:
            final_circuit = self._transition_on_failure(ws, eff_level, ts)
        elif executed_count > 0 or circuit.state == CircuitState.HALF_OPEN:
            final_circuit = self._transition_on_success(ws, eff_level, ts)
        else:
            final_circuit = circuit

        return AutonomyTickReport(
            tick_id=tick_id,
            workspace_id=ws,
            level=eff_level,
            admitted=True,
            reason="tick_completed_with_failures" if failed_count > 0 else "tick_completed",
            cadence_decision=cadence_decision,
            circuit_state=final_circuit,
            outcomes=tuple(outcomes),
            executed_count=executed_count,
            blocked_adr002_count=blocked_adr002_count,
            duplicate_skipped_count=duplicate_skipped_count,
            failed_count=failed_count,
            elapsed_ms=round((time.perf_counter() - t0_perf) * 1000.0, 4),
            evaluated_at=ts,
        )
