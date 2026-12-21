"""
Adaptador de Canal WhatsApp (WhatsAppChannelAdapter) y Política Copiloto.
Soporta conexión vía puente QR local (Baileys) o Meta Cloud API webhook,
clasificando cada remitente en tres niveles de autonomía:
  - OWNER: Propietario verificado; ejecuta comandos y aprueba/rechaza tickets ("SI" / "NO").
  - WHITELIST: Contactos autorizados; respuestas automáticas seguras con memoria de workspace.
  - COPILOT: Remitentes desconocidos o acciones sensibles; genera borrador y pide aprobación al OWNER.
"""

from collections import OrderedDict
from dataclasses import dataclass, field
import json
import os
import re
import sqlite3
import threading
import time
import uuid
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from jarvis.adapters.contracts import LLMRequest
from jarvis.agents.contracts import AgentTaskRequest, ExecutionContext
from .adapter import BaseChannelAdapter
from .contracts import (
    GatewayErrorDetails,
    GatewayResponse,
    GatewayStatus,
    InboundChannelRequest,
)
import logging

_logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class WhatsAppInboundMessageRequest:
    """Mensaje entrante normalizado desde WhatsApp (Puente Baileys QR o Meta Cloud API)."""

    sender_phone: str
    text: str
    workspace_id: str = "default_workspace"
    sender_name: str = ""
    message_id: str = ""
    channel_metadata: Dict[str, Any] = field(default_factory=dict)
    timestamp: float = 0.0


@dataclass(frozen=True)
class WhatsAppPolicyState:
    """Snapshot inmutable de la configuración de política y listas de WhatsApp."""

    owner_phone: str = ""
    whitelist_phones: Tuple[str, ...] = ()
    copilot_default: bool = True
    knowledge_workspace_id: str = "default_workspace"


@dataclass(frozen=True)
class WhatsAppPendingItemState:
    """Ticket pendiente de confirmación por el propietario (misión Core o borrador Copiloto)."""

    item_id: str
    kind: str  # "copilot_draft" | "core_confirmation"
    recipient_phone: str
    proposed_reply: str
    reason: str
    workspace_id: str
    user_id: str
    mission_id: str = ""
    original_message: str = ""
    sender_name: str = ""
    authorization: Dict[str, Any] = field(default_factory=dict)
    created_at: float = 0.0
    status: str = "PENDING"


@dataclass(frozen=True)
class WhatsAppRoutingResult:
    """Resultado completo del procesamiento omnicanal de un mensaje de WhatsApp."""

    tier: str  # "OWNER" | "WHITELIST" | "COPILOT"
    sender_phone: str
    handled_action: str
    reply_to_sender: Optional[str] = None
    owner_notification: Optional[str] = None
    pending_item_id: Optional[str] = None
    gateway_response: Optional[GatewayResponse] = None
    sent_via_bridge: bool = False
    knowledge_hits: Tuple[str, ...] = ()
    details: Dict[str, Any] = field(default_factory=dict)


class WhatsAppChannelAdapter(BaseChannelAdapter):
    """Adaptador oficial de WhatsApp sobre BaseChannelAdapter (ADR-006 / ADR-002)."""

    _APPROVE_RE = re.compile(
        r"^(?:si|sí|aprobar|autorizar|confirmar|ok|yes)(?:\s+([A-Za-z0-9_-]+))?$",
        re.IGNORECASE,
    )
    _REJECT_RE = re.compile(
        r"^(?:no|rechazar|cancelar|denegar|reject)(?:\s+([A-Za-z0-9_-]+))?$",
        re.IGNORECASE,
    )
    _SENSITIVE_EXTERNAL_KEYWORDS = (
        "delete",
        "remove",
        "destroy",
        "format",
        "eliminar",
        "borrar",
        "enviar correo",
        "send email",
        "subir archivo",
        "upload file",
        "transferir",
        "pago",
        "descuento especial",
        "contrato",
        "password",
        "contraseña",
    )

    DEFAULT_WORKSPACE_ID = "default_workspace"
    MAX_PENDING_ITEMS_IN_MEMORY = 2000

    def __init__(
        self,
        gateway_engine: Optional[Any] = None,
        core_engine: Optional[Any] = None,
        whatsapp_capability: Optional[Any] = None,
        memory_engine: Optional[Any] = None,
        llm_adapter: Optional[Any] = None,
        owner_phone: Optional[str] = None,
        whitelist_phones: Optional[Iterable[str]] = None,
        copilot_default: bool = True,
        knowledge_workspace_id: str = "default_workspace",
        hud_notifier: Optional[Callable[..., Any]] = None,
        db_path: Optional[str] = None,
        default_workspace_id: Optional[str] = None,
        max_pending_items: int = 2000,
    ):
        super().__init__(channel_id="whatsapp")
        self._gateway_engine = gateway_engine
        self._core_engine = core_engine
        self._whatsapp_capability = whatsapp_capability
        self._memory_engine = memory_engine
        self._llm_adapter = llm_adapter
        self._hud_notifier = hud_notifier
        self._db_path = db_path
        resolved_default_ws = default_workspace_id or knowledge_workspace_id or self.DEFAULT_WORKSPACE_ID
        self._default_workspace_id = str(resolved_default_ws).strip() or self.DEFAULT_WORKSPACE_ID
        self._max_pending_items = max(10, int(max_pending_items))
        self._conn: Optional[sqlite3.Connection] = None
        self._lock = threading.RLock()
        self._policies: Dict[str, WhatsAppPolicyState] = {}
        self._pending_items: "OrderedDict[str, WhatsAppPendingItemState]" = OrderedDict()

        if self._db_path:
            self._init_db()
            self._load_all_policies()

        persisted_default = self._policies.get(self._default_workspace_id)
        if persisted_default is not None and owner_phone is None and whitelist_phones is None:
            default_policy = persisted_default
        else:
            if owner_phone is not None:
                resolved_owner = owner_phone
            elif persisted_default is not None and not os.environ.get("JARVIS_WA_OWNER_PHONE", "").strip():
                resolved_owner = persisted_default.owner_phone
            else:
                resolved_owner = os.environ.get("JARVIS_WA_OWNER_PHONE", "")

            if whitelist_phones is not None:
                whitelist_iter = list(whitelist_phones)
            elif persisted_default is not None and not os.environ.get("JARVIS_WA_WHITELIST", "").strip():
                whitelist_iter = list(persisted_default.whitelist_phones)
            else:
                raw_wl = os.environ.get("JARVIS_WA_WHITELIST", "")
                whitelist_iter = [p.strip() for p in raw_wl.split(",") if p.strip()]

            norm_owner = self.normalize_phone(resolved_owner)
            norm_wl = tuple(
                dict.fromkeys(
                    p for p in (self.normalize_phone(item) for item in whitelist_iter) if p
                )
            )
            kb_ws = (knowledge_workspace_id or self._default_workspace_id).strip() or self._default_workspace_id
            default_policy = WhatsAppPolicyState(
                owner_phone=norm_owner,
                whitelist_phones=norm_wl,
                copilot_default=bool(copilot_default),
                knowledge_workspace_id=kb_ws,
            )
            self._policies[self._default_workspace_id] = default_policy
            if self._conn is not None and (persisted_default is None or owner_phone is not None or whitelist_phones is not None):
                with self._lock:
                    self._persist_policy_locked(self._default_workspace_id, default_policy)

        # Compatibilidad de atributos directos sobre el workspace por defecto
        self._sync_default_policy_attrs(default_policy)

        if self._conn is not None:
            self._load_pending_items()

    def _sync_default_policy_attrs(self, policy: WhatsAppPolicyState) -> None:
        self._owner_phone = policy.owner_phone
        self._whitelist_phones = policy.whitelist_phones
        self._copilot_default = policy.copilot_default
        self._knowledge_workspace_id = policy.knowledge_workspace_id

    def _normalize_workspace(self, workspace_id: Optional[str]) -> str:
        ws = (workspace_id or self._default_workspace_id).strip()
        return ws or self._default_workspace_id

    def _init_db(self) -> None:
        if not self._db_path:
            return
        if self._db_path != ":memory:" and not str(self._db_path).startswith("file:"):
            parent = os.path.dirname(os.path.abspath(self._db_path))
            if parent:
                os.makedirs(parent, exist_ok=True)
        with self._lock:
            self._conn = sqlite3.connect(self._db_path, timeout=10.0, check_same_thread=False)
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA busy_timeout=5000")
            # Tabla multi-tenant particionada por workspace_id (Fase 2 P0)
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS whatsapp_policies (
                    workspace_id TEXT PRIMARY KEY,
                    owner_phone TEXT NOT NULL,
                    whitelist_json TEXT NOT NULL,
                    copilot_default INTEGER NOT NULL,
                    knowledge_workspace_id TEXT NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS whatsapp_pending_items (
                    item_id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    recipient_phone TEXT NOT NULL,
                    proposed_reply TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    workspace_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    mission_id TEXT NOT NULL,
                    original_message TEXT NOT NULL,
                    sender_name TEXT NOT NULL,
                    authorization_json TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    status TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_wa_pending_ws_status
                ON whatsapp_pending_items(workspace_id, status, created_at)
                """
            )
            # Migración transparente desde tabla legacy global whatsapp_policy (id = 1)
            legacy_exists = self._conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='whatsapp_policy'"
            ).fetchone()
            if legacy_exists is not None:
                has_new = self._conn.execute("SELECT 1 FROM whatsapp_policies LIMIT 1").fetchone()
                if has_new is None:
                    legacy_row = self._conn.execute(
                        "SELECT owner_phone, whitelist_json, copilot_default, knowledge_workspace_id, updated_at "
                        "FROM whatsapp_policy WHERE id = 1"
                    ).fetchone()
                    if legacy_row is not None:
                        self._conn.execute(
                            """
                            INSERT OR IGNORE INTO whatsapp_policies
                            (workspace_id, owner_phone, whitelist_json, copilot_default, knowledge_workspace_id, updated_at)
                            VALUES (?, ?, ?, ?, ?, ?)
                            """,
                            (
                                self._default_workspace_id,
                                str(legacy_row[0] or ""),
                                str(legacy_row[1] or "[]"),
                                int(legacy_row[2]),
                                str(legacy_row[3] or self._default_workspace_id),
                                float(legacy_row[4] or time.time()),
                            ),
                        )
            self._conn.commit()

    def _load_all_policies(self) -> None:
        if self._conn is None:
            return
        with self._lock:
            rows = self._conn.execute(
                "SELECT workspace_id, owner_phone, whitelist_json, copilot_default, knowledge_workspace_id "
                "FROM whatsapp_policies"
            ).fetchall()
            for row in rows:
                ws = str(row[0] or "").strip()
                if not ws:
                    continue
                try:
                    wl_list = json.loads(row[2] or "[]")
                    if not isinstance(wl_list, list):
                        wl_list = []
                except (ValueError, TypeError):
                    wl_list = []
                self._policies[ws] = WhatsAppPolicyState(
                    owner_phone=self.normalize_phone(str(row[1] or "")),
                    whitelist_phones=tuple(
                        dict.fromkeys(
                            p for p in (self.normalize_phone(item) for item in wl_list) if p
                        )
                    ),
                    copilot_default=bool(row[3]),
                    knowledge_workspace_id=str(row[4] or ws).strip() or ws,
                )

    def _persist_policy_locked(self, workspace_id: str, policy: WhatsAppPolicyState) -> None:
        if self._conn is None:
            return
        self._conn.execute(
            """
            INSERT OR REPLACE INTO whatsapp_policies
            (workspace_id, owner_phone, whitelist_json, copilot_default, knowledge_workspace_id, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                workspace_id,
                policy.owner_phone,
                json.dumps(list(policy.whitelist_phones)),
                1 if policy.copilot_default else 0,
                policy.knowledge_workspace_id,
                time.time(),
            ),
        )
        self._conn.commit()

    def _persist_pending_item_locked(self, item: WhatsAppPendingItemState) -> None:
        if self._conn is None:
            return
        self._conn.execute(
            """
            INSERT OR REPLACE INTO whatsapp_pending_items
            (item_id, kind, recipient_phone, proposed_reply, reason, workspace_id, user_id,
             mission_id, original_message, sender_name, authorization_json, created_at, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                item.item_id,
                item.kind,
                item.recipient_phone,
                item.proposed_reply,
                item.reason,
                item.workspace_id,
                item.user_id,
                item.mission_id,
                item.original_message,
                item.sender_name,
                json.dumps(dict(item.authorization or {})),
                float(item.created_at),
                item.status,
            ),
        )
        self._conn.commit()

    def _load_pending_items(self) -> None:
        if self._conn is None:
            return
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT item_id, kind, recipient_phone, proposed_reply, reason, workspace_id, user_id,
                       mission_id, original_message, sender_name, authorization_json, created_at, status
                FROM whatsapp_pending_items
                WHERE status = 'PENDING'
                ORDER BY created_at ASC
                LIMIT ?
                """,
                (self._max_pending_items,),
            ).fetchall()
            for row in rows:
                try:
                    auth = json.loads(row[10] or "{}")
                    if not isinstance(auth, dict):
                        auth = {}
                except (ValueError, TypeError):
                    auth = {}
                item = WhatsAppPendingItemState(
                    item_id=str(row[0]),
                    kind=str(row[1]),
                    recipient_phone=str(row[2]),
                    proposed_reply=str(row[3]),
                    reason=str(row[4]),
                    workspace_id=str(row[5]),
                    user_id=str(row[6]),
                    mission_id=str(row[7]),
                    original_message=str(row[8]),
                    sender_name=str(row[9]),
                    authorization=auth,
                    created_at=float(row[11]),
                    status=str(row[12]),
                )
                self._pending_items[item.item_id] = item
                self._enforce_pending_retention_locked()

    def _enforce_pending_retention_locked(self) -> None:
        """Retención acotada en RAM para evitar fugas de memoria 24/7."""
        while len(self._pending_items) > self._max_pending_items:
            # Priorizar expulsar ítems ya resueltos antes que PENDING
            resolved_key = next(
                (k for k, v in self._pending_items.items() if v.status != "PENDING"),
                None,
            )
            if resolved_key is not None:
                self._pending_items.pop(resolved_key, None)
            else:
                self._pending_items.popitem(last=False)

    def close(self) -> None:
        """Cierra de forma segura la conexión SQLite de persistencia WhatsApp."""
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                except sqlite3.Error:
                    pass
                self._conn = None

    @staticmethod
    def normalize_phone(phone: str) -> str:
        """Normaliza JIDs de WhatsApp (52155...@s.whatsapp.net) o E.164 a dígitos puros."""
        raw = str(phone or "").strip()
        if "@" in raw:
            raw = raw.split("@", 1)[0]
        if ":" in raw:
            raw = raw.split(":", 1)[0]
        return "".join(ch for ch in raw if ch.isdigit())

    def get_policy_state(self, workspace_id: Optional[str] = None) -> WhatsAppPolicyState:
        ws = self._normalize_workspace(workspace_id)
        with self._lock:
            existing = self._policies.get(ws)
            if existing is not None:
                return existing
            # Aislamiento multi-tenant estricto: un workspace sin política propia jamás hereda la de otro tenant
            return WhatsAppPolicyState(
                owner_phone="",
                whitelist_phones=(),
                copilot_default=True,
                knowledge_workspace_id=ws,
            )

    def update_policy(
        self,
        owner_phone: Optional[str] = None,
        whitelist_phones: Optional[Iterable[str]] = None,
        copilot_default: Optional[bool] = None,
        knowledge_workspace_id: Optional[str] = None,
        workspace_id: Optional[str] = None,
    ) -> WhatsAppPolicyState:
        ws = self._normalize_workspace(workspace_id)
        with self._lock:
            current = self.get_policy_state(ws)
            new_owner = self.normalize_phone(owner_phone) if owner_phone is not None else current.owner_phone
            if whitelist_phones is not None:
                new_wl = tuple(
                    dict.fromkeys(
                        p
                        for p in (self.normalize_phone(item) for item in whitelist_phones)
                        if p
                    )
                )
            else:
                new_wl = current.whitelist_phones
            new_copilot = bool(copilot_default) if copilot_default is not None else current.copilot_default
            new_kb_ws = (
                knowledge_workspace_id.strip()
                if (knowledge_workspace_id is not None and knowledge_workspace_id.strip())
                else current.knowledge_workspace_id
            )
            updated = WhatsAppPolicyState(
                owner_phone=new_owner,
                whitelist_phones=new_wl,
                copilot_default=new_copilot,
                knowledge_workspace_id=new_kb_ws,
            )
            self._policies[ws] = updated
            if ws == self._default_workspace_id:
                self._sync_default_policy_attrs(updated)
            self._persist_policy_locked(ws, updated)
            return updated

    def classify_sender(self, sender_phone: str, workspace_id: Optional[str] = None) -> str:
        normalized = self.normalize_phone(sender_phone)
        policy = self.get_policy_state(workspace_id)
        if policy.owner_phone and normalized and normalized == policy.owner_phone:
            return "OWNER"
        if normalized and normalized in policy.whitelist_phones:
            return "WHITELIST"
        return "COPILOT" if policy.copilot_default else "WHITELIST"

    def list_pending(self, workspace_id: Optional[str] = None) -> List[WhatsAppPendingItemState]:
        ws_filter = workspace_id.strip() if isinstance(workspace_id, str) and workspace_id.strip() else None
        with self._lock:
            return [
                item
                for item in self._pending_items.values()
                if item.status == "PENDING" and (ws_filter is None or item.workspace_id == ws_filter)
            ]

    def list_recent_messages(
        self,
        workspace_id: Optional[str] = None,
        limit: int = 10,
    ) -> List[Dict[str, Any]]:
        ws_filter = workspace_id.strip() if isinstance(workspace_id, str) and workspace_id.strip() else None
        safe_limit = max(1, min(int(limit), 50))
        with self._lock:
            items = [
                item
                for item in reversed(list(self._pending_items.values()))
                if ws_filter is None or item.workspace_id == ws_filter
            ][:safe_limit]
        return [
            {
                "item_id": it.item_id,
                "kind": it.kind,
                "sender_or_recipient": it.recipient_phone,
                "sender_name": it.sender_name,
                "original_text": it.original_text,
                "proposed_reply": it.proposed_reply,
                "status": it.status,
                "created_at": it.created_at,
            }
            for it in items
        ]

    def get_pending(self, item_id: str, workspace_id: Optional[str] = None) -> Optional[WhatsAppPendingItemState]:
        ws_filter = workspace_id.strip() if isinstance(workspace_id, str) and workspace_id.strip() else None
        with self._lock:
            item = self._pending_items.get(item_id)
            if item is None:
                return None
            if ws_filter is not None and item.workspace_id != ws_filter:
                return None
            return item

    def _enqueue_pending(self, item: WhatsAppPendingItemState) -> None:
        with self._lock:
            self._pending_items[item.item_id] = item
            self._pending_items.move_to_end(item.item_id)
            self._enforce_pending_retention_locked()
            self._persist_pending_item_locked(item)

    def _pop_pending(
        self,
        target_id: Optional[str],
        workspace_id: Optional[str] = None,
    ) -> Optional[WhatsAppPendingItemState]:
        ws_filter = workspace_id.strip() if isinstance(workspace_id, str) and workspace_id.strip() else None
        with self._lock:
            if target_id:
                item = self._pending_items.get(target_id)
                if item is not None and item.status == "PENDING":
                    if ws_filter is not None and item.workspace_id != ws_filter:
                        return None
                    return item
                return None
            for item in reversed(list(self._pending_items.values())):
                if item.status == "PENDING" and (ws_filter is None or item.workspace_id == ws_filter):
                    return item
            return None

    def _mark_pending_status(self, item_id: str, new_status: str) -> None:
        with self._lock:
            item = self._pending_items.get(item_id)
            if item is None:
                return
            updated = WhatsAppPendingItemState(
                item_id=item.item_id,
                kind=item.kind,
                recipient_phone=item.recipient_phone,
                proposed_reply=item.proposed_reply,
                reason=item.reason,
                workspace_id=item.workspace_id,
                user_id=item.user_id,
                mission_id=item.mission_id,
                original_message=item.original_message,
                sender_name=item.sender_name,
                authorization=item.authorization,
                created_at=item.created_at,
                status=new_status,
            )
            self._persist_pending_item_locked(updated)
            if new_status != "PENDING":
                # Liberar inmediatamente de RAM los ítems ya decididos (persistidos en SQLite)
                self._pending_items.pop(item_id, None)
            else:
                self._pending_items[item_id] = updated
                self._enforce_pending_retention_locked()

    def _notify_hud(
        self,
        *,
        workspace_id: str,
        role: str = "system",
        text: Optional[str] = None,
        event_tag: str = "WHATSAPP",
        event_msg: Optional[str] = None,
        banner: Optional[str] = None,
    ) -> None:
        if self._hud_notifier is None:
            return
        try:
            self._hud_notifier(
                workspace_id=workspace_id,
                role=role,
                text=text,
                event_tag=event_tag,
                event_msg=event_msg,
                banner=banner,
            )
        except Exception as _exc:
            _logger.debug("Suppressed non-fatal exception: %s", _exc)

    def _send_whatsapp(
        self,
        to_phone: str,
        message: str,
        workspace_id: str,
        user_id: str,
        require_approval: bool = False,
    ) -> bool:
        if self._whatsapp_capability is None or not to_phone or not message:
            return False
        policy = self.get_policy_state(workspace_id)
        req = AgentTaskRequest(
            task_id=f"wa_out_{uuid.uuid4().hex[:10]}",
            mission_id=f"wa_out_{uuid.uuid4().hex}",
            agent_type="WHATSAPP_CAPABILITY",
            objective="Enviar respuesta WhatsApp",
            execution_context=ExecutionContext(
                workspace_id=workspace_id,
                user_id=user_id,
            ),
            parameters={
                "action": "send_message",
                "to": to_phone,
                "message": message,
                "require_approval": require_approval,
                "owner_phone": policy.owner_phone,
            },
        )
        res = self._whatsapp_capability.execute(req)
        return bool(res.success)

    def notify_owner(
        self,
        message: str,
        workspace_id: str = "default_workspace",
        auto_send: bool = True,
    ) -> bool:
        """Envía una notificación proactiva al teléfono OWNER del workspace si está configurado."""
        self._notify_hud(
            workspace_id=workspace_id,
            role="jarvis",
            text=message,
            event_tag="OMNICANAL",
            event_msg=message[:160],
        )
        owner = self.get_policy_state(workspace_id).owner_phone
        if not auto_send or not owner:
            return False
        return self._send_whatsapp(
            to_phone=owner,
            message=message,
            workspace_id=workspace_id,
            user_id=f"wa_owner_{owner}",
            require_approval=False,
        )

    def _retrieve_knowledge(self, query_text: str, workspace_id: str, limit: int = 4) -> Tuple[str, ...]:
        if self._memory_engine is None:
            return ()
        ws_clean = self._normalize_workspace(workspace_id)
        # Aislamiento multi-tenant estricto: solo consultar la memoria del workspace autenticado
        workspaces = [ws_clean]
        policy = self.get_policy_state(ws_clean)
        if policy.knowledge_workspace_id and policy.knowledge_workspace_id == ws_clean:
            workspaces = [ws_clean]
        snippets: List[str] = []
        for ws in workspaces:
            try:
                if hasattr(self._memory_engine, "query_context"):
                    from jarvis.memory.contracts import MemoryQuery

                    res = self._memory_engine.query_context(
                        MemoryQuery(query_text=query_text, workspace_id=ws, limit=limit)
                    )
                    hits = getattr(res, "items", ()) or ()
                elif hasattr(self._memory_engine, "retrieve_context"):
                    hits = self._memory_engine.retrieve_context(ws, query_text, limit=limit)
                else:
                    hits = ()
                for mem in hits:
                    content = str(getattr(mem, "content", "") or "").strip()
                    if content and content not in snippets:
                        snippets.append(content)
                if snippets:
                    break
            except Exception:
                continue
        return tuple(snippets)

    def _compose_knowledge_reply(
        self,
        sender_name: str,
        query_text: str,
        snippets: Tuple[str, ...],
        is_draft: bool = False,
    ) -> str:
        context_block = "\n".join(f"- {s}" for s in snippets[:4]) if snippets else ""
        if self._llm_adapter is not None and context_block:
            try:
                prompt = (
                    "Eres el asistente oficial de WhatsApp. Responde de forma breve, cordial y precisa en español "
                    "usando exclusivamente la base de conocimiento proporcionada.\n"
                    f"Remitente: {sender_name or 'Contacto'}\n"
                    f"Consulta: {query_text}\n"
                    f"Base de conocimiento:\n{context_block}\n"
                    "Respuesta:"
                )
                llm_resp = self._llm_adapter.generate(
                    LLMRequest(
                        prompt=prompt,
                        system_instruction="Responde en español, con tono profesional y sin inventar datos.",
                        max_tokens=220,
                    )
                )
                provider = str(getattr(llm_resp, "provider_name", "") or "")
                content = str(getattr(llm_resp, "text_output", "") or "").strip()
                if (
                    getattr(llm_resp, "success", True)
                    and content
                    and provider != "mock_provider"
                    and not content.startswith("[MOCK")
                ):
                    return content
            except Exception as _exc:
                _logger.debug("Suppressed non-fatal exception: %s", _exc)

        if snippets:
            joined = " ".join(snippets[:2])
            greeting = f"Hola {sender_name}, " if sender_name else "Hola, "
            return f"{greeting}según nuestra documentación disponible: {joined}"

        if is_draft:
            greeting = f"Hola {sender_name}, " if sender_name else "Hola, "
            return (
                f"{greeting}recibí tu mensaje sobre '{query_text[:80]}'. "
                "Lo estoy revisando con el propietario y te confirmo en breve."
            )
        return (
            "Recibí tu consulta, pero no encontré ese dato en los documentos sincronizados. "
            "Le notificaré al propietario para que te responda."
        )

    def send_request(
        self,
        raw_input: str,
        user_id: str,
        workspace_id: str,
        metadata: Dict[str, Any] = None,
    ) -> GatewayResponse:
        if self._gateway_engine is None:
            return GatewayResponse(
                request_id="req_no_gateway",
                channel_id=self.channel_id,
                status=GatewayStatus.ERROR,
                text_output="GatewayEngine no configurado en WhatsAppChannelAdapter.",
                error=GatewayErrorDetails(
                    code="GATEWAY_UNAVAILABLE",
                    message="GatewayEngine no está disponible.",
                ),
                timestamp=time.time(),
            )
        inbound = InboundChannelRequest(
            channel_id=self.channel_id,
            channel_user_id=user_id,
            workspace_id=workspace_id,
            raw_message=raw_input,
            channel_metadata=dict(metadata or {}),
            timestamp=time.time(),
        )
        return self._gateway_engine.process_channel_request(inbound)

    def decide_pending(
        self,
        item_id: str,
        approved: bool,
        reason: str = "",
        auto_send: bool = False,
        actor_phone: Optional[str] = None,
        workspace_id: Optional[str] = None,
    ) -> Optional[WhatsAppRoutingResult]:
        """Permite aprobar o rechazar un ticket pendiente acotado a su workspace."""
        ws_filter = workspace_id.strip() if isinstance(workspace_id, str) and workspace_id.strip() else None
        if ws_filter is not None:
            item = self.get_pending(item_id, workspace_id=ws_filter)
            if item is None:
                return None
        policy_owner = self.get_policy_state(ws_filter).owner_phone
        sender = self.normalize_phone(actor_phone or policy_owner or "operator")
        return self._handle_owner_confirmation(
            approved=approved,
            target_id=item_id,
            sender_phone=sender,
            auto_send=auto_send,
            reason=reason,
            workspace_id=ws_filter,
        )

    def _handle_owner_confirmation(
        self,
        approved: bool,
        target_id: Optional[str],
        sender_phone: str,
        auto_send: bool,
        reason: str = "",
        workspace_id: Optional[str] = None,
    ) -> Optional[WhatsAppRoutingResult]:
        item = self._pop_pending(target_id, workspace_id=workspace_id)
        if item is None:
            msg = (
                f"No hay ningún ticket pendiente con ID {target_id}."
                if target_id
                else "No hay solicitudes pendientes por confirmar o rechazar."
            )
            ws_target = self._normalize_workspace(workspace_id)
            sent = (
                self._send_whatsapp(sender_phone, msg, ws_target, f"wa_owner_{sender_phone}")
                if auto_send and sender_phone
                else False
            )
            return WhatsAppRoutingResult(
                tier="OWNER",
                sender_phone=sender_phone,
                handled_action="NO_PENDING_CONFIRMATION",
                reply_to_sender=msg,
                sent_via_bridge=sent,
            )

        if item.kind == "copilot_draft":
            if approved:
                sent_contact = (
                    self._send_whatsapp(
                        item.recipient_phone,
                        item.proposed_reply,
                        item.workspace_id,
                        item.user_id,
                        require_approval=False,
                    )
                    if auto_send
                    else False
                )
                self._mark_pending_status(item.item_id, "APPROVED")
                reply = (
                    f"Borrador {item.item_id} aprobado y enviado a {item.recipient_phone}."
                    if sent_contact
                    else f"Borrador {item.item_id} aprobado para {item.recipient_phone}."
                )
                action = "COPILOT_DRAFT_APPROVED"
            else:
                self._mark_pending_status(item.item_id, "REJECTED")
                sent_contact = False
                reply = f"Borrador {item.item_id} rechazado y descartado."
                action = "COPILOT_DRAFT_REJECTED"

            self._notify_hud(
                workspace_id=item.workspace_id,
                role="jarvis",
                text=reply,
                event_tag="COPILOT",
                event_msg=f"{action} {item.item_id}",
            )
            sent_owner = (
                self._send_whatsapp(sender_phone, reply, item.workspace_id, item.user_id)
                if auto_send and sender_phone and sender_phone != "operator"
                else False
            )
            return WhatsAppRoutingResult(
                tier="OWNER",
                sender_phone=sender_phone,
                handled_action=action,
                reply_to_sender=reply,
                pending_item_id=item.item_id,
                sent_via_bridge=bool(sent_contact or sent_owner),
                details={"sent_to_contact": sent_contact, "recipient_phone": item.recipient_phone},
            )

        if self._core_engine is None:
            reply = f"No se pudo procesar confirmación {item.item_id}: CoreEngine no conectado."
            return WhatsAppRoutingResult(
                tier="OWNER",
                sender_phone=sender_phone,
                handled_action="CORE_CONFIRMATION_UNAVAILABLE",
                reply_to_sender=reply,
                pending_item_id=item.item_id,
            )

        core_resp = self._core_engine.confirm_mission(
            mission_id=item.mission_id,
            workspace_id=item.workspace_id,
            approved=approved,
            reason=reason or ("approved via whatsapp" if approved else "rejected via whatsapp"),
            user_id=item.user_id,
        )
        self._mark_pending_status(item.item_id, "APPROVED" if approved else "REJECTED")
        agent_out = core_resp.data.get("agent_output") if isinstance(core_resp.data, dict) else None
        reply = agent_out or core_resp.text_output
        action = "CORE_CONFIRMATION_APPROVED" if approved else "CORE_CONFIRMATION_REJECTED"

        self._notify_hud(
            workspace_id=item.workspace_id,
            role="jarvis",
            text=reply,
            event_tag="WHATSAPP",
            event_msg=f"{action} {item.mission_id} -> {core_resp.status.name}",
        )
        sent_owner = (
            self._send_whatsapp(sender_phone, reply, item.workspace_id, item.user_id)
            if auto_send and sender_phone and sender_phone != "operator"
            else False
        )
        return WhatsAppRoutingResult(
            tier="OWNER",
            sender_phone=sender_phone,
            handled_action=action,
            reply_to_sender=reply,
            pending_item_id=item.item_id,
            sent_via_bridge=sent_owner,
            details={"mission_id": item.mission_id, "core_status": core_resp.status.name},
        )

    def _handle_copilot_escalation(
        self,
        tier: str,
        sender: str,
        request: WhatsAppInboundMessageRequest,
        snippets: Tuple[str, ...],
        reason: str,
        auto_send: bool,
    ) -> WhatsAppRoutingResult:
        draft_id = f"wa_draft_{uuid.uuid4().hex}"
        proposed_reply = self._compose_knowledge_reply(
            request.sender_name, request.text, snippets, is_draft=True
        )
        ws_owner_phone = self.get_policy_state(request.workspace_id).owner_phone
        owner_id = f"wa_owner_{ws_owner_phone or sender}"
        item = WhatsAppPendingItemState(
            item_id=draft_id,
            kind="copilot_draft",
            recipient_phone=sender or request.sender_phone,
            proposed_reply=proposed_reply,
            reason=reason,
            workspace_id=request.workspace_id,
            user_id=owner_id,
            original_message=request.text,
            sender_name=request.sender_name,
            created_at=time.time(),
            status="PENDING",
        )
        self._enqueue_pending(item)

        sender_label = f"{request.sender_name} ({sender})" if request.sender_name else sender
        owner_notif = (
            f"[COPILOTO WA {draft_id}] Mensaje de {sender_label}:\n"
            f"\"{request.text}\"\n"
            f"Motivo: {reason}\n"
            f"Borrador sugerido:\n\"{proposed_reply}\"\n"
            f"Responde SI {draft_id} para enviarlo o NO {draft_id} para descartar."
        )
        self._notify_hud(
            workspace_id=request.workspace_id,
            role="user",
            text=f"[WA {sender_label}] {request.text}",
            event_tag="COPILOT",
            event_msg=f"Draft {draft_id} pendiente para {sender_label}",
            banner=f"Copiloto WhatsApp: borrador {draft_id} esperando tu aprobación",
        )
        owner_sent = False
        if auto_send and ws_owner_phone:
            owner_sent = self._send_whatsapp(
                to_phone=ws_owner_phone,
                message=owner_notif,
                workspace_id=request.workspace_id,
                user_id=owner_id,
                require_approval=False,
            )
        return WhatsAppRoutingResult(
            tier=tier,
            sender_phone=sender,
            handled_action="COPILOT_DRAFT_CREATED",
            reply_to_sender=None,
            owner_notification=owner_notif,
            pending_item_id=draft_id,
            sent_via_bridge=owner_sent,
            knowledge_hits=snippets,
            details={"proposed_reply": proposed_reply, "sent_to_contact": False},
        )

    def process_inbound(
        self,
        request: WhatsAppInboundMessageRequest,
        auto_send: bool = False,
    ) -> WhatsAppRoutingResult:
        """Enruta un mensaje entrante de WhatsApp según la política OWNER / WHITELIST / COPILOT del workspace."""
        sender = self.normalize_phone(request.sender_phone)
        ws_id = self._normalize_workspace(request.workspace_id)
        text = (request.text or "").strip()
        if not text:
            return WhatsAppRoutingResult(
                tier=self.classify_sender(sender, workspace_id=ws_id),
                sender_phone=sender,
                handled_action="EMPTY_MESSAGE_IGNORED",
            )

        tier = self.classify_sender(sender, workspace_id=ws_id)

        if tier == "OWNER":
            approve_match = self._APPROVE_RE.match(text)
            if approve_match:
                return self._handle_owner_confirmation(
                    approved=True,
                    target_id=approve_match.group(1),
                    sender_phone=sender,
                    auto_send=auto_send,
                    workspace_id=ws_id,
                )
            reject_match = self._REJECT_RE.match(text)
            if reject_match:
                return self._handle_owner_confirmation(
                    approved=False,
                    target_id=reject_match.group(1),
                    sender_phone=sender,
                    auto_send=auto_send,
                    workspace_id=ws_id,
                )

            owner_user_id = f"wa_owner_{sender}" if sender else "wa_owner"
            auth = {
                "user_id": owner_user_id,
                "workspace_id": request.workspace_id,
                "permissions": ["read", "write", "execute"],
            }
            meta = dict(request.channel_metadata or {})
            meta.update(
                {
                    "user_id": owner_user_id,
                    "whatsapp_sender": sender,
                    "whatsapp_tier": "OWNER",
                    "message_id": request.message_id,
                }
            )
            self._notify_hud(
                workspace_id=request.workspace_id,
                role="user",
                text=f"[WhatsApp OWNER] {text}",
                event_tag="WHATSAPP",
                event_msg=f"OWNER {sender}: {text[:120]}",
            )
            gw_resp = self.send_request(
                raw_input=text,
                user_id=owner_user_id,
                workspace_id=request.workspace_id,
                metadata=meta,
            )

            if gw_resp.status == GatewayStatus.REQUIRES_USER_CONFIRMATION:
                ticket_id = gw_resp.request_id
                reason = (
                    gw_resp.confirmation_prompt.reason
                    if gw_resp.confirmation_prompt
                    else gw_resp.text_output
                )
                self._enqueue_pending(
                    WhatsAppPendingItemState(
                        item_id=ticket_id,
                        kind="core_confirmation",
                        recipient_phone=sender,
                        proposed_reply=gw_resp.text_output,
                        reason=reason,
                        workspace_id=request.workspace_id,
                        user_id=owner_user_id,
                        mission_id=gw_resp.request_id,
                        original_message=text,
                        sender_name=request.sender_name,
                        authorization=auth,
                        created_at=time.time(),
                        status="PENDING",
                    )
                )
                reply = (
                    f"Confirmación requerida [{ticket_id}]: {reason}\n"
                    f"Responde SI {ticket_id} (o SI) para aprobar, o NO para cancelar."
                )
                sent = (
                    self._send_whatsapp(sender, reply, request.workspace_id, owner_user_id)
                    if auto_send
                    else False
                )
                self._notify_hud(
                    workspace_id=request.workspace_id,
                    role="jarvis",
                    text=reply,
                    event_tag="WHATSAPP",
                    event_msg=f"Esperando confirmación {ticket_id}",
                )
                return WhatsAppRoutingResult(
                    tier="OWNER",
                    sender_phone=sender,
                    handled_action="OWNER_CONFIRMATION_REQUIRED",
                    reply_to_sender=reply,
                    pending_item_id=ticket_id,
                    gateway_response=gw_resp,
                    sent_via_bridge=sent,
                )

            agent_out = gw_resp.data.get("agent_output") if isinstance(gw_resp.data, dict) else None
            reply = agent_out or gw_resp.text_output
            sent = (
                self._send_whatsapp(sender, reply, request.workspace_id, owner_user_id)
                if auto_send
                else False
            )
            self._notify_hud(
                workspace_id=request.workspace_id,
                role="jarvis",
                text=reply,
                event_tag="WHATSAPP",
                event_msg=f"OWNER {gw_resp.status.name} ({gw_resp.request_id})",
            )
            return WhatsAppRoutingResult(
                tier="OWNER",
                sender_phone=sender,
                handled_action="OWNER_COMMAND_EXECUTED",
                reply_to_sender=reply,
                gateway_response=gw_resp,
                sent_via_bridge=sent,
            )

        snippets = self._retrieve_knowledge(text, request.workspace_id, limit=4)

        if tier == "WHITELIST":
            text_lower = text.lower()
            is_sensitive = any(kw in text_lower for kw in self._SENSITIVE_EXTERNAL_KEYWORDS)
            if is_sensitive:
                return self._handle_copilot_escalation(
                    tier="WHITELIST",
                    sender=sender,
                    request=request,
                    snippets=snippets,
                    reason="Acción sensible solicitada por contacto en whitelist.",
                    auto_send=auto_send,
                )

            reply = self._compose_knowledge_reply(
                request.sender_name, text, snippets, is_draft=False
            )
            sent = (
                self._send_whatsapp(
                    sender,
                    reply,
                    request.workspace_id,
                    f"wa_whitelist_{sender}",
                    require_approval=False,
                )
                if auto_send
                else False
            )
            self._notify_hud(
                workspace_id=request.workspace_id,
                role="jarvis",
                text=f"[WA WHITELIST {sender}] -> {reply}",
                event_tag="WHATSAPP",
                event_msg=f"Auto-respuesta WHITELIST a {sender} ({len(snippets)} hits)",
            )
            return WhatsAppRoutingResult(
                tier="WHITELIST",
                sender_phone=sender,
                handled_action="WHITELIST_AUTO_REPLY",
                reply_to_sender=reply,
                sent_via_bridge=sent,
                knowledge_hits=snippets,
            )

        return self._handle_copilot_escalation(
            tier="COPILOT",
            sender=sender,
            request=request,
            snippets=snippets,
            reason="Remitente fuera de whitelist (modo Copiloto).",
            auto_send=auto_send,
        )

    @staticmethod
    def parse_webhook_payload(
        payload: Dict[str, Any],
        default_workspace_id: str = "default_workspace",
        *,
        trust_payload_workspace: bool = False,
    ) -> List[WhatsAppInboundMessageRequest]:
        """Parsea payloads del puente Baileys QR o Meta Cloud API ignorando workspace_id no firmado del body."""
        if not isinstance(payload, dict):
            return []

        resolved_ws = (
            str(payload.get("workspace_id") or default_workspace_id).strip()
            if trust_payload_workspace
            else str(default_workspace_id).strip()
        ) or "default_workspace"

        entries = payload.get("entry")
        if isinstance(entries, list):
            parsed: List[WhatsAppInboundMessageRequest] = []
            for entry in entries:
                for change in entry.get("changes", []) or []:
                    value = change.get("value", {}) or {}
                    contacts = value.get("contacts", []) or []
                    name_by_wa: Dict[str, str] = {}
                    for c in contacts:
                        wa_id = str(c.get("wa_id", "") or "")
                        prof = c.get("profile", {}) or {}
                        if wa_id and prof.get("name"):
                            name_by_wa[wa_id] = str(prof["name"])
                    for msg in value.get("messages", []) or []:
                        sender = str(msg.get("from", "") or "")
                        text_obj = msg.get("text", {})
                        body = (
                            str(text_obj.get("body", "") or "")
                            if isinstance(text_obj, dict)
                            else str(msg.get("body", "") or "")
                        )
                        if sender and body.strip():
                            parsed.append(
                                WhatsAppInboundMessageRequest(
                                    sender_phone=sender,
                                    text=body,
                                    workspace_id=resolved_ws,
                                    sender_name=name_by_wa.get(sender, ""),
                                    message_id=str(msg.get("id", "") or ""),
                                    channel_metadata={"provider": "meta_cloud_api"},
                                    timestamp=float(msg.get("timestamp") or time.time()),
                                )
                            )
            return parsed

        sender = str(
            payload.get("from")
            or payload.get("sender_phone")
            or payload.get("sender")
            or ""
        ).strip()
        text = str(payload.get("text") or payload.get("message") or payload.get("body") or "").strip()
        if not sender or not text:
            return []
        return [
            WhatsAppInboundMessageRequest(
                sender_phone=sender,
                text=text,
                workspace_id=resolved_ws,
                sender_name=str(payload.get("sender_name") or payload.get("push_name") or ""),
                message_id=str(payload.get("message_id") or ""),
                channel_metadata={"provider": str(payload.get("provider") or "baileys_qr")},
                timestamp=float(payload.get("timestamp") or time.time()),
            )
        ]
