"""
Servicio de Telemetría, Aprobaciones Humanas (ADR-002) y Auditoría de Borrado para el Cockpit (ADR-026 / G14).

Garantías:
- Contratos 100% inmutables (`@dataclass(frozen=True)` y `Enum`) con 0 ciclos Tarjan SCC.
- Aislamiento estricto por `(workspace_id, user_id)` en presupuesto (`BudgetSnapshot`),
  aprobaciones humanas (`ADR-002`) y auditoría de borrado físico (`DeletionVerificationReport`).
- Deduplicación fail-closed por `X-Idempotency-Key` y rechazo determinista de aprobaciones
  expiradas, ya resueltas o de otro workspace/usuario.
- Cero exposición de texto eliminado, secretos o PII en reportes de auditoría de borrado.
"""

from collections import OrderedDict, deque
from dataclasses import dataclass, replace
from enum import Enum
import threading
import time
from typing import Optional, Sequence, Tuple
import uuid

from jarvis.agents.contracts import BudgetSnapshot, ToolExecutionTrace
from jarvis.gateway.intelligence_gateway import sanitize_secrets
from jarvis.memory.contracts import DeletionVerificationReport


class ApprovalStatus(str, Enum):
    """Estados del ciclo de vida de una aprobación humana ADR-002 en el Cockpit."""

    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"


class CockpitSecurityError(PermissionError):
    """Error fail-closed ante accesos cruzados de workspace o usuario en telemetría/aprobaciones."""


class ApprovalNotFoundError(KeyError):
    """Error lanzado cuando `action_id` no existe en la cola de aprobaciones."""


class ApprovalConflictError(RuntimeError):
    """Error lanzado ante expiración, re-resolución o colisión de `X-Idempotency-Key`."""


@dataclass(frozen=True)
class MissionBudgetTelemetry:
    """Instantánea inmutable de presupuesto Swarm 2.0 aislada por `(workspace_id, user_id)`."""

    mission_id: str
    workspace_id: str
    user_id: str
    max_tokens: int
    committed_tokens: int
    reserved_tokens: int
    remaining_tokens: int
    max_cost_usd: float
    committed_cost_usd: float
    reserved_cost_usd: float
    remaining_cost_usd: float
    max_steps: int
    committed_steps: int
    reserved_steps: int
    remaining_steps: int
    max_wall_time_s: float
    elapsed_wall_time_s: float
    remaining_wall_time_s: float
    active_reservations: int
    aborted_branches: Tuple[str, ...]
    exhausted: bool
    captured_at: float


@dataclass(frozen=True)
class PendingApprovalEntry:
    """Solicitud inmutable de aprobación humana ADR-002 pendiente o resuelta."""

    action_id: str
    workspace_id: str
    user_id: str
    action_type: str
    description: str
    step_idempotency_key: str
    created_at: float
    expires_at: float
    status: ApprovalStatus = ApprovalStatus.PENDING


@dataclass(frozen=True)
class ApprovalAuditRecord:
    """Registro auditable inmutable de resolución de aprobación humana ADR-002."""

    audit_id: str
    action_id: str
    workspace_id: str
    user_id: str
    approved_by: str
    decision: ApprovalStatus
    reason: str
    idempotency_key: str
    execution_outcome: str
    decided_at: float
    deduplicated: bool = False


@dataclass(frozen=True)
class DeletionAuditEntry:
    """Metadatos estrictos (0 texto eliminado / 0 PII) de `DeletionVerificationReport` (ADR-016)."""

    audit_id: str
    memory_id: str
    workspace_id: str
    user_id: str
    dek_rotated_or_destroyed: bool
    secure_delete_enabled: bool
    fts5_purged: bool
    wal_checkpoint_truncated: bool
    tombstone_emitted: bool
    tombstone_epoch: int
    deleted_at: float
    verified_clean: bool
    recorded_at: float


def _require_non_empty(value: str, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} es obligatorio y no puede estar vacío.")
    cleaned = value.strip()
    if any(ch in cleaned for ch in ("\n", "\r", "\x00")):
        raise CockpitSecurityError(f"{field_name} contiene caracteres de control no permitidos.")
    return cleaned


class CockpitTelemetryService:
    """Servicio thread-safe de telemetría de presupuesto, aprobaciones ADR-002 y auditoría de borrado."""

    def __init__(
        self,
        *,
        max_budgets: int = 2000,
        max_approvals: int = 2000,
        max_audit_entries: int = 5000,
    ) -> None:
        self._lock = threading.RLock()
        self._max_budgets = max(10, int(max_budgets))
        self._max_approvals = max(10, int(max_approvals))
        self._max_audit_entries = max(10, int(max_audit_entries))
        # (workspace_id, user_id, mission_id) -> MissionBudgetTelemetry (acotado LRU)
        self._budgets: "OrderedDict[Tuple[str, str, str], MissionBudgetTelemetry]" = OrderedDict()
        # action_id -> PendingApprovalEntry (acotado LRU)
        self._approvals: "OrderedDict[str, PendingApprovalEntry]" = OrderedDict()
        # Registro auditable acotado de resoluciones ADR-002
        self._approval_audit_log: "deque[ApprovalAuditRecord]" = deque(maxlen=self._max_audit_entries)
        # (workspace_id, user_id, idempotency_key) -> ApprovalAuditRecord (acotado LRU)
        self._idempotency_index: "OrderedDict[Tuple[str, str, str], ApprovalAuditRecord]" = OrderedDict()
        # Registro auditable acotado de pruebas de borrado (solo metadatos, 0 contenido)
        self._deletion_audit_log: "deque[DeletionAuditEntry]" = deque(maxlen=self._max_audit_entries)
        # Registro auditable acotado de trazas de herramientas gobernadas (ADR-031)
        self._tool_trace_log: "deque[ToolExecutionTrace]" = deque(maxlen=self._max_audit_entries)

    def record_budget_snapshot(
        self,
        *,
        workspace_id: str,
        user_id: str,
        snapshot: BudgetSnapshot,
        aborted_branches: Sequence[str] = (),
    ) -> MissionBudgetTelemetry:
        ws = _require_non_empty(workspace_id, "workspace_id")
        uid = _require_non_empty(user_id, "user_id")
        clean_branches = tuple(sanitize_secrets(str(b)) for b in aborted_branches)

        entry = MissionBudgetTelemetry(
            mission_id=snapshot.mission_id,
            workspace_id=ws,
            user_id=uid,
            max_tokens=int(snapshot.spec.max_tokens),
            committed_tokens=int(snapshot.committed_tokens),
            reserved_tokens=int(snapshot.reserved_tokens),
            remaining_tokens=int(snapshot.remaining_tokens),
            max_cost_usd=float(snapshot.spec.max_cost_usd),
            committed_cost_usd=float(snapshot.committed_cost_usd),
            reserved_cost_usd=float(snapshot.reserved_cost_usd),
            remaining_cost_usd=float(snapshot.remaining_cost_usd),
            max_steps=int(snapshot.spec.max_steps),
            committed_steps=int(snapshot.committed_steps),
            reserved_steps=int(snapshot.reserved_steps),
            remaining_steps=int(snapshot.remaining_steps),
            max_wall_time_s=float(snapshot.spec.max_wall_time_s),
            elapsed_wall_time_s=float(snapshot.elapsed_wall_time_s),
            remaining_wall_time_s=float(snapshot.remaining_wall_time_s),
            active_reservations=int(snapshot.active_reservations),
            aborted_branches=clean_branches,
            exhausted=bool(snapshot.exhausted),
            captured_at=float(snapshot.captured_at),
        )
        with self._lock:
            key = (ws, uid, snapshot.mission_id)
            self._budgets[key] = entry
            self._budgets.move_to_end(key)
            while len(self._budgets) > self._max_budgets:
                self._budgets.popitem(last=False)
        return entry

    def list_budgets(
        self,
        *,
        workspace_id: str,
        user_id: str,
        mission_id: Optional[str] = None,
    ) -> Tuple[MissionBudgetTelemetry, ...]:
        ws = _require_non_empty(workspace_id, "workspace_id")
        uid = _require_non_empty(user_id, "user_id")
        with self._lock:
            items = [
                b
                for (b_ws, b_uid, b_mid), b in self._budgets.items()
                if b_ws == ws and b_uid == uid and (mission_id is None or b_mid == mission_id)
            ]
        items.sort(key=lambda b: (b.captured_at, b.mission_id), reverse=True)
        return tuple(items)

    def register_pending_approval(
        self,
        *,
        action_id: str,
        workspace_id: str,
        user_id: str,
        action_type: str,
        description: str,
        step_idempotency_key: str,
        ttl_seconds: float = 300.0,
        now: Optional[float] = None,
    ) -> PendingApprovalEntry:
        aid = _require_non_empty(action_id, "action_id")
        ws = _require_non_empty(workspace_id, "workspace_id")
        uid = _require_non_empty(user_id, "user_id")
        atype = _require_non_empty(action_type, "action_type")
        skey = _require_non_empty(step_idempotency_key, "step_idempotency_key")
        if float(ttl_seconds) <= 0.0:
            raise ValueError("ttl_seconds debe ser > 0.")

        ts = time.time() if now is None else float(now)
        entry = PendingApprovalEntry(
            action_id=aid,
            workspace_id=ws,
            user_id=uid,
            action_type=atype,
            description=sanitize_secrets(description),
            step_idempotency_key=skey,
            created_at=ts,
            expires_at=ts + float(ttl_seconds),
            status=ApprovalStatus.PENDING,
        )
        with self._lock:
            if aid in self._approvals:
                raise ApprovalConflictError(f"action_id ya registrado: {aid}")
            self._approvals[aid] = entry
            self._approvals.move_to_end(aid)
            while len(self._approvals) > self._max_approvals:
                self._approvals.popitem(last=False)
        return entry

    def _refresh_expired_locked(self, now_ts: float) -> None:
        for aid, entry in list(self._approvals.items()):
            if entry.status == ApprovalStatus.PENDING and now_ts >= entry.expires_at:
                self._approvals[aid] = replace(entry, status=ApprovalStatus.EXPIRED)

    def list_approvals(
        self,
        *,
        workspace_id: str,
        user_id: str,
        include_resolved: bool = True,
        now: Optional[float] = None,
    ) -> Tuple[Tuple[PendingApprovalEntry, ...], Tuple[ApprovalAuditRecord, ...]]:
        ws = _require_non_empty(workspace_id, "workspace_id")
        uid = _require_non_empty(user_id, "user_id")
        now_ts = time.time() if now is None else float(now)

        with self._lock:
            self._refresh_expired_locked(now_ts)
            entries = [
                e
                for e in self._approvals.values()
                if e.workspace_id == ws
                and e.user_id == uid
                and (include_resolved or e.status == ApprovalStatus.PENDING)
            ]
            audits = [
                a
                for a in self._approval_audit_log
                if a.workspace_id == ws and a.user_id == uid
            ]

        entries.sort(key=lambda e: (e.created_at, e.action_id), reverse=True)
        audits.sort(key=lambda a: (a.decided_at, a.audit_id), reverse=True)
        return tuple(entries), tuple(audits)

    def resolve_approval(
        self,
        *,
        action_id: str,
        workspace_id: str,
        user_id: str,
        approved_by: str,
        approved: bool,
        idempotency_key: str,
        reason: str = "",
        execution_outcome: Optional[str] = None,
        now: Optional[float] = None,
    ) -> ApprovalAuditRecord:
        """Resuelve una aprobación ADR-002 con deduplicación por `X-Idempotency-Key` y bloqueo de expiración."""
        aid = _require_non_empty(action_id, "action_id")
        ws = _require_non_empty(workspace_id, "workspace_id")
        uid = _require_non_empty(user_id, "user_id")
        actor = _require_non_empty(approved_by, "approved_by")
        ikey = _require_non_empty(idempotency_key, "idempotency_key")
        now_ts = time.time() if now is None else float(now)
        target_decision = ApprovalStatus.APPROVED if approved else ApprovalStatus.REJECTED

        with self._lock:
            self._refresh_expired_locked(now_ts)

            # 1) Deduplicación idempotente estricta por (workspace_id, user_id, idempotency_key)
            idem_scope = (ws, uid, ikey)
            existing_audit = self._idempotency_index.get(idem_scope)
            if existing_audit is not None:
                if existing_audit.action_id != aid or existing_audit.decision != target_decision:
                    raise ApprovalConflictError(
                        f"X-Idempotency-Key '{ikey}' ya fue utilizada para otra acción o decisión."
                    )
                return replace(existing_audit, deduplicated=True)

            # 2) Verificar existencia y aislamiento estricto de alcance (workspace_id, user_id)
            entry = self._approvals.get(aid)
            if entry is None:
                raise ApprovalNotFoundError(f"Aprobación ADR-002 no encontrada: {aid}")
            if entry.workspace_id != ws or entry.user_id != uid:
                raise CockpitSecurityError(
                    f"Acceso cross-scope denegado para action_id='{aid}' desde ({ws}, {uid})."
                )

            # 3) Rechazo fail-closed de aprobaciones expiradas o ya resueltas (jamás ejecutar)
            if entry.status == ApprovalStatus.EXPIRED or now_ts >= entry.expires_at:
                self._approvals[aid] = replace(entry, status=ApprovalStatus.EXPIRED)
                raise ApprovalConflictError(
                    f"La aprobación ADR-002 '{aid}' expiró y no puede ejecutarse."
                )
            if entry.status != ApprovalStatus.PENDING:
                raise ApprovalConflictError(
                    f"La aprobación ADR-002 '{aid}' ya fue resuelta con estado {entry.status.value}."
                )

            resolved_outcome = (
                sanitize_secrets(execution_outcome)
                if execution_outcome
                else ("APPROVED_FOR_EXECUTION" if approved else "REJECTED_BY_HUMAN")
            )
            audit_record = ApprovalAuditRecord(
                audit_id=f"aud_{uuid.uuid4().hex[:12]}",
                action_id=aid,
                workspace_id=ws,
                user_id=uid,
                approved_by=actor,
                decision=target_decision,
                reason=sanitize_secrets(reason),
                idempotency_key=ikey,
                execution_outcome=resolved_outcome,
                decided_at=now_ts,
                deduplicated=False,
            )

            self._approvals[aid] = replace(entry, status=target_decision)
            self._approval_audit_log.append(audit_record)
            self._idempotency_index[idem_scope] = audit_record
            self._idempotency_index.move_to_end(idem_scope)
            while len(self._idempotency_index) > self._max_audit_entries:
                self._idempotency_index.popitem(last=False)
            return audit_record

    def record_deletion_report(
        self,
        *,
        report: DeletionVerificationReport,
        user_id: str,
        recorded_at: Optional[float] = None,
    ) -> DeletionAuditEntry:
        """Registra estrictamente metadatos seguros de `DeletionVerificationReport` (0 contenido/PII)."""
        ws = _require_non_empty(report.workspace_id, "workspace_id")
        uid = _require_non_empty(user_id, "user_id")
        mid = _require_non_empty(report.memory_id, "memory_id")

        entry = DeletionAuditEntry(
            audit_id=f"del_{uuid.uuid4().hex[:12]}",
            memory_id=sanitize_secrets(mid),
            workspace_id=ws,
            user_id=uid,
            dek_rotated_or_destroyed=bool(report.dek_rotated_or_destroyed),
            secure_delete_enabled=bool(report.secure_delete_enabled),
            fts5_purged=bool(report.fts5_purged),
            wal_checkpoint_truncated=bool(report.wal_checkpoint_truncated),
            tombstone_emitted=bool(report.tombstone_emitted),
            tombstone_epoch=int(report.tombstone_epoch),
            deleted_at=float(report.deleted_at),
            verified_clean=bool(report.verified_clean),
            recorded_at=time.time() if recorded_at is None else float(recorded_at),
        )
        with self._lock:
            self._deletion_audit_log.append(entry)
        return entry

    def list_deletion_reports(
        self,
        *,
        workspace_id: str,
        user_id: Optional[str] = None,
    ) -> Tuple[DeletionAuditEntry, ...]:
        ws = _require_non_empty(workspace_id, "workspace_id")
        uid = _require_non_empty(user_id, "user_id") if user_id is not None else None
        with self._lock:
            items = [
                d
                for d in self._deletion_audit_log
                if d.workspace_id == ws and (uid is None or d.user_id == uid)
            ]
        items.sort(key=lambda d: (d.deleted_at, d.audit_id), reverse=True)
        return tuple(items)

    @staticmethod
    def _sanitize_nested(val: object) -> object:
        if isinstance(val, str):
            return sanitize_secrets(val)
        if isinstance(val, dict):
            return {str(k): CockpitTelemetryService._sanitize_nested(v) for k, v in val.items()}
        if isinstance(val, (list, tuple)):
            return [CockpitTelemetryService._sanitize_nested(item) for item in val]
        return val

    def record_tool_trace(self, trace: ToolExecutionTrace) -> ToolExecutionTrace:
        """Registra una traza inmutable `ToolExecutionTrace` sanitizando secretos (ADR-031 / ADR-026)."""
        ws = _require_non_empty(trace.workspace_id, "workspace_id")
        uid = _require_non_empty(trace.user_id, "user_id")
        clean_args = self._sanitize_nested(dict(trace.sanitized_args))
        clean_trace = ToolExecutionTrace(
            tool_call_id=_require_non_empty(trace.tool_call_id, "tool_call_id"),
            mission_id=_require_non_empty(trace.mission_id, "mission_id"),
            worker_id=_require_non_empty(trace.worker_id, "worker_id"),
            tool_name=_require_non_empty(trace.tool_name, "tool_name"),
            effect_class=trace.effect_class,
            workspace_id=ws,
            user_id=uid,
            sanitized_args=clean_args if isinstance(clean_args, dict) else {},
            args_digest=str(trace.args_digest),
            sandbox_verdict=sanitize_secrets(str(trace.sandbox_verdict)),
            approval_request_id=(
                sanitize_secrets(str(trace.approval_request_id))
                if trace.approval_request_id is not None
                else None
            ),
            exit_status=int(trace.exit_status),
            duration_ms=float(trace.duration_ms),
            budget_delta_tool_calls=int(trace.budget_delta_tool_calls),
            source_ids=tuple(str(s) for s in trace.source_ids),
            recorded_at=float(trace.recorded_at) if trace.recorded_at else time.time(),
        )
        with self._lock:
            self._tool_trace_log.append(clean_trace)
        return clean_trace

    def list_tool_traces(
        self,
        *,
        workspace_id: str,
        user_id: str,
        mission_id: Optional[str] = None,
        limit: int = 100,
    ) -> Tuple[ToolExecutionTrace, ...]:
        ws = _require_non_empty(workspace_id, "workspace_id")
        uid = _require_non_empty(user_id, "user_id")
        with self._lock:
            items = [
                t
                for t in self._tool_trace_log
                if t.workspace_id == ws
                and t.user_id == uid
                and (mission_id is None or t.mission_id == mission_id)
            ]
        items.sort(key=lambda t: (t.recorded_at, t.tool_call_id), reverse=True)
        return tuple(items[: max(1, int(limit))])


__all__ = [
    "ApprovalAuditRecord",
    "ApprovalConflictError",
    "ApprovalNotFoundError",
    "ApprovalStatus",
    "CockpitSecurityError",
    "CockpitTelemetryService",
    "DeletionAuditEntry",
    "MissionBudgetTelemetry",
    "PendingApprovalEntry",
]
