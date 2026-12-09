"""
Almacén SQLite WAL de Cadencias Conservadoras e Idempotencia para Autonomy Engine (ADR-021, ADR-002).

Garantías:
- Niveles formales de autonomía: `N0_OFF`, `N1_OBSERVE`, `N2_CONSERVATIVE`, `N3_GUARDED`.
- Cadencia mínima inquebrantable: >= 300s (5m) en N2 y >= 900s (15m) en N3; rechazo de ticks prematuros.
- Pausa automática tras `max_consecutive_failures` (default 2) fallos seguidos por `(workspace_id, level)`.
- Deduplicación persistente en SQLite WAL por `step_idempotency_key` con ventana de 24h (86,400s).
"""

from dataclasses import dataclass
from enum import Enum
import hashlib
import os
import sqlite3
import threading
import time
from typing import Optional

N2_MIN_CADENCE_SECONDS = 300.0
N3_MIN_CADENCE_SECONDS = 900.0
N3_MAX_CADENCE_SECONDS = 1800.0
DEFAULT_DEDUP_WINDOW_SECONDS = 86400.0  # 24 horas


class AutonomyLevel(Enum):
    N0_OFF = "N0_OFF"
    N1_OBSERVE = "N1_OBSERVE"
    N2_CONSERVATIVE = "N2_CONSERVATIVE"
    N3_GUARDED = "N3_GUARDED"


@dataclass(frozen=True)
class AutonomyPolicy:
    """Política conservadora inmutable del Autonomy Engine (ADR-021 / ADR-002)."""

    level: AutonomyLevel = AutonomyLevel.N2_CONSERVATIVE
    n2_min_cadence_s: float = N2_MIN_CADENCE_SECONDS
    n3_min_cadence_s: float = N3_MIN_CADENCE_SECONDS
    n3_max_cadence_s: float = N3_MAX_CADENCE_SECONDS
    max_consecutive_failures: int = 2
    dedup_window_s: float = DEFAULT_DEDUP_WINDOW_SECONDS
    require_adr002_confirmation_on_mutation: bool = True

    def __post_init__(self) -> None:
        if float(self.n2_min_cadence_s) < N2_MIN_CADENCE_SECONDS:
            raise ValueError(
                f"ADR-021 violado: n2_min_cadence_s debe ser >= {N2_MIN_CADENCE_SECONDS}s (5m)."
            )
        if float(self.n3_min_cadence_s) < N3_MIN_CADENCE_SECONDS:
            raise ValueError(
                f"ADR-021 violado: n3_min_cadence_s debe ser >= {N3_MIN_CADENCE_SECONDS}s (15m)."
            )
        if float(self.n3_max_cadence_s) < float(self.n3_min_cadence_s):
            raise ValueError("n3_max_cadence_s debe ser >= n3_min_cadence_s.")
        if int(self.max_consecutive_failures) < 1:
            raise ValueError("max_consecutive_failures debe ser >= 1.")
        if float(self.dedup_window_s) <= 0.0:
            raise ValueError("dedup_window_s debe ser > 0.")

    def min_cadence_for(self, level: AutonomyLevel) -> float:
        if level == AutonomyLevel.N2_CONSERVATIVE:
            return float(self.n2_min_cadence_s)
        if level == AutonomyLevel.N3_GUARDED:
            return float(self.n3_min_cadence_s)
        if level == AutonomyLevel.N1_OBSERVE:
            return 0.0
        return float("inf")


@dataclass(frozen=True)
class HeartbeatCadenceDecision:
    """Decisión inmutable de admisión o rechazo de un tick de heartbeat."""

    allowed: bool
    workspace_id: str
    level: AutonomyLevel
    reason: str
    min_cadence_s: float
    elapsed_since_last_s: Optional[float]
    remaining_wait_s: float
    next_allowed_at: float
    consecutive_failures: int
    evaluated_at: float


@dataclass(frozen=True)
class IdempotencyReceipt:
    """Recibo inmutable del intento de reclamar una `step_idempotency_key` en ventana de 24h."""

    step_idempotency_key: str
    workspace_id: str
    action_name: str
    level: AutonomyLevel
    accepted: bool
    duplicate: bool
    recorded_at: float
    expires_at: float
    status: str


def compute_step_idempotency_key(
    workspace_id: str,
    action_name: str,
    window_bucket: str,
    payload_fingerprint: str = "",
) -> str:
    """Genera una clave determinista de idempotencia por paso (ADR-021)."""
    raw = f"{workspace_id.strip()}|{action_name.strip()}|{window_bucket.strip()}|{payload_fingerprint.strip()}"
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]
    return f"idem_{digest}"


class AutonomyCadenceAndIdempotencyStore:
    """Almacén SQLite WAL thread-safe para cadencias N2/N3 e idempotencia 24h."""

    def __init__(
        self,
        db_path: str,
        policy: Optional[AutonomyPolicy] = None,
    ) -> None:
        if not db_path or db_path == ":memory:" or str(db_path).startswith("file:"):
            raise ValueError("AutonomyCadenceAndIdempotencyStore requiere un archivo SQLite persistente.")
        self.db_path = os.path.abspath(db_path)
        self.policy = policy or AutonomyPolicy()
        self._lock = threading.RLock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10.0)
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA secure_delete = ON")
        return conn

    def _init_db(self) -> None:
        parent = os.path.dirname(self.db_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    conn.execute(
                        """
                        CREATE TABLE IF NOT EXISTS autonomy_cadence_state (
                            workspace_id TEXT NOT NULL,
                            level TEXT NOT NULL,
                            last_tick_at REAL,
                            consecutive_failures INTEGER NOT NULL DEFAULT 0,
                            updated_at REAL NOT NULL,
                            PRIMARY KEY (workspace_id, level)
                        )
                        """
                    )
                    conn.execute(
                        """
                        CREATE TABLE IF NOT EXISTS autonomy_idempotency (
                            step_idempotency_key TEXT PRIMARY KEY,
                            workspace_id TEXT NOT NULL,
                            action_name TEXT NOT NULL,
                            level TEXT NOT NULL,
                            status TEXT NOT NULL,
                            recorded_at REAL NOT NULL,
                            expires_at REAL NOT NULL
                        )
                        """
                    )
                    conn.execute(
                        "CREATE INDEX IF NOT EXISTS idx_autonomy_idem_ws_exp ON autonomy_idempotency(workspace_id, expires_at)"
                    )
            finally:
                conn.close()

    def evaluate_and_record_tick(
        self,
        workspace_id: str,
        level: Optional[AutonomyLevel] = None,
        *,
        now: Optional[float] = None,
        policy: Optional[AutonomyPolicy] = None,
        commit_tick: bool = True,
    ) -> HeartbeatCadenceDecision:
        """Evalúa si un tick cumple la cadencia mínima N2/N3 y circuito de fallos; lo registra si se admite."""
        ws = (workspace_id or "").strip()
        if not ws:
            raise ValueError("workspace_id no puede estar vacío.")

        eff_policy = policy or self.policy
        eff_level = level or eff_policy.level
        ts = time.time() if now is None else float(now)
        min_cadence = eff_policy.min_cadence_for(eff_level)

        if eff_level == AutonomyLevel.N0_OFF:
            return HeartbeatCadenceDecision(
                allowed=False,
                workspace_id=ws,
                level=eff_level,
                reason="autonomy_disabled_n0_off",
                min_cadence_s=min_cadence,
                elapsed_since_last_s=None,
                remaining_wait_s=float("inf"),
                next_allowed_at=float("inf"),
                consecutive_failures=0,
                evaluated_at=ts,
            )

        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    """
                    SELECT last_tick_at, consecutive_failures
                    FROM autonomy_cadence_state
                    WHERE workspace_id = ? AND level = ?
                    """,
                    (ws, eff_level.value),
                ).fetchone()

                last_tick_at = float(row[0]) if (row and row[0] is not None) else None
                failures = int(row[1]) if row else 0

                if failures >= eff_policy.max_consecutive_failures:
                    return HeartbeatCadenceDecision(
                        allowed=False,
                        workspace_id=ws,
                        level=eff_level,
                        reason="paused_max_consecutive_failures",
                        min_cadence_s=min_cadence,
                        elapsed_since_last_s=(ts - last_tick_at) if last_tick_at is not None else None,
                        remaining_wait_s=float("inf"),
                        next_allowed_at=float("inf"),
                        consecutive_failures=failures,
                        evaluated_at=ts,
                    )

                elapsed: Optional[float] = None
                if last_tick_at is not None:
                    elapsed = max(0.0, ts - last_tick_at)
                    if elapsed < min_cadence:
                        remaining = round(min_cadence - elapsed, 6)
                        return HeartbeatCadenceDecision(
                            allowed=False,
                            workspace_id=ws,
                            level=eff_level,
                            reason="premature_tick_below_min_cadence",
                            min_cadence_s=min_cadence,
                            elapsed_since_last_s=round(elapsed, 6),
                            remaining_wait_s=remaining,
                            next_allowed_at=last_tick_at + min_cadence,
                            consecutive_failures=failures,
                            evaluated_at=ts,
                        )

                if commit_tick:
                    with conn:
                        conn.execute(
                            """
                            INSERT INTO autonomy_cadence_state
                                (workspace_id, level, last_tick_at, consecutive_failures, updated_at)
                            VALUES (?, ?, ?, ?, ?)
                            ON CONFLICT(workspace_id, level) DO UPDATE SET
                                last_tick_at = excluded.last_tick_at,
                                updated_at = excluded.updated_at
                            """,
                            (ws, eff_level.value, ts, failures, ts),
                        )

                return HeartbeatCadenceDecision(
                    allowed=True,
                    workspace_id=ws,
                    level=eff_level,
                    reason="tick_admitted",
                    min_cadence_s=min_cadence,
                    elapsed_since_last_s=round(elapsed, 6) if elapsed is not None else None,
                    remaining_wait_s=0.0,
                    next_allowed_at=ts + min_cadence,
                    consecutive_failures=failures,
                    evaluated_at=ts,
                )
            finally:
                conn.close()

    def record_tick_outcome(
        self,
        workspace_id: str,
        level: AutonomyLevel,
        *,
        success: bool,
        now: Optional[float] = None,
    ) -> int:
        """Actualiza el contador de fallos consecutivos (0 en éxito, +1 en fallo)."""
        ws = (workspace_id or "").strip()
        if not ws:
            raise ValueError("workspace_id no puede estar vacío.")
        ts = time.time() if now is None else float(now)

        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    """
                    SELECT last_tick_at, consecutive_failures
                    FROM autonomy_cadence_state
                    WHERE workspace_id = ? AND level = ?
                    """,
                    (ws, level.value),
                ).fetchone()
                last_tick = row[0] if row else None
                prev_failures = int(row[1]) if row else 0
                next_failures = 0 if success else prev_failures + 1
                with conn:
                    conn.execute(
                        """
                        INSERT INTO autonomy_cadence_state
                            (workspace_id, level, last_tick_at, consecutive_failures, updated_at)
                        VALUES (?, ?, ?, ?, ?)
                        ON CONFLICT(workspace_id, level) DO UPDATE SET
                            consecutive_failures = excluded.consecutive_failures,
                            updated_at = excluded.updated_at
                        """,
                        (ws, level.value, last_tick, next_failures, ts),
                    )
                return next_failures
            finally:
                conn.close()

    def reset_failures(self, workspace_id: str, level: AutonomyLevel) -> None:
        """Reinicia el circuito de fallos tras revisión del operador."""
        self.record_tick_outcome(workspace_id, level, success=True)

    def claim_idempotency_key(
        self,
        workspace_id: str,
        step_idempotency_key: str,
        action_name: str,
        level: AutonomyLevel,
        *,
        now: Optional[float] = None,
        dedup_window_s: Optional[float] = None,
    ) -> IdempotencyReceipt:
        """Reclama atómicamente una `step_idempotency_key` en ventana de 24h evitando ejecuciones duplicadas."""
        ws = (workspace_id or "").strip()
        key = (step_idempotency_key or "").strip()
        act = (action_name or "").strip()
        if not ws or not key or not act:
            raise ValueError("workspace_id, step_idempotency_key y action_name son obligatorios.")

        ts = time.time() if now is None else float(now)
        window = float(dedup_window_s if dedup_window_s is not None else self.policy.dedup_window_s)
        if window <= 0.0:
            raise ValueError("dedup_window_s debe ser > 0.")

        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    existing = conn.execute(
                        """
                        SELECT workspace_id, action_name, level, status, recorded_at, expires_at
                        FROM autonomy_idempotency
                        WHERE step_idempotency_key = ?
                        """,
                        (key,),
                    ).fetchone()

                    if existing is not None:
                        ex_ws, ex_act, ex_lvl, ex_status, ex_rec, ex_exp = existing
                        if float(ex_exp) > ts:
                            return IdempotencyReceipt(
                                step_idempotency_key=key,
                                workspace_id=str(ex_ws),
                                action_name=str(ex_act),
                                level=AutonomyLevel(str(ex_lvl)),
                                accepted=False,
                                duplicate=True,
                                recorded_at=float(ex_rec),
                                expires_at=float(ex_exp),
                                status=f"DUPLICATE_OF_{ex_status}",
                            )
                        conn.execute(
                            "DELETE FROM autonomy_idempotency WHERE step_idempotency_key = ?",
                            (key,),
                        )

                    expires_at = ts + window
                    conn.execute(
                        """
                        INSERT INTO autonomy_idempotency
                            (step_idempotency_key, workspace_id, action_name, level, status, recorded_at, expires_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (key, ws, act, level.value, "CLAIMED", ts, expires_at),
                    )
                    return IdempotencyReceipt(
                        step_idempotency_key=key,
                        workspace_id=ws,
                        action_name=act,
                        level=level,
                        accepted=True,
                        duplicate=False,
                        recorded_at=ts,
                        expires_at=expires_at,
                        status="CLAIMED",
                    )
            finally:
                conn.close()

    def mark_idempotency_status(self, step_idempotency_key: str, status: str) -> None:
        key = (step_idempotency_key or "").strip()
        if not key or not status.strip():
            raise ValueError("step_idempotency_key y status son obligatorios.")
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    conn.execute(
                        "UPDATE autonomy_idempotency SET status = ? WHERE step_idempotency_key = ?",
                        (status.strip(), key),
                    )
            finally:
                conn.close()

    def purge_expired_idempotency(self, *, now: Optional[float] = None) -> int:
        ts = time.time() if now is None else float(now)
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    cur = conn.execute(
                        "DELETE FROM autonomy_idempotency WHERE expires_at <= ?",
                        (ts,),
                    )
                    return int(cur.rowcount)
            finally:
                conn.close()
