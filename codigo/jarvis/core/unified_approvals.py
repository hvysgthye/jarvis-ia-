"""
Servicio unificado de aprobaciones humanas (UnifiedApprovalService).

Respaldado por SQLite (`data/jarvis_approvals.db`) con registro de handlers en RAM
para ejecutar de forma diferida las acciones aprobadas por el usuario en 1 clic.
"""

from contextlib import contextmanager
from dataclasses import dataclass
import json
import os
import sqlite3
import threading
import time
from typing import Any, Callable, Dict, Iterator, List, Optional
import uuid


@dataclass(frozen=True)
class ApprovalRecord:
    """Registro inmutable de solicitud de aprobación humana."""

    id: str
    workspace_id: str
    session_id: str
    source: str
    tool_name: str
    summary_es: str
    args_preview: str
    risk_level: str
    status: str
    created_at: float
    resolved_at: Optional[float] = None
    resolution_note: str = ""
    execution_output: Optional[str] = None


@dataclass(frozen=True)
class ApprovalResolutionResult:
    """Resultado inmutable al aprobar o rechazar una acción pendiente."""

    approval: ApprovalRecord
    executed: bool
    execution_success: bool
    execution_output: Optional[str] = None
    error: Optional[str] = None


class UnifiedApprovalService:
    """Bandeja única de aprobaciones humanas (herramientas locales, envíos externos y copiloto)."""

    _ALLOWED_STATUSES = frozenset({"PENDING", "APPROVED", "REJECTED"})

    def __init__(self, db_path: Optional[str] = "data/jarvis_approvals.db") -> None:
        self.db_path = db_path
        self._lock = threading.RLock()
        self._handlers: Dict[str, Callable[[], Any]] = {}
        self._mem_records: Dict[str, ApprovalRecord] = {}
        self._mem_conn: Optional[sqlite3.Connection] = None
        self._is_memory = bool(db_path and (db_path == ":memory:" or str(db_path).startswith("file::memory:")))
        self._closed = False
        if self.db_path:
            self._init_db()

    def _init_db(self) -> None:
        if self.db_path and not self._is_memory and not str(self.db_path).startswith("file:"):
            parent = os.path.dirname(os.path.abspath(self.db_path))
            if parent:
                os.makedirs(parent, exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=15.0, check_same_thread=False)
        if self._is_memory:
            self._mem_conn = conn
            should_close = False
        else:
            should_close = True
        try:
            if not self._is_memory:
                conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA busy_timeout = 5000")
            conn.execute("PRAGMA synchronous = NORMAL")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS hub_approvals (
                    id TEXT PRIMARY KEY,
                    workspace_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    source TEXT NOT NULL,
                    tool_name TEXT NOT NULL,
                    summary_es TEXT NOT NULL,
                    args_preview TEXT NOT NULL,
                    risk_level TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    resolved_at REAL,
                    resolution_note TEXT NOT NULL DEFAULT '',
                    execution_output TEXT
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_hub_approvals_ws_status "
                "ON hub_approvals(workspace_id, status, created_at DESC)"
            )
            conn.commit()
        finally:
            if should_close:
                conn.close()

    @contextmanager
    def _op_conn(self) -> Iterator[sqlite3.Connection]:
        if self._closed:
            raise RuntimeError("UnifiedApprovalService is closed.")
        if self._is_memory:
            if self._mem_conn is None:
                conn = sqlite3.connect(self.db_path, isolation_level=None, timeout=15.0, check_same_thread=False)
                conn.execute("PRAGMA busy_timeout = 5000")
                self._mem_conn = conn
            yield self._mem_conn
            return
        conn = sqlite3.connect(self.db_path, isolation_level=None, timeout=15.0, check_same_thread=False)
        try:
            conn.execute("PRAGMA busy_timeout = 5000")
            conn.execute("PRAGMA synchronous = NORMAL")
            yield conn
        finally:
            conn.close()

    @staticmethod
    def _row_to_record(row: Any) -> ApprovalRecord:
        return ApprovalRecord(
            id=str(row[0]),
            workspace_id=str(row[1]),
            session_id=str(row[2]),
            source=str(row[3]),
            tool_name=str(row[4]),
            summary_es=str(row[5]),
            args_preview=str(row[6]),
            risk_level=str(row[7]),
            status=str(row[8]),
            created_at=float(row[9]),
            resolved_at=float(row[10]) if row[10] is not None else None,
            resolution_note=str(row[11] or ""),
            execution_output=str(row[12]) if row[12] is not None else None,
        )

    @staticmethod
    def _serialize_output(val: Any) -> Optional[str]:
        if val is None:
            return None
        if isinstance(val, str):
            return val
        try:
            return json.dumps(val, ensure_ascii=False)
        except Exception:  # noqa: BLE001
            return str(val)

    def create_approval(
        self,
        *,
        workspace_id: str,
        session_id: str,
        source: str,
        tool_name: str,
        summary_es: str,
        args_preview: str,
        risk_level: str = "CONFIRM",
        handler: Optional[Callable[[], Any]] = None,
    ) -> ApprovalRecord:
        ws = (workspace_id or "default_workspace").strip() or "default_workspace"
        sid = (session_id or "default").strip() or "default"
        app_id = f"apr_{uuid.uuid4().hex[:16]}"
        now = time.time()
        record = ApprovalRecord(
            id=app_id,
            workspace_id=ws,
            session_id=sid,
            source=(source or "hub_agent").strip() or "hub_agent",
            tool_name=(tool_name or "unknown_tool").strip() or "unknown_tool",
            summary_es=(summary_es or "Acción pendiente de autorización.").strip(),
            args_preview=str(args_preview or ""),
            risk_level=(risk_level or "CONFIRM").strip().upper(),
            status="PENDING",
            created_at=now,
        )
        with self._lock:
            if handler is not None:
                self._handlers[app_id] = handler
            if self.db_path:
                with self._op_conn() as conn:
                    conn.execute(
                        """
                        INSERT INTO hub_approvals (
                            id, workspace_id, session_id, source, tool_name, summary_es,
                            args_preview, risk_level, status, created_at, resolved_at,
                            resolution_note, execution_output
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            record.id,
                            record.workspace_id,
                            record.session_id,
                            record.source,
                            record.tool_name,
                            record.summary_es,
                            record.args_preview,
                            record.risk_level,
                            record.status,
                            record.created_at,
                            None,
                            "",
                            None,
                        ),
                    )
            else:
                self._mem_records[app_id] = record
        return record

    def get_approval(self, approval_id: str, workspace_id: Optional[str] = None) -> Optional[ApprovalRecord]:
        aid = (approval_id or "").strip()
        if not aid:
            return None
        ws = workspace_id.strip() if isinstance(workspace_id, str) and workspace_id.strip() else None
        with self._lock:
            if self.db_path:
                with self._op_conn() as conn:
                    if ws is not None:
                        row = conn.execute(
                            """
                            SELECT id, workspace_id, session_id, source, tool_name, summary_es,
                                   args_preview, risk_level, status, created_at, resolved_at,
                                   resolution_note, execution_output
                            FROM hub_approvals WHERE id = ? AND workspace_id = ?
                            """,
                            (aid, ws),
                        ).fetchone()
                    else:
                        row = conn.execute(
                            """
                            SELECT id, workspace_id, session_id, source, tool_name, summary_es,
                                   args_preview, risk_level, status, created_at, resolved_at,
                                   resolution_note, execution_output
                            FROM hub_approvals WHERE id = ?
                            """,
                            (aid,),
                        ).fetchone()
                    return self._row_to_record(row) if row else None
            rec = self._mem_records.get(aid)
            if rec is None:
                return None
            if ws is not None and rec.workspace_id != ws:
                return None
            return rec

    def list_approvals(
        self,
        workspace_id: str,
        status: Optional[str] = "PENDING",
        limit: int = 50,
    ) -> List[ApprovalRecord]:
        ws = (workspace_id or "default_workspace").strip() or "default_workspace"
        safe_limit = max(1, min(int(limit), 200))
        norm_status = status.strip().upper() if isinstance(status, str) and status.strip() else None
        if norm_status is not None and norm_status not in self._ALLOWED_STATUSES:
            raise ValueError(f"Estado de aprobación inválido: '{status}'")

        with self._lock:
            if self.db_path:
                with self._op_conn() as conn:
                    if norm_status is not None:
                        rows = conn.execute(
                            """
                            SELECT id, workspace_id, session_id, source, tool_name, summary_es,
                                   args_preview, risk_level, status, created_at, resolved_at,
                                   resolution_note, execution_output
                            FROM hub_approvals
                            WHERE workspace_id = ? AND status = ?
                            ORDER BY created_at DESC LIMIT ?
                            """,
                            (ws, norm_status, safe_limit),
                        ).fetchall()
                    else:
                        rows = conn.execute(
                            """
                            SELECT id, workspace_id, session_id, source, tool_name, summary_es,
                                   args_preview, risk_level, status, created_at, resolved_at,
                                   resolution_note, execution_output
                            FROM hub_approvals
                            WHERE workspace_id = ?
                            ORDER BY created_at DESC LIMIT ?
                            """,
                            (ws, safe_limit),
                        ).fetchall()
                    return [self._row_to_record(r) for r in rows]

            items = [
                rec
                for rec in self._mem_records.values()
                if rec.workspace_id == ws and (norm_status is None or rec.status == norm_status)
            ]
            items.sort(key=lambda item: item.created_at, reverse=True)
            return items[:safe_limit]

    def resolve_approval(
        self,
        approval_id: str,
        decision: str,
        workspace_id: Optional[str] = None,
        note: str = "",
    ) -> ApprovalResolutionResult:
        norm_raw = (decision or "").strip().lower()
        if norm_raw in ("approve", "approved", "aprobar", "si", "yes"):
            target_status = "APPROVED"
        elif norm_raw in ("reject", "rejected", "rechazar", "no", "deny"):
            target_status = "REJECTED"
        else:
            raise ValueError(f"Decisión inválida '{decision}'. Use 'approve' o 'reject'.")

        aid = (approval_id or "").strip()
        with self._lock:
            existing = self.get_approval(aid, workspace_id=workspace_id)
            if existing is None:
                raise KeyError(f"Aprobación '{approval_id}' no encontrada.")
            if existing.status != "PENDING":
                raise RuntimeError(f"Aprobación '{approval_id}' ya fue resuelta ({existing.status}).")
            handler = self._handlers.pop(aid, None)

        executed = False
        execution_success = True
        execution_output: Optional[str] = None
        error_msg: Optional[str] = None

        if target_status == "APPROVED" and handler is not None:
            executed = True
            try:
                raw_res = handler()
                if isinstance(raw_res, tuple) and len(raw_res) == 2 and isinstance(raw_res[0], bool):
                    execution_success = bool(raw_res[0])
                    execution_output = self._serialize_output(raw_res[1])
                    if not execution_success:
                        error_msg = execution_output or "Falló la ejecución de la herramienta aprobada."
                elif hasattr(raw_res, "success") and hasattr(raw_res, "output"):
                    execution_success = bool(getattr(raw_res, "success"))
                    execution_output = self._serialize_output(getattr(raw_res, "output"))
                    if not execution_success:
                        error_msg = str(getattr(raw_res, "error", None) or execution_output or "Falló la ejecución.")
                else:
                    execution_output = self._serialize_output(raw_res)
            except Exception as exc:  # noqa: BLE001
                execution_success = False
                error_msg = str(exc)
                execution_output = f"Error ejecutando '{existing.tool_name}': {exc}"

        resolved_at = time.time()
        updated = ApprovalRecord(
            id=existing.id,
            workspace_id=existing.workspace_id,
            session_id=existing.session_id,
            source=existing.source,
            tool_name=existing.tool_name,
            summary_es=existing.summary_es,
            args_preview=existing.args_preview,
            risk_level=existing.risk_level,
            status=target_status,
            created_at=existing.created_at,
            resolved_at=resolved_at,
            resolution_note=str(note or ""),
            execution_output=execution_output,
        )

        with self._lock:
            if self.db_path:
                with self._op_conn() as conn:
                    conn.execute(
                        """
                        UPDATE hub_approvals
                        SET status = ?, resolved_at = ?, resolution_note = ?, execution_output = ?
                        WHERE id = ?
                        """,
                        (
                            updated.status,
                            updated.resolved_at,
                            updated.resolution_note,
                            updated.execution_output,
                            updated.id,
                        ),
                    )
            else:
                self._mem_records[updated.id] = updated

        return ApprovalResolutionResult(
            approval=updated,
            executed=executed,
            execution_success=execution_success,
            execution_output=execution_output,
            error=error_msg,
        )

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._handlers.clear()
            if self._mem_conn is not None:
                try:
                    self._mem_conn.close()
                except sqlite3.Error:
                    pass
                self._mem_conn = None
