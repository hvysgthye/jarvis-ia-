"""
Monitor Proactivo Omnicanal (ProactiveOmnichannelMonitor).
Supervisa periódicamente correos no leídos urgentes en Gmail, sincroniza documentos
de Google Drive hacia MemoryEngine (FTS5/Vector) y envía alertas proactivas al
propietario vía WhatsApp.
"""

from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass
import os
import sqlite3
import threading
import time
import uuid
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

from jarvis.agents.contracts import AgentTaskRequest, ExecutionContext
import logging

_logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ReminderRecord:
    """Registro inmutable de recordatorio programado."""

    id: str
    workspace_id: str
    title: str
    due_at: float
    status: str
    created_at: float
    triggered_at: Optional[float] = None


@dataclass(frozen=True)
class NotificationRecord:
    """Registro inmutable de notificación proactiva en el Start Hub."""

    id: str
    workspace_id: str
    category: str
    title: str
    message: str
    source: str
    acked: bool
    created_at: float
    acked_at: Optional[float] = None


class NotificationStore:
    """Almacén SQLite de recordatorios y notificaciones proactivas (data/jarvis_notifications.db)."""

    def __init__(self, db_path: Optional[str] = "data/jarvis_notifications.db") -> None:
        self.db_path = db_path
        self._lock = threading.RLock()
        self._mem_reminders: Dict[str, ReminderRecord] = {}
        self._mem_notifications: Dict[str, NotificationRecord] = {}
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
                CREATE TABLE IF NOT EXISTS hub_reminders (
                    id TEXT PRIMARY KEY,
                    workspace_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    due_at REAL NOT NULL,
                    status TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    triggered_at REAL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_hub_rem_ws_due ON hub_reminders(workspace_id, status, due_at)"
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS hub_notifications (
                    id TEXT PRIMARY KEY,
                    workspace_id TEXT NOT NULL,
                    category TEXT NOT NULL,
                    title TEXT NOT NULL,
                    message TEXT NOT NULL,
                    source TEXT NOT NULL,
                    acked INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL,
                    acked_at REAL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_hub_notif_ws_ack ON hub_notifications(workspace_id, acked, created_at DESC)"
            )
            conn.commit()
        finally:
            if should_close:
                conn.close()

    @contextmanager
    def _op_conn(self) -> Iterator[sqlite3.Connection]:
        if self._closed:
            raise RuntimeError("NotificationStore is closed.")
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
    def _row_to_reminder(row: Any) -> ReminderRecord:
        return ReminderRecord(
            id=str(row[0]),
            workspace_id=str(row[1]),
            title=str(row[2]),
            due_at=float(row[3]),
            status=str(row[4]),
            created_at=float(row[5]),
            triggered_at=float(row[6]) if row[6] is not None else None,
        )

    @staticmethod
    def _row_to_notification(row: Any) -> NotificationRecord:
        return NotificationRecord(
            id=str(row[0]),
            workspace_id=str(row[1]),
            category=str(row[2]),
            title=str(row[3]),
            message=str(row[4]),
            source=str(row[5]),
            acked=bool(row[6]),
            created_at=float(row[7]),
            acked_at=float(row[8]) if row[8] is not None else None,
        )

    def create_reminder(self, workspace_id: str, title: str, due_at: float) -> ReminderRecord:
        ws = (workspace_id or "default_workspace").strip() or "default_workspace"
        clean_title = (title or "").strip()
        if not clean_title:
            raise ValueError("El título del recordatorio no puede estar vacío.")
        now = time.time()
        rec = ReminderRecord(
            id=f"rem_{uuid.uuid4().hex[:14]}",
            workspace_id=ws,
            title=clean_title,
            due_at=float(due_at),
            status="PENDING",
            created_at=now,
        )
        with self._lock:
            if self.db_path:
                with self._op_conn() as conn:
                    conn.execute(
                        """
                        INSERT INTO hub_reminders (id, workspace_id, title, due_at, status, created_at, triggered_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (rec.id, rec.workspace_id, rec.title, rec.due_at, rec.status, rec.created_at, None),
                    )
            else:
                self._mem_reminders[rec.id] = rec
        return rec

    def list_reminders(
        self,
        workspace_id: str,
        status: Optional[str] = None,
        limit: int = 50,
    ) -> List[ReminderRecord]:
        ws = (workspace_id or "default_workspace").strip() or "default_workspace"
        safe_limit = max(1, min(int(limit), 200))
        norm_status = status.strip().upper() if isinstance(status, str) and status.strip() else None
        with self._lock:
            if self.db_path:
                with self._op_conn() as conn:
                    if norm_status:
                        rows = conn.execute(
                            """
                            SELECT id, workspace_id, title, due_at, status, created_at, triggered_at
                            FROM hub_reminders WHERE workspace_id = ? AND status = ?
                            ORDER BY due_at ASC LIMIT ?
                            """,
                            (ws, norm_status, safe_limit),
                        ).fetchall()
                    else:
                        rows = conn.execute(
                            """
                            SELECT id, workspace_id, title, due_at, status, created_at, triggered_at
                            FROM hub_reminders WHERE workspace_id = ?
                            ORDER BY due_at ASC LIMIT ?
                            """,
                            (ws, safe_limit),
                        ).fetchall()
                    return [self._row_to_reminder(r) for r in rows]
            items = [
                r
                for r in self._mem_reminders.values()
                if r.workspace_id == ws and (norm_status is None or r.status == norm_status)
            ]
            items.sort(key=lambda r: r.due_at)
            return items[:safe_limit]

    def create_notification(
        self,
        workspace_id: str,
        category: str,
        title: str,
        message: str,
        source: str = "system",
    ) -> NotificationRecord:
        ws = (workspace_id or "default_workspace").strip() or "default_workspace"
        now = time.time()
        rec = NotificationRecord(
            id=f"ntf_{uuid.uuid4().hex[:14]}",
            workspace_id=ws,
            category=(category or "info").strip().lower(),
            title=(title or "Notificación").strip(),
            message=(message or "").strip(),
            source=(source or "system").strip(),
            acked=False,
            created_at=now,
        )
        with self._lock:
            if self.db_path:
                with self._op_conn() as conn:
                    conn.execute(
                        """
                        INSERT INTO hub_notifications (
                            id, workspace_id, category, title, message, source, acked, created_at, acked_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (rec.id, rec.workspace_id, rec.category, rec.title, rec.message, rec.source, 0, rec.created_at, None),
                    )
            else:
                self._mem_notifications[rec.id] = rec
        return rec

    def trigger_due_reminders(
        self,
        workspace_id: Optional[str] = None,
        now: Optional[float] = None,
    ) -> List[NotificationRecord]:
        ts = float(now if now is not None else time.time())
        ws_filter = workspace_id.strip() if isinstance(workspace_id, str) and workspace_id.strip() else None
        emitted: List[NotificationRecord] = []
        with self._lock:
            if self.db_path:
                with self._op_conn() as conn:
                    if ws_filter:
                        due_rows = conn.execute(
                            """
                            SELECT id, workspace_id, title, due_at, status, created_at, triggered_at
                            FROM hub_reminders WHERE workspace_id = ? AND status = 'PENDING' AND due_at <= ?
                            """,
                            (ws_filter, ts),
                        ).fetchall()
                    else:
                        due_rows = conn.execute(
                            """
                            SELECT id, workspace_id, title, due_at, status, created_at, triggered_at
                            FROM hub_reminders WHERE status = 'PENDING' AND due_at <= ?
                            """,
                            (ts,),
                        ).fetchall()
                    for row in due_rows:
                        rem = self._row_to_reminder(row)
                        conn.execute(
                            "UPDATE hub_reminders SET status = 'TRIGGERED', triggered_at = ? WHERE id = ?",
                            (ts, rem.id),
                        )
                        emitted.append(
                            self.create_notification(
                                workspace_id=rem.workspace_id,
                                category="reminder",
                                title="Recordatorio",
                                message=rem.title,
                                source="reminders",
                            )
                        )
            else:
                for rem_id, rem in list(self._mem_reminders.items()):
                    if rem.status == "PENDING" and rem.due_at <= ts and (ws_filter is None or rem.workspace_id == ws_filter):
                        self._mem_reminders[rem_id] = ReminderRecord(
                            id=rem.id,
                            workspace_id=rem.workspace_id,
                            title=rem.title,
                            due_at=rem.due_at,
                            status="TRIGGERED",
                            created_at=rem.created_at,
                            triggered_at=ts,
                        )
                        emitted.append(
                            self.create_notification(
                                workspace_id=rem.workspace_id,
                                category="reminder",
                                title="Recordatorio",
                                message=rem.title,
                                source="reminders",
                            )
                        )
        return emitted

    def list_notifications(
        self,
        workspace_id: str,
        include_acked: bool = False,
        limit: int = 50,
    ) -> List[NotificationRecord]:
        ws = (workspace_id or "default_workspace").strip() or "default_workspace"
        safe_limit = max(1, min(int(limit), 200))
        with self._lock:
            if self.db_path:
                with self._op_conn() as conn:
                    if include_acked:
                        rows = conn.execute(
                            """
                            SELECT id, workspace_id, category, title, message, source, acked, created_at, acked_at
                            FROM hub_notifications WHERE workspace_id = ?
                            ORDER BY created_at DESC LIMIT ?
                            """,
                            (ws, safe_limit),
                        ).fetchall()
                    else:
                        rows = conn.execute(
                            """
                            SELECT id, workspace_id, category, title, message, source, acked, created_at, acked_at
                            FROM hub_notifications WHERE workspace_id = ? AND acked = 0
                            ORDER BY created_at DESC LIMIT ?
                            """,
                            (ws, safe_limit),
                        ).fetchall()
                    return [self._row_to_notification(r) for r in rows]
            items = [
                n
                for n in self._mem_notifications.values()
                if n.workspace_id == ws and (include_acked or not n.acked)
            ]
            items.sort(key=lambda n: n.created_at, reverse=True)
            return items[:safe_limit]

    def ack_notification(self, notification_id: str, workspace_id: Optional[str] = None) -> Optional[NotificationRecord]:
        nid = (notification_id or "").strip()
        if not nid:
            return None
        ws = workspace_id.strip() if isinstance(workspace_id, str) and workspace_id.strip() else None
        now = time.time()
        with self._lock:
            if self.db_path:
                with self._op_conn() as conn:
                    if ws:
                        row = conn.execute(
                            """
                            SELECT id, workspace_id, category, title, message, source, acked, created_at, acked_at
                            FROM hub_notifications WHERE id = ? AND workspace_id = ?
                            """,
                            (nid, ws),
                        ).fetchone()
                    else:
                        row = conn.execute(
                            """
                            SELECT id, workspace_id, category, title, message, source, acked, created_at, acked_at
                            FROM hub_notifications WHERE id = ?
                            """,
                            (nid,),
                        ).fetchone()
                    if not row:
                        return None
                    conn.execute(
                        "UPDATE hub_notifications SET acked = 1, acked_at = ? WHERE id = ?",
                        (now, nid),
                    )
                    rec = self._row_to_notification(row)
                    return NotificationRecord(
                        id=rec.id,
                        workspace_id=rec.workspace_id,
                        category=rec.category,
                        title=rec.title,
                        message=rec.message,
                        source=rec.source,
                        acked=True,
                        created_at=rec.created_at,
                        acked_at=now,
                    )
            rec = self._mem_notifications.get(nid)
            if rec is None or (ws is not None and rec.workspace_id != ws):
                return None
            updated = NotificationRecord(
                id=rec.id,
                workspace_id=rec.workspace_id,
                category=rec.category,
                title=rec.title,
                message=rec.message,
                source=rec.source,
                acked=True,
                created_at=rec.created_at,
                acked_at=now,
            )
            self._mem_notifications[nid] = updated
            return updated

    def close(self) -> None:
        with self._lock:
            self._closed = True
            if self._mem_conn is not None:
                try:
                    self._mem_conn.close()
                except sqlite3.Error:
                    pass
                self._mem_conn = None


@dataclass(frozen=True)
class ProactiveCheckResult:
    """Resultado inmutable de un ciclo de supervisión proactiva omnicanal."""

    checked_at: float
    unread_emails_count: int = 0
    urgent_emails_count: int = 0
    urgent_subjects: Tuple[str, ...] = ()
    drive_chunks_synced: int = 0
    owner_notified: bool = False
    alert_text: str = ""
    errors: Tuple[str, ...] = ()


class ProactiveOmnichannelMonitor:
    """Ejecuta ciclos de revisión de Gmail + sincronización de Drive con alertas por WhatsApp."""

    DEFAULT_URGENT_KEYWORDS: Tuple[str, ...] = (
        "urgente",
        "urgent",
        "importante",
        "important",
        "factura",
        "invoice",
        "pago",
        "contrato",
        "deadline",
        "alerta",
        "crítico",
        "critico",
    )

    def __init__(
        self,
        gmail_capability: Optional[Any] = None,
        gdrive_capability: Optional[Any] = None,
        whatsapp_adapter: Optional[Any] = None,
        workspace_id: str = "default_workspace",
        drive_folder_id: Optional[str] = None,
        urgent_keywords: Optional[Tuple[str, ...]] = None,
        interval_seconds: float = 300.0,
        hud_notifier: Optional[Callable[..., Any]] = None,
        notification_store: Optional[NotificationStore] = None,
    ):
        self._gmail_capability = gmail_capability
        self._gdrive_capability = gdrive_capability
        self._whatsapp_adapter = whatsapp_adapter
        self._workspace_id = workspace_id
        self._drive_folder_id = drive_folder_id
        self._urgent_keywords = tuple(
            kw.lower() for kw in (urgent_keywords or self.DEFAULT_URGENT_KEYWORDS)
        )
        self._interval_seconds = max(5.0, float(interval_seconds))
        self._hud_notifier = hud_notifier
        self._notification_store = notification_store

        self._lock = threading.RLock()
        self._max_seen_emails: int = 5000
        self._seen_email_ids: "OrderedDict[str, float]" = OrderedDict()
        self._last_result: Optional[ProactiveCheckResult] = None
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def _is_urgent_email(self, msg: Dict[str, Any]) -> bool:
        if bool(msg.get("is_urgent")) or bool(msg.get("urgent")):
            return True
        labels = [str(lbl).upper() for lbl in (msg.get("labels") or msg.get("labelIds") or [])]
        if "IMPORTANT" in labels:
            return True
        haystack = " ".join(
            [
                str(msg.get("subject", "") or ""),
                str(msg.get("snippet", "") or ""),
                str(msg.get("from", "") or ""),
            ]
        ).lower()
        return any(kw in haystack for kw in self._urgent_keywords)

    def _emit_hud(self, workspace_id: str, text: str, tag: str = "OMNICANAL") -> None:
        if self._hud_notifier is None:
            return
        try:
            self._hud_notifier(
                workspace_id=workspace_id,
                role="jarvis",
                text=text,
                event_tag=tag,
                event_msg=text[:180],
            )
        except Exception as _exc:
            _logger.debug("Suppressed non-fatal exception: %s", _exc)

    def run_cycle(
        self,
        workspace_id: Optional[str] = None,
        drive_folder_id: Optional[str] = None,
        gmail_query: str = "is:unread",
        notify_owner: bool = True,
        max_emails: int = 10,
    ) -> ProactiveCheckResult:
        ws = (workspace_id or self._workspace_id or "default_workspace").strip()
        folder = drive_folder_id if drive_folder_id is not None else self._drive_folder_id
        now = time.time()
        unread_count = 0
        urgent_subjects: List[str] = []
        errors: List[str] = []
        chunks_synced = 0
        owner_notified = False
        alert_text = ""

        if self._gmail_capability is not None:
            try:
                gmail_req = AgentTaskRequest(
                    task_id=f"proactive_gmail_{uuid.uuid4().hex}",
                    mission_id=f"proactive_{int(now)}",
                    agent_type="GMAIL_CAPABILITY",
                    objective="Supervisión proactiva de correos no leídos",
                    execution_context=ExecutionContext(
                        workspace_id=ws,
                        user_id="jarvis_proactive_monitor",
                    ),
                    parameters={
                        "action": "list_unread",
                        "query": gmail_query,
                        "max_results": max_emails,
                    },
                )
                gmail_res = self._gmail_capability.execute(gmail_req)
                if gmail_res.success:
                    messages = list((gmail_res.data or {}).get("messages", []) or [])
                    unread_count = len(messages)
                    new_urgent_lines: List[str] = []
                    with self._lock:
                        for msg in messages:
                            msg_id = str(msg.get("id") or msg.get("threadId") or "")
                            if msg_id and msg_id in self._seen_email_ids:
                                continue
                            if self._is_urgent_email(msg):
                                if msg_id:
                                    self._seen_email_ids[msg_id] = now
                                    self._seen_email_ids.move_to_end(msg_id)
                                    while len(self._seen_email_ids) > self._max_seen_emails:
                                        self._seen_email_ids.popitem(last=False)
                                subj = str(msg.get("subject") or "(Sin asunto)")
                                sender = str(msg.get("from") or "Remitente desconocido")
                                urgent_subjects.append(subj)
                                new_urgent_lines.append(f"- {subj} (de {sender})")

                    if new_urgent_lines:
                        alert_text = (
                            f"[ALERTA GMAIL] {len(new_urgent_lines)} correo(s) urgente(s) sin leer:\n"
                            + "\n".join(new_urgent_lines[:5])
                        )
                        self._emit_hud(ws, alert_text, tag="GMAIL_ALERT")
                        if self._notification_store is not None:
                            try:
                                self._notification_store.create_notification(
                                    workspace_id=ws,
                                    category="gmail",
                                    title=f"{len(new_urgent_lines)} correo(s) urgente(s)",
                                    message=alert_text,
                                    source="proactive_monitor",
                                )
                            except Exception as _exc:  # noqa: BLE001
                                _logger.debug("NotificationStore error: %s", _exc)
                        if notify_owner and self._whatsapp_adapter is not None:
                            owner_notified = bool(
                                self._whatsapp_adapter.notify_owner(
                                    alert_text, workspace_id=ws, auto_send=True
                                )
                            )
                elif gmail_res.error_message:
                    errors.append(f"gmail: {gmail_res.error_message}")
            except Exception as exc:
                errors.append(f"gmail_exception: {exc}")

        if self._gdrive_capability is not None:
            try:
                drive_params: Dict[str, Any] = {
                    "action": "sync_knowledge_folder",
                    "max_files": 25,
                }
                if folder:
                    drive_params["folder_id"] = folder
                drive_req = AgentTaskRequest(
                    task_id=f"proactive_drive_{uuid.uuid4().hex}",
                    mission_id=f"proactive_{int(now)}",
                    agent_type="GDRIVE_CAPABILITY",
                    objective="Sincronización proactiva de carpeta de conocimiento en Drive",
                    execution_context=ExecutionContext(
                        workspace_id=ws,
                        user_id="jarvis_proactive_monitor",
                    ),
                    parameters=drive_params,
                )
                drive_res = self._gdrive_capability.execute(drive_req)
                if drive_res.success:
                    drive_data = drive_res.data or {}
                    chunks_synced = int(
                        drive_data.get("indexed_chunks")
                        or drive_data.get("chunks_indexed")
                        or 0
                    )
                    if chunks_synced > 0:
                        self._emit_hud(
                            ws,
                            f"Drive sincronizado: {chunks_synced} fragmentos indexados en memoria cognitiva.",
                            tag="DRIVE_SYNC",
                        )
                elif drive_res.error_message:
                    errors.append(f"gdrive: {drive_res.error_message}")
            except Exception as exc:
                errors.append(f"gdrive_exception: {exc}")

        result = ProactiveCheckResult(
            checked_at=now,
            unread_emails_count=unread_count,
            urgent_emails_count=len(urgent_subjects),
            urgent_subjects=tuple(urgent_subjects),
            drive_chunks_synced=chunks_synced,
            owner_notified=owner_notified,
            alert_text=alert_text,
            errors=tuple(errors),
        )
        with self._lock:
            self._last_result = result
        return result

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_event.clear()

            def _loop() -> None:
                while not self._stop_event.wait(self._interval_seconds):
                    self.run_cycle()

            self._thread = threading.Thread(
                target=_loop, name="jarvis-proactive-omnichannel", daemon=True
            )
            self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        with self._lock:
            thread = self._thread
            self._thread = None
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)

    def close(self) -> None:
        self.stop()

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            last = self._last_result
            running = bool(self._thread is not None and self._thread.is_alive())
            return {
                "running": running,
                "interval_seconds": self._interval_seconds,
                "seen_email_count": len(self._seen_email_ids),
                "last_result": (
                    {
                        "checked_at": last.checked_at,
                        "unread_emails_count": last.unread_emails_count,
                        "urgent_emails_count": last.urgent_emails_count,
                        "urgent_subjects": list(last.urgent_subjects),
                        "drive_chunks_synced": last.drive_chunks_synced,
                        "owner_notified": last.owner_notified,
                        "alert_text": last.alert_text,
                        "errors": list(last.errors),
                    }
                    if last is not None
                    else None
                ),
            }
