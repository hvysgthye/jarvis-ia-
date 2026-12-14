"""
Daemon Persistente de Autonomía con Cola Durable ADR-002 y Recuperación Post-Reinicio (ADR-027 / G15).

Garantías:
- Envuelve `AutonomyEngine` y `AutonomyCadenceAndIdempotencyStore` sin duplicar lógica de cadencia,
  deduplicación 24h ni reglas del circuit-breaker.
- Ciclo de vida gobernado: `INIT -> BOOTSTRAP_RECOVERY -> RUNNING (-> PAUSED) -> DRAINING -> STOPPED`.
- Exclusión mutua de instancia única por `workspace_id` (`autonomy_daemon_leases`) con recuperación
  determinista de leases expirados/huérfanos tras caída abrupta (`SIGKILL`).
- Cola durable `autonomy_pending_approvals` en SQLite WAL que JAMÁS convierte aprobaciones `PENDING`
  en autorizaciones automáticas tras reinicio o expiración (`ADR-002` fail-closed).
- Persistencia exacta de `autonomy_circuit_state` y `autonomy_inflight_tasks`: tareas mutantes
  interrumpidas (`is_mutating=True`) pasan a `INTERRUPTED_NEEDS_REVIEW` sin re-ejecución automática.
- Apagado ordenado (`RUNNING -> DRAINING -> STOPPED`) con `PRAGMA wal_checkpoint(PASSIVE)` y liberación de lock.
"""

from collections import deque
from dataclasses import dataclass
from enum import Enum
import os
import sqlite3
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
import uuid

from .autonomy_engine import (
    AutonomyCandidateAction,
    AutonomyEngine,
    AutonomyTickReport,
    CircuitBreakerState,
    CircuitState,
    HumanApprovalReceipt,
)
from .autonomy_store import (
    AutonomyCadenceAndIdempotencyStore,
    AutonomyLevel,
    AutonomyPolicy,
)
import logging

_logger = logging.getLogger(__name__)


class DaemonLifecycleState(str, Enum):
    """Máquina de estados del ciclo de vida de `AutonomyDaemonRunner` (ADR-027 §1)."""

    INIT = "INIT"
    BOOTSTRAP_RECOVERY = "BOOTSTRAP_RECOVERY"
    RUNNING = "RUNNING"
    PAUSED = "PAUSED"
    DRAINING = "DRAINING"
    STOPPED = "STOPPED"


class DaemonLeaseConflictError(RuntimeError):
    """Error fail-closed cuando otra instancia activa mantiene el lease de un workspace."""

    def __init__(
        self,
        message: str,
        *,
        workspace_id: str = "",
        holder_owner_id: str = "",
        holder_pid: int = 0,
        lease_expires_at: float = 0.0,
    ) -> None:
        super().__init__(message)
        self.workspace_id = workspace_id
        self.holder_owner_id = holder_owner_id
        self.holder_pid = holder_pid
        self.lease_expires_at = lease_expires_at


@dataclass(frozen=True)
class PendingApprovalRecord:
    """Registro durable e inmutable en `autonomy_pending_approvals` (ADR-002 / ADR-027)."""

    approval_request_id: str
    workspace_id: str
    user_id: str
    action_id: str
    action_name: str
    step_idempotency_key: str
    payload_summary: str
    status: str  # PENDING | APPROVED | REJECTED | EXPIRED
    created_at: float
    expires_at: float
    decided_by: Optional[str] = None
    decided_at: Optional[float] = None


@dataclass(frozen=True)
class InflightTaskRecord:
    """Registro durable e inmutable de tarea en curso en `autonomy_inflight_tasks`."""

    task_id: str
    workspace_id: str
    action_id: str
    action_name: str
    step_idempotency_key: str
    is_mutating: bool
    status: str  # RUNNING | COMPLETED | FAILED | REQUEUED | INTERRUPTED_NEEDS_REVIEW
    owner_id: str
    started_at: float
    lease_expires_at: float
    checkpoint_ref: str = ""
    updated_at: float = 0.0


@dataclass(frozen=True)
class DaemonMetricsSnapshot:
    """Instantánea inmutable de métricas de latencia real y contadores del daemon (ADR-027 §5)."""

    workspace_id: str
    state: DaemonLifecycleState
    tick_duration_p50_ms: float
    tick_duration_p95_ms: float
    tick_duration_p99_ms: float
    recovery_duration_ms: float
    drain_duration_ms: float
    ticks_admitted: int
    ticks_rejected_cadence: int
    blocked_adr002: int
    duplicate_skipped: int
    circuit_open_events: int
    interrupted_tasks: int
    pending_approvals_count: int


@dataclass(frozen=True)
class DaemonBootstrapReport:
    """Reporte auditable e inmutable de la fase `BOOTSTRAP_RECOVERY`."""

    workspace_id: str
    owner_id: str
    integrity_ok: bool
    recovered_orphaned_lease: bool
    restored_circuit_states: Tuple[CircuitBreakerState, ...]
    requeued_non_mutating_keys: Tuple[str, ...]
    interrupted_mutating_tasks: Tuple[InflightTaskRecord, ...]
    expired_pending_approvals: int
    still_pending_approvals: int
    recovery_duration_ms: float


def _percentile(values: Sequence[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(float(v) for v in values)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return round(ordered[idx], 4)


class AutonomyDaemonStore:
    """Capa de persistencia SQLite WAL para leases, aprobaciones ADR-002, circuit-breaker e inflight tasks."""

    def __init__(self, db_path: str) -> None:
        if not db_path or db_path == ":memory:" or str(db_path).startswith("file:"):
            raise ValueError("AutonomyDaemonStore requiere una ruta de archivo SQLite persistente.")
        self.db_path = os.path.abspath(db_path)
        self._lock = threading.RLock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=15.0)
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA secure_delete = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        conn.execute("PRAGMA synchronous = NORMAL")
        return conn

    def _init_schema(self) -> None:
        parent = os.path.dirname(self.db_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    conn.execute(
                        """
                        CREATE TABLE IF NOT EXISTS autonomy_daemon_leases (
                            workspace_id TEXT PRIMARY KEY,
                            owner_id TEXT NOT NULL,
                            pid INTEGER NOT NULL,
                            acquired_at REAL NOT NULL,
                            heartbeat_at REAL NOT NULL,
                            lease_expires_at REAL NOT NULL
                        )
                        """
                    )
                    conn.execute(
                        """
                        CREATE TABLE IF NOT EXISTS autonomy_pending_approvals (
                            approval_request_id TEXT PRIMARY KEY,
                            workspace_id TEXT NOT NULL,
                            user_id TEXT NOT NULL,
                            action_id TEXT NOT NULL,
                            action_name TEXT NOT NULL,
                            step_idempotency_key TEXT NOT NULL UNIQUE,
                            payload_summary TEXT NOT NULL,
                            status TEXT NOT NULL,
                            created_at REAL NOT NULL,
                            expires_at REAL NOT NULL,
                            decided_by TEXT,
                            decided_at REAL
                        )
                        """
                    )
                    conn.execute(
                        """
                        CREATE TABLE IF NOT EXISTS autonomy_circuit_state (
                            workspace_id TEXT NOT NULL,
                            level TEXT NOT NULL,
                            state TEXT NOT NULL,
                            consecutive_failures INTEGER NOT NULL DEFAULT 0,
                            opened_at REAL,
                            cooldown_seconds REAL NOT NULL DEFAULT 600.0,
                            next_probe_at REAL,
                            updated_at REAL NOT NULL,
                            PRIMARY KEY (workspace_id, level)
                        )
                        """
                    )
                    conn.execute(
                        """
                        CREATE TABLE IF NOT EXISTS autonomy_inflight_tasks (
                            task_id TEXT PRIMARY KEY,
                            workspace_id TEXT NOT NULL,
                            action_id TEXT NOT NULL,
                            action_name TEXT NOT NULL,
                            step_idempotency_key TEXT NOT NULL,
                            is_mutating INTEGER NOT NULL DEFAULT 0,
                            status TEXT NOT NULL,
                            owner_id TEXT NOT NULL,
                            started_at REAL NOT NULL,
                            lease_expires_at REAL NOT NULL,
                            checkpoint_ref TEXT NOT NULL DEFAULT '',
                            updated_at REAL NOT NULL
                        )
                        """
                    )
                    conn.execute(
                        "CREATE INDEX IF NOT EXISTS idx_autonomy_approvals_ws_status "
                        "ON autonomy_pending_approvals(workspace_id, status, expires_at)"
                    )
                    conn.execute(
                        "CREATE INDEX IF NOT EXISTS idx_autonomy_inflight_ws_status "
                        "ON autonomy_inflight_tasks(workspace_id, status, lease_expires_at)"
                    )
            finally:
                conn.close()

    def verify_integrity(self) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("PRAGMA integrity_check").fetchone()
                return bool(row and str(row[0]).lower() == "ok")
            except sqlite3.Error:
                return False
            finally:
                conn.close()

    def wal_checkpoint_passive(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
            finally:
                conn.close()

    # ------------------------------------------------------------------
    # Single-instance workspace lease (autonomy_daemon_leases)
    # ------------------------------------------------------------------

    def acquire_lease(
        self,
        workspace_id: str,
        owner_id: str,
        *,
        pid: Optional[int] = None,
        lease_ttl_s: float = 30.0,
        now: Optional[float] = None,
    ) -> bool:
        """Adquiere lock exclusivo; retorna True si recuperó un lease huérfano/expirado."""
        ws = (workspace_id or "").strip()
        own = (owner_id or "").strip()
        if not ws or not own:
            raise ValueError("workspace_id y owner_id son obligatorios.")
        if float(lease_ttl_s) <= 0.0:
            raise ValueError("lease_ttl_s debe ser > 0.")

        ts = time.time() if now is None else float(now)
        eff_pid = os.getpid() if pid is None else int(pid)
        expires_at = ts + float(lease_ttl_s)

        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    """
                    SELECT owner_id, pid, lease_expires_at
                    FROM autonomy_daemon_leases
                    WHERE workspace_id = ?
                    """,
                    (ws,),
                ).fetchone()

                recovered_orphan = False
                if row is not None:
                    holder_owner, holder_pid, holder_exp = str(row[0]), int(row[1]), float(row[2])
                    if holder_owner != own and holder_exp > ts:
                        conn.rollback()
                        raise DaemonLeaseConflictError(
                            f"Workspace '{ws}' ya bloqueado por owner='{holder_owner}' (pid={holder_pid}) "
                            f"hasta {holder_exp:.2f}.",
                            workspace_id=ws,
                            holder_owner_id=holder_owner,
                            holder_pid=holder_pid,
                            lease_expires_at=holder_exp,
                        )
                    if holder_owner != own and holder_exp <= ts:
                        recovered_orphan = True

                conn.execute(
                    """
                    INSERT INTO autonomy_daemon_leases
                        (workspace_id, owner_id, pid, acquired_at, heartbeat_at, lease_expires_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(workspace_id) DO UPDATE SET
                        owner_id = excluded.owner_id,
                        pid = excluded.pid,
                        acquired_at = excluded.acquired_at,
                        heartbeat_at = excluded.heartbeat_at,
                        lease_expires_at = excluded.lease_expires_at
                    """,
                    (ws, own, eff_pid, ts, ts, expires_at),
                )
                conn.commit()
                return recovered_orphan
            except Exception:
                try:
                    conn.rollback()
                except sqlite3.Error:
                    pass
                raise
            finally:
                conn.close()

    def renew_lease(
        self,
        workspace_id: str,
        owner_id: str,
        *,
        lease_ttl_s: float = 30.0,
        now: Optional[float] = None,
    ) -> None:
        ts = time.time() if now is None else float(now)
        expires_at = ts + float(lease_ttl_s)
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    cur = conn.execute(
                        """
                        UPDATE autonomy_daemon_leases
                        SET heartbeat_at = ?, lease_expires_at = ?
                        WHERE workspace_id = ? AND owner_id = ?
                        """,
                        (ts, expires_at, workspace_id.strip(), owner_id.strip()),
                    )
                    if cur.rowcount == 0:
                        raise DaemonLeaseConflictError(
                            f"Lease perdido para workspace='{workspace_id}', owner='{owner_id}'.",
                            workspace_id=workspace_id,
                        )
            finally:
                conn.close()

    def release_lease(self, workspace_id: str, owner_id: str) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    cur = conn.execute(
                        "DELETE FROM autonomy_daemon_leases WHERE workspace_id = ? AND owner_id = ?",
                        (workspace_id.strip(), owner_id.strip()),
                    )
                    return int(cur.rowcount) > 0
            finally:
                conn.close()

    # ------------------------------------------------------------------
    # Circuit-breaker persistence (autonomy_circuit_state)
    # ------------------------------------------------------------------

    def save_circuit_state(self, state: CircuitBreakerState, *, now: Optional[float] = None) -> None:
        ts = time.time() if now is None else float(now)
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    conn.execute(
                        """
                        INSERT INTO autonomy_circuit_state (
                            workspace_id, level, state, consecutive_failures,
                            opened_at, cooldown_seconds, next_probe_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(workspace_id, level) DO UPDATE SET
                            state = excluded.state,
                            consecutive_failures = excluded.consecutive_failures,
                            opened_at = excluded.opened_at,
                            cooldown_seconds = excluded.cooldown_seconds,
                            next_probe_at = excluded.next_probe_at,
                            updated_at = excluded.updated_at
                        """,
                        (
                            state.workspace_id,
                            state.level.value,
                            state.state.value,
                            int(state.consecutive_failures),
                            state.opened_at,
                            float(state.cooldown_seconds),
                            state.next_probe_at,
                            ts,
                        ),
                    )
            finally:
                conn.close()

    def load_circuit_states(self, workspace_id: str) -> Tuple[CircuitBreakerState, ...]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT workspace_id, level, state, consecutive_failures,
                           opened_at, cooldown_seconds, next_probe_at
                    FROM autonomy_circuit_state
                    WHERE workspace_id = ?
                    """,
                    (workspace_id.strip(),),
                ).fetchall()
            finally:
                conn.close()

        result: List[CircuitBreakerState] = []
        for ws, lvl, st, fails, opened, cooldown, probe in rows:
            result.append(
                CircuitBreakerState(
                    workspace_id=str(ws),
                    level=AutonomyLevel(str(lvl)),
                    state=CircuitState(str(st)),
                    consecutive_failures=int(fails),
                    opened_at=float(opened) if opened is not None else None,
                    cooldown_seconds=float(cooldown),
                    next_probe_at=float(probe) if probe is not None else None,
                )
            )
        return tuple(result)

    # ------------------------------------------------------------------
    # Durable ADR-002 pending approvals queue (autonomy_pending_approvals)
    # ------------------------------------------------------------------

    def enqueue_pending_approval(
        self,
        *,
        workspace_id: str,
        user_id: str,
        action_id: str,
        action_name: str,
        step_idempotency_key: str,
        payload_summary: str,
        ttl_seconds: float = 3600.0,
        now: Optional[float] = None,
    ) -> PendingApprovalRecord:
        """Encola de forma durable e idempotente una aprobación `PENDING` (nunca auto-aprueba)."""
        ts = time.time() if now is None else float(now)
        expires_at = ts + float(ttl_seconds)
        req_id = f"apr_{uuid.uuid4().hex[:12]}"

        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    existing = conn.execute(
                        """
                        SELECT approval_request_id, workspace_id, user_id, action_id, action_name,
                               step_idempotency_key, payload_summary, status, created_at, expires_at,
                               decided_by, decided_at
                        FROM autonomy_pending_approvals
                        WHERE step_idempotency_key = ?
                        """,
                        (step_idempotency_key,),
                    ).fetchone()
                    if existing is not None:
                        return self._row_to_approval(existing)

                    conn.execute(
                        """
                        INSERT INTO autonomy_pending_approvals (
                            approval_request_id, workspace_id, user_id, action_id, action_name,
                            step_idempotency_key, payload_summary, status, created_at, expires_at,
                            decided_by, decided_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, 'PENDING', ?, ?, NULL, NULL)
                        """,
                        (
                            req_id,
                            workspace_id.strip(),
                            user_id.strip(),
                            action_id.strip(),
                            action_name.strip(),
                            step_idempotency_key.strip(),
                            payload_summary,
                            ts,
                            expires_at,
                        ),
                    )
            finally:
                conn.close()

        return PendingApprovalRecord(
            approval_request_id=req_id,
            workspace_id=workspace_id.strip(),
            user_id=user_id.strip(),
            action_id=action_id.strip(),
            action_name=action_name.strip(),
            step_idempotency_key=step_idempotency_key.strip(),
            payload_summary=payload_summary,
            status="PENDING",
            created_at=ts,
            expires_at=expires_at,
        )

    @staticmethod
    def _row_to_approval(row: Tuple[Any, ...]) -> PendingApprovalRecord:
        return PendingApprovalRecord(
            approval_request_id=str(row[0]),
            workspace_id=str(row[1]),
            user_id=str(row[2]),
            action_id=str(row[3]),
            action_name=str(row[4]),
            step_idempotency_key=str(row[5]),
            payload_summary=str(row[6]),
            status=str(row[7]),
            created_at=float(row[8]),
            expires_at=float(row[9]),
            decided_by=str(row[10]) if row[10] is not None else None,
            decided_at=float(row[11]) if row[11] is not None else None,
        )

    def expire_stale_approvals(self, workspace_id: str, *, now: Optional[float] = None) -> int:
        """Transiciona entradas `PENDING` vencidas exclusivamente a `EXPIRED` (fail-closed, jamás `APPROVED`)."""
        ts = time.time() if now is None else float(now)
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    cur = conn.execute(
                        """
                        UPDATE autonomy_pending_approvals
                        SET status = 'EXPIRED'
                        WHERE workspace_id = ? AND status = 'PENDING' AND expires_at <= ?
                        """,
                        (workspace_id.strip(), ts),
                    )
                    return int(cur.rowcount)
            finally:
                conn.close()

    def record_approval_decision(
        self,
        approval_request_id: str,
        *,
        workspace_id: str,
        approved: bool,
        decided_by: str,
        now: Optional[float] = None,
    ) -> PendingApprovalRecord:
        """Registra decisión explícita humana (`APPROVED` o `REJECTED`); rechaza expiradas fail-closed."""
        actor = (decided_by or "").strip()
        if not actor:
            raise ValueError("decided_by es obligatorio para resolver una aprobación ADR-002.")
        ts = time.time() if now is None else float(now)
        next_status = "APPROVED" if approved else "REJECTED"

        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    row = conn.execute(
                        """
                        SELECT approval_request_id, workspace_id, user_id, action_id, action_name,
                               step_idempotency_key, payload_summary, status, created_at, expires_at,
                               decided_by, decided_at
                        FROM autonomy_pending_approvals
                        WHERE approval_request_id = ?
                        """,
                        (approval_request_id,),
                    ).fetchone()
                    if row is None:
                        raise KeyError(f"Aprobación no encontrada: {approval_request_id}")
                    rec = self._row_to_approval(row)
                    if rec.workspace_id != workspace_id.strip():
                        raise PermissionError("Acceso cross-workspace denegado en aprobación ADR-002.")
                    if rec.status != "PENDING":
                        raise RuntimeError(f"Aprobación '{approval_request_id}' no está PENDING (estado={rec.status}).")
                    if ts >= rec.expires_at:
                        conn.execute(
                            "UPDATE autonomy_pending_approvals SET status = 'EXPIRED' WHERE approval_request_id = ?",
                            (approval_request_id,),
                        )
                        raise RuntimeError(f"Aprobación '{approval_request_id}' expiró y no puede aprobarse.")

                    conn.execute(
                        """
                        UPDATE autonomy_pending_approvals
                        SET status = ?, decided_by = ?, decided_at = ?
                        WHERE approval_request_id = ?
                        """,
                        (next_status, actor, ts, approval_request_id),
                    )
                    updated = conn.execute(
                        """
                        SELECT approval_request_id, workspace_id, user_id, action_id, action_name,
                               step_idempotency_key, payload_summary, status, created_at, expires_at,
                               decided_by, decided_at
                        FROM autonomy_pending_approvals
                        WHERE approval_request_id = ?
                        """,
                        (approval_request_id,),
                    ).fetchone()
                    return self._row_to_approval(updated)
            finally:
                conn.close()

    def list_approvals(
        self,
        workspace_id: str,
        *,
        status: Optional[str] = None,
        now: Optional[float] = None,
    ) -> Tuple[PendingApprovalRecord, ...]:
        self.expire_stale_approvals(workspace_id, now=now)
        with self._lock:
            conn = self._connect()
            try:
                if status is not None:
                    rows = conn.execute(
                        """
                        SELECT approval_request_id, workspace_id, user_id, action_id, action_name,
                               step_idempotency_key, payload_summary, status, created_at, expires_at,
                               decided_by, decided_at
                        FROM autonomy_pending_approvals
                        WHERE workspace_id = ? AND status = ?
                        ORDER BY created_at DESC
                        """,
                        (workspace_id.strip(), status),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        """
                        SELECT approval_request_id, workspace_id, user_id, action_id, action_name,
                               step_idempotency_key, payload_summary, status, created_at, expires_at,
                               decided_by, decided_at
                        FROM autonomy_pending_approvals
                        WHERE workspace_id = ?
                        ORDER BY created_at DESC
                        """,
                        (workspace_id.strip(),),
                    ).fetchall()
            finally:
                conn.close()
        return tuple(self._row_to_approval(r) for r in rows)

    def get_valid_human_receipts(
        self,
        workspace_id: str,
        *,
        now: Optional[float] = None,
    ) -> Tuple[HumanApprovalReceipt, ...]:
        """Construye recibos `HumanApprovalReceipt` exclusivamente para filas `APPROVED` vigentes con `decided_by`."""
        ts = time.time() if now is None else float(now)
        approved_rows = self.list_approvals(workspace_id, status="APPROVED", now=ts)
        receipts: List[HumanApprovalReceipt] = []
        for rec in approved_rows:
            if rec.decided_by and rec.expires_at > ts:
                receipts.append(
                    HumanApprovalReceipt(
                        approval_id=rec.approval_request_id,
                        workspace_id=rec.workspace_id,
                        action_id=rec.action_id,
                        step_idempotency_key=rec.step_idempotency_key,
                        approved_by=rec.decided_by,
                        approved=True,
                        approved_at=rec.decided_at or rec.created_at,
                        expires_at=rec.expires_at,
                    )
                )
        return tuple(receipts)

    # ------------------------------------------------------------------
    # Inflight tasks tracking (autonomy_inflight_tasks)
    # ------------------------------------------------------------------

    def start_inflight_task(
        self,
        *,
        workspace_id: str,
        action_id: str,
        action_name: str,
        step_idempotency_key: str,
        is_mutating: bool,
        owner_id: str,
        lease_ttl_s: float = 30.0,
        checkpoint_ref: str = "",
        now: Optional[float] = None,
    ) -> InflightTaskRecord:
        ts = time.time() if now is None else float(now)
        task_id = f"inf_{uuid.uuid4().hex[:12]}"
        exp = ts + float(lease_ttl_s)
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    conn.execute(
                        """
                        INSERT INTO autonomy_inflight_tasks (
                            task_id, workspace_id, action_id, action_name, step_idempotency_key,
                            is_mutating, status, owner_id, started_at, lease_expires_at,
                            checkpoint_ref, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, 'RUNNING', ?, ?, ?, ?, ?)
                        """,
                        (
                            task_id,
                            workspace_id.strip(),
                            action_id.strip(),
                            action_name.strip(),
                            step_idempotency_key.strip(),
                            1 if is_mutating else 0,
                            owner_id.strip(),
                            ts,
                            exp,
                            checkpoint_ref,
                            ts,
                        ),
                    )
            finally:
                conn.close()
        return InflightTaskRecord(
            task_id=task_id,
            workspace_id=workspace_id.strip(),
            action_id=action_id.strip(),
            action_name=action_name.strip(),
            step_idempotency_key=step_idempotency_key.strip(),
            is_mutating=bool(is_mutating),
            status="RUNNING",
            owner_id=owner_id.strip(),
            started_at=ts,
            lease_expires_at=exp,
            checkpoint_ref=checkpoint_ref,
            updated_at=ts,
        )

    def finish_inflight_task(
        self,
        task_id: str,
        *,
        status: str,
        now: Optional[float] = None,
    ) -> None:
        ts = time.time() if now is None else float(now)
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    conn.execute(
                        "UPDATE autonomy_inflight_tasks SET status = ?, updated_at = ? WHERE task_id = ?",
                        (status, ts, task_id),
                    )
            finally:
                conn.close()

    @staticmethod
    def _row_to_inflight(row: Tuple[Any, ...]) -> InflightTaskRecord:
        return InflightTaskRecord(
            task_id=str(row[0]),
            workspace_id=str(row[1]),
            action_id=str(row[2]),
            action_name=str(row[3]),
            step_idempotency_key=str(row[4]),
            is_mutating=bool(row[5]),
            status=str(row[6]),
            owner_id=str(row[7]),
            started_at=float(row[8]),
            lease_expires_at=float(row[9]),
            checkpoint_ref=str(row[10]),
            updated_at=float(row[11]),
        )

    def recover_interrupted_tasks(
        self,
        workspace_id: str,
        *,
        current_owner_id: str,
        now: Optional[float] = None,
    ) -> Tuple[Tuple[str, ...], Tuple[InflightTaskRecord, ...]]:
        """
        Clasifica tareas `RUNNING` huérfanas (otro owner o lease expirado):
        - `is_mutating=True` -> `INTERRUPTED_NEEDS_REVIEW` (jamás se re-ejecuta automáticamente).
        - `is_mutating=False` -> `REQUEUED` bajo su misma `step_idempotency_key` (liberando CLAIMED sin completar).
        """
        ts = time.time() if now is None else float(now)
        requeued_keys: List[str] = []
        interrupted_mutating: List[InflightTaskRecord] = []

        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    rows = conn.execute(
                        """
                        SELECT task_id, workspace_id, action_id, action_name, step_idempotency_key,
                               is_mutating, status, owner_id, started_at, lease_expires_at,
                               checkpoint_ref, updated_at
                        FROM autonomy_inflight_tasks
                        WHERE workspace_id = ? AND status = 'RUNNING'
                          AND (owner_id != ? OR lease_expires_at <= ?)
                        """,
                        (workspace_id.strip(), current_owner_id.strip(), ts),
                    ).fetchall()

                    for row in rows:
                        rec = self._row_to_inflight(row)
                        if rec.is_mutating:
                            conn.execute(
                                """
                                UPDATE autonomy_inflight_tasks
                                SET status = 'INTERRUPTED_NEEDS_REVIEW', updated_at = ?
                                WHERE task_id = ?
                                """,
                                (ts, rec.task_id),
                            )
                            interrupted_mutating.append(
                                InflightTaskRecord(
                                    task_id=rec.task_id,
                                    workspace_id=rec.workspace_id,
                                    action_id=rec.action_id,
                                    action_name=rec.action_name,
                                    step_idempotency_key=rec.step_idempotency_key,
                                    is_mutating=True,
                                    status="INTERRUPTED_NEEDS_REVIEW",
                                    owner_id=rec.owner_id,
                                    started_at=rec.started_at,
                                    lease_expires_at=rec.lease_expires_at,
                                    checkpoint_ref=rec.checkpoint_ref,
                                    updated_at=ts,
                                )
                            )
                        else:
                            conn.execute(
                                """
                                UPDATE autonomy_inflight_tasks
                                SET status = 'REQUEUED', updated_at = ?
                                WHERE task_id = ?
                                """,
                                (ts, rec.task_id),
                            )
                            # Si la tarea no mutante murió antes de COMPLETED, permitir reintento con misma clave.
                            tbl = conn.execute(
                                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='autonomy_idempotency'"
                            ).fetchone()
                            if tbl is not None:
                                conn.execute(
                                    """
                                    DELETE FROM autonomy_idempotency
                                    WHERE step_idempotency_key = ? AND status = 'CLAIMED'
                                    """,
                                    (rec.step_idempotency_key,),
                                )
                            requeued_keys.append(rec.step_idempotency_key)
            finally:
                conn.close()

        return tuple(requeued_keys), tuple(interrupted_mutating)

    def list_inflight_tasks(
        self,
        workspace_id: str,
        *,
        status: Optional[str] = None,
    ) -> Tuple[InflightTaskRecord, ...]:
        with self._lock:
            conn = self._connect()
            try:
                if status is not None:
                    rows = conn.execute(
                        """
                        SELECT task_id, workspace_id, action_id, action_name, step_idempotency_key,
                               is_mutating, status, owner_id, started_at, lease_expires_at,
                               checkpoint_ref, updated_at
                        FROM autonomy_inflight_tasks
                        WHERE workspace_id = ? AND status = ?
                        ORDER BY started_at DESC
                        """,
                        (workspace_id.strip(), status),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        """
                        SELECT task_id, workspace_id, action_id, action_name, step_idempotency_key,
                               is_mutating, status, owner_id, started_at, lease_expires_at,
                               checkpoint_ref, updated_at
                        FROM autonomy_inflight_tasks
                        WHERE workspace_id = ?
                        ORDER BY started_at DESC
                        """,
                        (workspace_id.strip(),),
                    ).fetchall()
            finally:
                conn.close()
        return tuple(self._row_to_inflight(r) for r in rows)


class AutonomyDaemonRunner:
    """Runner persistente gobernado que envuelve a `AutonomyEngine` con recuperación post-reinicio y métricas."""

    def __init__(
        self,
        *,
        workspace_id: str,
        db_path: str,
        user_id: str = "default_user",
        policy: Optional[AutonomyPolicy] = None,
        max_steps_per_tick: int = 3,
        max_tick_wall_time_s: float = 10.0,
        circuit_cooldown_s: float = 600.0,
        lease_ttl_s: float = 30.0,
        approval_ttl_s: float = 3600.0,
        owner_id: Optional[str] = None,
        clock_fn: Optional[Callable[[], float]] = None,
        sleep_fn: Optional[Callable[[float], None]] = None,
        trace_sink: Optional[Callable[[Any], None]] = None,
    ) -> None:
        ws = (workspace_id or "").strip()
        if not ws:
            raise ValueError("workspace_id no puede estar vacío.")
        self.workspace_id = ws
        self.user_id = (user_id or "default_user").strip()
        self.db_path = os.path.abspath(db_path)
        self.owner_id = (owner_id or f"daemon_{uuid.uuid4().hex[:10]}").strip()
        self.lease_ttl_s = float(lease_ttl_s)
        self.approval_ttl_s = float(approval_ttl_s)
        self._clock_fn: Callable[[], float] = clock_fn or time.time
        self._sleep_fn: Callable[[float], None] = sleep_fn or time.sleep
        self._trace_sink = trace_sink

        self.cadence_store = AutonomyCadenceAndIdempotencyStore(db_path=self.db_path, policy=policy)
        self.daemon_store = AutonomyDaemonStore(db_path=self.db_path)
        self.engine = AutonomyEngine(
            store=self.cadence_store,
            policy=policy or self.cadence_store.policy,
            max_steps_per_tick=max_steps_per_tick,
            max_tick_wall_time_s=max_tick_wall_time_s,
            circuit_cooldown_s=circuit_cooldown_s,
            clock=self._clock_fn,
        )

        self._lock = threading.RLock()
        self._state: DaemonLifecycleState = DaemonLifecycleState.INIT
        self._active_tick = threading.Event()
        self._tick_durations_ms: "deque[float]" = deque(maxlen=1000)
        self._recovery_duration_ms: float = 0.0
        self._drain_duration_ms: float = 0.0
        self._counters: Dict[str, int] = {
            "ticks_admitted": 0,
            "ticks_rejected_cadence": 0,
            "blocked_adr002": 0,
            "duplicate_skipped": 0,
            "circuit_open_events": 0,
            "interrupted_tasks": 0,
        }

    @property
    def state(self) -> DaemonLifecycleState:
        with self._lock:
            return self._state

    def bootstrap(self, *, now: Optional[float] = None) -> DaemonBootstrapReport:
        """Transiciona `INIT -> BOOTSTRAP_RECOVERY -> RUNNING` verificando integridad y restaurando estado."""
        t0 = time.perf_counter()
        ts = float(self._clock_fn()) if now is None else float(now)

        with self._lock:
            if self._state not in (DaemonLifecycleState.INIT, DaemonLifecycleState.STOPPED):
                raise RuntimeError(f"No se puede ejecutar bootstrap desde estado {self._state.value}.")
            self._state = DaemonLifecycleState.BOOTSTRAP_RECOVERY

        # 1. Integridad SQLite (ADR-027 §3)
        integrity_ok = self.daemon_store.verify_integrity()
        if not integrity_ok:
            with self._lock:
                self._state = DaemonLifecycleState.STOPPED
            raise RuntimeError(f"PRAGMA integrity_check falló al arrancar AutonomyDaemonRunner en {self.db_path}")

        # 2. Adquirir lock exclusivo de instancia única (recuperando leases huérfanos expirados)
        try:
            recovered_orphan = self.daemon_store.acquire_lease(
                self.workspace_id,
                self.owner_id,
                lease_ttl_s=self.lease_ttl_s,
                now=ts,
            )
        except Exception:
            with self._lock:
                self._state = DaemonLifecycleState.STOPPED
            raise

        # 3. Restaurar estado exacto de circuit-breaker desde SQLite hacia AutonomyEngine
        persisted_circuits = self.daemon_store.load_circuit_states(self.workspace_id)
        for c_state in persisted_circuits:
            with self.engine._lock:  # noqa: SLF001
                self.engine._circuits[(c_state.workspace_id, c_state.level)] = c_state  # noqa: SLF001

        # 4. Expirar aprobaciones vencidas (NUNCA auto-aprobar PENDING)
        expired_count = self.daemon_store.expire_stale_approvals(self.workspace_id, now=ts)
        still_pending = len(self.daemon_store.list_approvals(self.workspace_id, status="PENDING", now=ts))

        # 5. Recuperar tareas interrumpidas tras caída abrupta
        requeued_keys, interrupted_mutating = self.daemon_store.recover_interrupted_tasks(
            self.workspace_id,
            current_owner_id=self.owner_id,
            now=ts,
        )

        recovery_ms = round((time.perf_counter() - t0) * 1000.0, 4)
        with self._lock:
            self._recovery_duration_ms = recovery_ms
            self._counters["interrupted_tasks"] += len(interrupted_mutating)
            self._state = DaemonLifecycleState.RUNNING

        return DaemonBootstrapReport(
            workspace_id=self.workspace_id,
            owner_id=self.owner_id,
            integrity_ok=integrity_ok,
            recovered_orphaned_lease=recovered_orphan,
            restored_circuit_states=persisted_circuits,
            requeued_non_mutating_keys=requeued_keys,
            interrupted_mutating_tasks=interrupted_mutating,
            expired_pending_approvals=expired_count,
            still_pending_approvals=still_pending,
            recovery_duration_ms=recovery_ms,
        )

    def pause(self) -> None:
        with self._lock:
            if self._state == DaemonLifecycleState.RUNNING:
                self._state = DaemonLifecycleState.PAUSED

    def resume(self) -> None:
        with self._lock:
            if self._state == DaemonLifecycleState.PAUSED:
                self._state = DaemonLifecycleState.RUNNING

    def run_once(
        self,
        candidates: Sequence[AutonomyCandidateAction],
        executor: Callable[[AutonomyCandidateAction], Any],
        *,
        level: Optional[AutonomyLevel] = None,
        extra_approvals: Sequence[HumanApprovalReceipt] = (),
        now: Optional[float] = None,
    ) -> AutonomyTickReport:
        """Ejecuta un ciclo gobernado con persistencia de aprobaciones ADR-002, inflight tasks y circuit-breaker."""
        ts = float(self._clock_fn()) if now is None else float(now)
        with self._lock:
            if self._state != DaemonLifecycleState.RUNNING:
                raise RuntimeError(
                    f"AutonomyDaemonRunner no admite ticks en estado {self._state.value} (requiere RUNNING)."
                )

        # Renovar lease cooperativo antes de ejecutar el tick
        self.daemon_store.renew_lease(
            self.workspace_id,
            self.owner_id,
            lease_ttl_s=self.lease_ttl_s,
            now=ts,
        )

        # Expirar vencidas y cargar solo recibos APPROVED vigentes (jamás auto-aprueba PENDING)
        stored_receipts = self.daemon_store.get_valid_human_receipts(self.workspace_id, now=ts)
        all_approvals = tuple(stored_receipts) + tuple(extra_approvals)

        def _tracked_executor(cand: AutonomyCandidateAction) -> Any:
            inflight = self.daemon_store.start_inflight_task(
                workspace_id=self.workspace_id,
                action_id=cand.action_id,
                action_name=cand.action_name,
                step_idempotency_key=cand.resolve_idempotency_key(),
                is_mutating=cand.is_mutating,
                owner_id=self.owner_id,
                lease_ttl_s=self.lease_ttl_s,
                now=ts,
            )
            try:
                res = executor(cand)
                self.daemon_store.finish_inflight_task(inflight.task_id, status="COMPLETED", now=ts)
                return res
            except Exception:
                self.daemon_store.finish_inflight_task(inflight.task_id, status="FAILED", now=ts)
                raise

        cand_by_id = {c.action_id: c for c in candidates}
        self._active_tick.set()
        t0 = time.perf_counter()
        try:
            report = self.engine.run_tick(
                workspace_id=self.workspace_id,
                candidates=candidates,
                executor=_tracked_executor,
                level=level,
                approvals=all_approvals,
                now=ts,
            )
        finally:
            self._active_tick.clear()
        tick_ms = round((time.perf_counter() - t0) * 1000.0, 4)

        # Persistir estado exacto del circuit-breaker tras el tick
        self.daemon_store.save_circuit_state(report.circuit_state, now=ts)

        # Encolar de forma durable cualquier acción bloqueada por ADR-002 y emitir trazas reales al Cockpit
        for outcome in report.outcomes:
            cand = cand_by_id.get(outcome.action_id)
            if outcome.status == "BLOCKED_ADR002":
                self.daemon_store.enqueue_pending_approval(
                    workspace_id=self.workspace_id,
                    user_id=self.user_id,
                    action_id=outcome.action_id,
                    action_name=outcome.action_name,
                    step_idempotency_key=outcome.step_idempotency_key,
                    payload_summary=(cand.description if cand is not None else outcome.reason),
                    ttl_seconds=self.approval_ttl_s,
                    now=ts,
                )
            if self._trace_sink is not None:
                try:
                    import hashlib
                    from jarvis.agents.contracts import ToolEffectClass, ToolExecutionTrace

                    is_mut = bool(cand.is_mutating) if cand is not None else (outcome.status == "BLOCKED_ADR002")
                    digest = hashlib.sha256(
                        f"{outcome.action_id}:{outcome.action_name}:{outcome.step_idempotency_key}".encode("utf-8")
                    ).hexdigest()
                    self._trace_sink(
                        ToolExecutionTrace(
                            tool_call_id=f"aut_{uuid.uuid4().hex[:12]}",
                            mission_id=f"autonomy_{self.workspace_id}",
                            worker_id=f"AutonomyDaemon:{self.owner_id}",
                            tool_name=outcome.action_name,
                            effect_class=ToolEffectClass.IS_MUTATING if is_mut else ToolEffectClass.READ_ONLY,
                            workspace_id=self.workspace_id,
                            user_id=self.user_id,
                            sanitized_args={"action_id": outcome.action_id, "status": outcome.status},
                            args_digest=digest,
                            sandbox_verdict=str(outcome.status),
                            approval_request_id=outcome.action_id if outcome.status == "BLOCKED_ADR002" else None,
                            exit_status=0 if outcome.status in ("EXECUTED", "DUPLICATE_SKIPPED") else 1,
                            duration_ms=tick_ms,
                            budget_delta_tool_calls=1 if outcome.status == "EXECUTED" else 0,
                            recorded_at=ts,
                        )
                    )
                except Exception as _exc:
                    _logger.debug("Suppressed non-fatal exception: %s", _exc)

        # Actualizar métricas reales
        with self._lock:
            self._tick_durations_ms.append(tick_ms)
            if report.admitted:
                self._counters["ticks_admitted"] += 1
            elif report.reason == "premature_tick_below_min_cadence":
                self._counters["ticks_rejected_cadence"] += 1
            self._counters["blocked_adr002"] += report.blocked_adr002_count
            self._counters["duplicate_skipped"] += report.duplicate_skipped_count
            if report.circuit_state.state == CircuitState.OPEN:
                self._counters["circuit_open_events"] += 1

        return report

    def shutdown(self, *, drain_timeout_s: float = 5.0) -> DaemonMetricsSnapshot:
        """Apagado ordenado: `RUNNING/PAUSED -> DRAINING -> STOPPED`, WAL checkpoint y liberación de lock."""
        t0 = time.perf_counter()
        with self._lock:
            if self._state == DaemonLifecycleState.STOPPED:
                return self.metrics_snapshot()
            self._state = DaemonLifecycleState.DRAINING

        # Esperar de forma acotada si hay un tick activo drenando
        deadline = time.monotonic() + max(0.0, float(drain_timeout_s))
        while self._active_tick.is_set() and time.monotonic() < deadline:
            self._sleep_fn(0.01)

        # Persistir estado final del circuit-breaker, checkpoint WAL pasivo y liberar lease único
        with self.engine._lock:  # noqa: SLF001
            circuits_copy = list(self.engine._circuits.values())  # noqa: SLF001
        for c_state in circuits_copy:
            self.daemon_store.save_circuit_state(c_state, now=float(self._clock_fn()))

        self.daemon_store.wal_checkpoint_passive()
        self.daemon_store.release_lease(self.workspace_id, self.owner_id)

        drain_ms = round((time.perf_counter() - t0) * 1000.0, 4)
        with self._lock:
            self._drain_duration_ms = drain_ms
            self._state = DaemonLifecycleState.STOPPED

        return self.metrics_snapshot()

    def metrics_snapshot(self, *, now: Optional[float] = None) -> DaemonMetricsSnapshot:
        """Retorna una instantánea inmutable de métricas de latencia y contadores del daemon."""
        ts = float(self._clock_fn()) if now is None else float(now)
        pending_count = len(self.daemon_store.list_approvals(self.workspace_id, status="PENDING", now=ts))
        with self._lock:
            durations = list(self._tick_durations_ms)
            return DaemonMetricsSnapshot(
                workspace_id=self.workspace_id,
                state=self._state,
                tick_duration_p50_ms=_percentile(durations, 50),
                tick_duration_p95_ms=_percentile(durations, 95),
                tick_duration_p99_ms=_percentile(durations, 99),
                recovery_duration_ms=self._recovery_duration_ms,
                drain_duration_ms=self._drain_duration_ms,
                ticks_admitted=self._counters["ticks_admitted"],
                ticks_rejected_cadence=self._counters["ticks_rejected_cadence"],
                blocked_adr002=self._counters["blocked_adr002"],
                duplicate_skipped=self._counters["duplicate_skipped"],
                circuit_open_events=self._counters["circuit_open_events"],
                interrupted_tasks=self._counters["interrupted_tasks"],
                pending_approvals_count=pending_count,
            )


__all__ = [
    "AutonomyDaemonRunner",
    "AutonomyDaemonStore",
    "DaemonBootstrapReport",
    "DaemonLeaseConflictError",
    "DaemonLifecycleState",
    "DaemonMetricsSnapshot",
    "InflightTaskRecord",
    "PendingApprovalRecord",
]
