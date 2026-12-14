"""
Monitor Proactivo Omnicanal (ProactiveOmnichannelMonitor).
Supervisa periódicamente correos no leídos urgentes en Gmail, sincroniza documentos
de Google Drive hacia MemoryEngine (FTS5/Vector) y envía alertas proactivas al
propietario vía WhatsApp.
"""

from collections import OrderedDict
from dataclasses import dataclass
import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional, Tuple

from jarvis.agents.contracts import AgentTaskRequest, ExecutionContext
import logging

_logger = logging.getLogger(__name__)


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
