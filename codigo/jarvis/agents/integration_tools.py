"""
Registro unificado de herramientas de integración para HubAgentService (Fase 4).

Expone WhatsApp, Gmail, Google Drive, Obsidian y Recordatorios bajo el contrato
`DesktopToolSpec` / `DesktopToolInvocationResult` / `RiskLevel`.
"""

from datetime import datetime
import os
import time
from typing import Any, Dict, List, Mapping, Optional
import uuid

import httpx

from jarvis.agents.contracts import AgentTaskRequest, ExecutionContext
from jarvis.agents.desktop_tools.contracts import (
    DesktopToolInvocationResult,
    DesktopToolSpec,
    RiskLevel,
)


def _normalize_phone(phone: str) -> str:
    return "".join(ch for ch in str(phone or "") if ch.isdigit())


def _parse_due_timestamp(raw_due: Any) -> float:
    if isinstance(raw_due, (int, float)):
        val = float(raw_due)
        return val if val > 1_000_000_000 else time.time() + max(0.0, val * 60.0)
    text = str(raw_due or "").strip()
    if not text:
        return time.time() + 3600.0
    if text.replace(".", "", 1).isdigit():
        val = float(text)
        return val if val > 1_000_000_000 else time.time() + max(0.0, val * 60.0)
    lower = text.lower()
    if lower.endswith("m") and lower[:-1].strip().isdigit():
        return time.time() + float(lower[:-1].strip()) * 60.0
    if lower.endswith("h") and lower[:-1].strip().isdigit():
        return time.time() + float(lower[:-1].strip()) * 3600.0
    try:
        dt = datetime.fromisoformat(text)
        return dt.timestamp()
    except ValueError as exc:
        raise ValueError(
            f"Formato de fecha/tiempo inválido para recordatorio: '{text}'. Usa ISO (YYYY-MM-DDTHH:MM:SS) o minutos."
        ) from exc


class IntegrationToolRegistry:
    """Puente unificado de herramientas omnicanal y recordatorios para el bucle de HubAgentService."""

    def __init__(
        self,
        *,
        whatsapp_capability: Optional[Any] = None,
        whatsapp_adapter: Optional[Any] = None,
        gmail_capability: Optional[Any] = None,
        gdrive_capability: Optional[Any] = None,
        obsidian_capability: Optional[Any] = None,
        notification_store: Optional[Any] = None,
        owner_phone: Optional[str] = None,
        bridge_url: Optional[str] = None,
    ) -> None:
        self._whatsapp_cap = whatsapp_capability
        self._whatsapp_adapter = whatsapp_adapter
        self._gmail_cap = gmail_capability
        self._gdrive_cap = gdrive_capability
        self._obsidian_cap = obsidian_capability
        self._notification_store = notification_store
        self._owner_phone = _normalize_phone(
            owner_phone if owner_phone is not None else os.environ.get("JARVIS_WA_OWNER_PHONE", "")
        )
        self._bridge_url = (
            bridge_url or os.environ.get("JARVIS_WA_BRIDGE_URL", "http://127.0.0.1:8095")
        ).rstrip("/")
        self._specs: Dict[str, DesktopToolSpec] = {spec.name: spec for spec in self._build_specs()}

    def _build_specs(self) -> List[DesktopToolSpec]:
        return [
            # WhatsApp
            DesktopToolSpec(
                name="whatsapp_status",
                description="Consulta el estado de conexión de WhatsApp, número propietario y pendientes.",
                parameters_schema={"type": "object", "properties": {}},
                risk_level=RiskLevel.SAFE,
                summary_template="Consultar estado de WhatsApp",
            ),
            DesktopToolSpec(
                name="whatsapp_recent_messages",
                description="Lista los mensajes recientes o borradores pendientes de WhatsApp.",
                parameters_schema={
                    "type": "object",
                    "properties": {"limit": {"type": "integer", "default": 10}},
                },
                risk_level=RiskLevel.SAFE,
                summary_template="Leer mensajes recientes de WhatsApp",
            ),
            DesktopToolSpec(
                name="whatsapp_send_message",
                description="Envía un mensaje de WhatsApp. Automático hacia tu propio número; pide confirmación para terceros.",
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "to": {"type": "string", "description": "Número destino con código de país."},
                        "message": {"type": "string", "description": "Texto del mensaje."},
                    },
                    "required": ["to", "message"],
                },
                risk_level=RiskLevel.CONFIRM,
                summary_template="Enviar WhatsApp a {to}",
            ),
            # Gmail
            DesktopToolSpec(
                name="gmail_search",
                description="Busca correos en Gmail (ej. 'is:unread', 'from:...', 'factura').",
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "default": "is:unread"},
                        "max_results": {"type": "integer", "default": 10},
                    },
                },
                risk_level=RiskLevel.SAFE,
                summary_template="Buscar en Gmail: {query}",
            ),
            DesktopToolSpec(
                name="gmail_read",
                description="Lee el contenido completo de un correo de Gmail por su message_id.",
                parameters_schema={
                    "type": "object",
                    "properties": {"message_id": {"type": "string"}},
                    "required": ["message_id"],
                },
                risk_level=RiskLevel.SAFE,
                summary_template="Leer correo {message_id}",
            ),
            DesktopToolSpec(
                name="gmail_send",
                description="Envía un correo electrónico vía Gmail (siempre requiere confirmación humana).",
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "to": {"type": "string"},
                        "subject": {"type": "string"},
                        "body": {"type": "string"},
                    },
                    "required": ["to", "subject", "body"],
                },
                risk_level=RiskLevel.CONFIRM,
                summary_template="Enviar correo a {to}: {subject}",
            ),
            # Google Drive
            DesktopToolSpec(
                name="gdrive_search",
                description="Busca archivos en Google Drive por nombre.",
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "query": {"type": "string"},
                        "max_results": {"type": "integer", "default": 15},
                    },
                    "required": ["query"],
                },
                risk_level=RiskLevel.SAFE,
                summary_template="Buscar '{query}' en Google Drive",
            ),
            DesktopToolSpec(
                name="gdrive_list",
                description="Lista archivos recientes en Google Drive o dentro de una carpeta específica.",
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "folder_id": {"type": "string", "default": ""},
                        "max_results": {"type": "integer", "default": 15},
                    },
                },
                risk_level=RiskLevel.SAFE,
                summary_template="Listar archivos en Google Drive",
            ),
            DesktopToolSpec(
                name="gdrive_create_folder",
                description="Crea una carpeta nueva en Google Drive.",
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "folder_id": {"type": "string", "default": ""},
                    },
                    "required": ["name"],
                },
                risk_level=RiskLevel.SAFE,
                summary_template="Crear carpeta '{name}' en Drive",
            ),
            DesktopToolSpec(
                name="gdrive_upload",
                description="Sube un archivo de texto a Google Drive.",
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "content": {"type": "string"},
                        "folder_id": {"type": "string", "default": ""},
                    },
                    "required": ["name", "content"],
                },
                risk_level=RiskLevel.SAFE,
                summary_template="Subir '{name}' a Google Drive",
            ),
            DesktopToolSpec(
                name="gdrive_move_or_delete",
                description="Mueve un archivo a otra carpeta o lo envía a la papelera de Google Drive (requiere confirmación).",
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["move_file", "delete_file"]},
                        "file_id": {"type": "string"},
                        "target_folder_id": {"type": "string", "default": ""},
                    },
                    "required": ["action", "file_id"],
                },
                risk_level=RiskLevel.CONFIRM,
                summary_template="Modificar archivo {file_id} en Google Drive ({action})",
            ),
            # Obsidian
            DesktopToolSpec(
                name="obsidian_list_notes",
                description="Lista notas Markdown (.md) en tu bóveda local de Obsidian.",
                parameters_schema={
                    "type": "object",
                    "properties": {"folder": {"type": "string", "default": ""}},
                },
                risk_level=RiskLevel.SAFE,
                summary_template="Listar notas en Obsidian",
            ),
            DesktopToolSpec(
                name="obsidian_search_notes",
                description="Busca texto o títulos en las notas de tu bóveda de Obsidian.",
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "query": {"type": "string"},
                        "max_results": {"type": "integer", "default": 20},
                    },
                    "required": ["query"],
                },
                risk_level=RiskLevel.SAFE,
                summary_template="Buscar '{query}' en Obsidian",
            ),
            DesktopToolSpec(
                name="obsidian_read_note",
                description="Lee el contenido completo de una nota de Obsidian.",
                parameters_schema={
                    "type": "object",
                    "properties": {"relative_path": {"type": "string"}},
                    "required": ["relative_path"],
                },
                risk_level=RiskLevel.SAFE,
                summary_template="Leer nota {relative_path}",
            ),
            DesktopToolSpec(
                name="obsidian_write_note",
                description="Crea o añade texto a una nota de Obsidian (automático); sobreescribir una nota existente requiere confirmación.",
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "relative_path": {"type": "string"},
                        "content": {"type": "string"},
                        "mode": {"type": "string", "enum": ["create_or_append", "append", "create", "overwrite"], "default": "create_or_append"},
                    },
                    "required": ["relative_path", "content"],
                },
                risk_level=RiskLevel.SAFE,
                summary_template="Escribir nota Obsidian {relative_path}",
            ),
            # Recordatorios
            DesktopToolSpec(
                name="reminders_create",
                description="Crea un recordatorio programado que lanzará una notificación en vivo en JARVIS.",
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "title": {"type": "string", "description": "Texto del recordatorio."},
                        "due_at_iso_or_minutes": {"description": "Fecha ISO (YYYY-MM-DDTHH:MM:SS) o número de minutos desde ahora."},
                    },
                    "required": ["title", "due_at_iso_or_minutes"],
                },
                risk_level=RiskLevel.SAFE,
                summary_template="Crear recordatorio: {title}",
            ),
            DesktopToolSpec(
                name="reminders_list",
                description="Lista los recordatorios pendientes o disparados.",
                parameters_schema={
                    "type": "object",
                    "properties": {"status": {"type": "string", "default": "PENDING"}},
                },
                risk_level=RiskLevel.SAFE,
                summary_template="Listar recordatorios",
            ),
        ]

    def list_specs(self) -> List[DesktopToolSpec]:
        return list(self._specs.values())

    def get_spec(self, name: str) -> Optional[DesktopToolSpec]:
        return self._specs.get(name)

    def _effective_owner_phone(self, workspace_id: str = "default_workspace") -> str:
        if self._owner_phone:
            return self._owner_phone
        if self._whatsapp_adapter is not None:
            try:
                pol = self._whatsapp_adapter.get_policy_state(workspace_id=workspace_id)
                return _normalize_phone(getattr(pol, "owner_phone", ""))
            except Exception:  # noqa: BLE001
                pass
        return _normalize_phone(os.environ.get("JARVIS_WA_OWNER_PHONE", ""))

    def evaluate_risk(
        self,
        name: str,
        arguments: Optional[Mapping[str, Any]] = None,
        workspace_id: str = "default_workspace",
    ) -> RiskLevel:
        args = dict(arguments or {})
        spec = self._specs.get(name)
        if spec is None:
            return RiskLevel.BLOCKED

        if name == "whatsapp_send_message":
            to_phone = _normalize_phone(str(args.get("to") or args.get("recipient") or ""))
            owner = self._effective_owner_phone(workspace_id)
            if owner and to_phone and to_phone == owner:
                return RiskLevel.SAFE
            return RiskLevel.CONFIRM

        if name == "obsidian_write_note":
            mode = str(args.get("mode") or "create_or_append").strip().lower()
            rel = str(args.get("relative_path") or args.get("target") or "").strip()
            if mode == "overwrite" and self._obsidian_cap is not None and rel:
                if self._obsidian_cap.note_exists(rel, workspace_id=workspace_id):
                    return RiskLevel.CONFIRM
            return RiskLevel.SAFE

        return spec.risk_level

    @staticmethod
    def _build_cap_request(
        agent_type: str,
        params: Dict[str, Any],
        workspace_id: str,
        user_id: str,
        *,
        confirmed: bool = False,
    ) -> AgentTaskRequest:
        sec_policies = {"user_confirmed": True, "confirmed_by": user_id} if confirmed else {}
        return AgentTaskRequest(
            task_id=f"hub_int_{uuid.uuid4().hex[:10]}",
            mission_id=f"hub_int_m_{uuid.uuid4().hex[:8]}",
            agent_type=agent_type,
            objective=f"Hub integration {agent_type}",
            execution_context=ExecutionContext(
                workspace_id=workspace_id,
                user_id=user_id,
                security_policies=sec_policies,
            ),
            parameters=params,
        )

    def execute(
        self,
        name: str,
        arguments: Optional[Mapping[str, Any]] = None,
        *,
        workspace_id: str = "default_workspace",
        user_id: Optional[str] = None,
        confirmed: bool = True,
    ) -> DesktopToolInvocationResult:
        args = dict(arguments or {})
        resolved_user_id = (
            (user_id or "").strip()
            or os.environ.get("JARVIS_DEFAULT_USER", "").strip()
            or "default_user"
        )
        try:
            # --- WhatsApp ---
            if name == "whatsapp_status":
                bridge_info: Dict[str, Any] = {"connected": False, "status": "offline"}
                secret = os.environ.get("JARVIS_WA_BRIDGE_SECRET", "").strip()
                headers = {"X-Jarvis-Bridge-Token": secret} if secret else {}
                try:
                    resp = httpx.get(f"{self._bridge_url}/status", headers=headers, timeout=1.5)
                    if resp.status_code == 200 and isinstance(resp.json(), dict):
                        bridge_info = resp.json()
                except Exception as exc:  # noqa: BLE001
                    bridge_info["error"] = str(exc)
                pending_count = 0
                if self._whatsapp_adapter is not None:
                    pending_count = len(self._whatsapp_adapter.list_pending(workspace_id=workspace_id))
                return DesktopToolInvocationResult(
                    ok=True,
                    output_text=(
                        f"WhatsApp puente ({self._bridge_url}): conectado={bool(bridge_info.get('connected'))}, "
                        f"pendientes={pending_count}."
                    ),
                    data={"bridge": bridge_info, "pending_count": pending_count, "owner_phone": self._effective_owner_phone(workspace_id)},
                )

            if name == "whatsapp_recent_messages":
                if self._whatsapp_adapter is None:
                    return DesktopToolInvocationResult(ok=False, output_text="", error="WHATSAPP_NOT_CONFIGURED")
                msgs = self._whatsapp_adapter.list_recent_messages(
                    workspace_id=workspace_id,
                    limit=int(args.get("limit") or 10),
                )
                lines = [f"- [{m['status']}] {m['sender_or_recipient']}: {m['original_text'] or m['proposed_reply']}" for m in msgs]
                return DesktopToolInvocationResult(
                    ok=True,
                    output_text="Mensajes recientes de WhatsApp:\n" + ("\n".join(lines) if lines else "(ninguno)"),
                    data={"messages": msgs, "count": len(msgs)},
                )

            if name == "whatsapp_send_message":
                if self._whatsapp_cap is None:
                    return DesktopToolInvocationResult(ok=False, output_text="", error="WHATSAPP_NOT_CONFIGURED")
                req = self._build_cap_request(
                    "WHATSAPP_CAPABILITY",
                    {"action": "send_message", "to": str(args.get("to") or ""), "message": str(args.get("message") or "")},
                    workspace_id,
                    resolved_user_id,
                    confirmed=True,
                )
                res = self._whatsapp_cap.execute(req)
                return DesktopToolInvocationResult(
                    ok=bool(res.success),
                    output_text=res.output_text,
                    data=dict(res.data or {}),
                    error=res.error_message,
                )

            # --- Gmail ---
            if name in ("gmail_search", "gmail_read", "gmail_send"):
                if self._gmail_cap is None:
                    return DesktopToolInvocationResult(ok=False, output_text="", error="GMAIL_NOT_CONFIGURED")
                if name == "gmail_search":
                    params = {"action": "list_messages", "query": str(args.get("query") or "is:unread"), "max_results": int(args.get("max_results") or 10)}
                elif name == "gmail_read":
                    params = {"action": "read_message", "message_id": str(args.get("message_id") or "")}
                else:
                    params = {"action": "send_email", "to": str(args.get("to") or ""), "subject": str(args.get("subject") or ""), "body": str(args.get("body") or "")}
                req = self._build_cap_request(
                    "GMAIL_CAPABILITY",
                    params,
                    workspace_id,
                    resolved_user_id,
                    confirmed=(name == "gmail_send"),
                )
                res = self._gmail_cap.execute(req)
                return DesktopToolInvocationResult(
                    ok=bool(res.success),
                    output_text=res.output_text,
                    data=dict(res.data or {}),
                    error=res.error_message,
                )

            # --- Google Drive ---
            if name in ("gdrive_search", "gdrive_list", "gdrive_create_folder", "gdrive_upload", "gdrive_move_or_delete"):
                if self._gdrive_cap is None:
                    return DesktopToolInvocationResult(ok=False, output_text="", error="GDRIVE_NOT_CONFIGURED")
                if name == "gdrive_search":
                    params = {"action": "search_files", "query": str(args.get("query") or ""), "max_results": int(args.get("max_results") or 15)}
                elif name == "gdrive_list":
                    params = {"action": "list_files", "folder_id": str(args.get("folder_id") or ""), "max_results": int(args.get("max_results") or 15)}
                elif name == "gdrive_create_folder":
                    params = {"action": "create_folder", "name": str(args.get("name") or ""), "folder_id": str(args.get("folder_id") or "")}
                elif name == "gdrive_upload":
                    params = {"action": "upload_file", "name": str(args.get("name") or ""), "content": str(args.get("content") or ""), "folder_id": str(args.get("folder_id") or "")}
                else:
                    params = {
                        "action": str(args.get("action") or "delete_file"),
                        "file_id": str(args.get("file_id") or ""),
                        "target_folder_id": str(args.get("target_folder_id") or ""),
                    }
                req = self._build_cap_request(
                    "GDRIVE_CAPABILITY",
                    params,
                    workspace_id,
                    resolved_user_id,
                    confirmed=(name == "gdrive_move_or_delete"),
                )
                res = self._gdrive_cap.execute(req)
                return DesktopToolInvocationResult(
                    ok=bool(res.success),
                    output_text=res.output_text,
                    data=dict(res.data or {}),
                    error=res.error_message,
                )

            # --- Obsidian ---
            if name in ("obsidian_list_notes", "obsidian_search_notes", "obsidian_read_note", "obsidian_write_note"):
                if self._obsidian_cap is None:
                    return DesktopToolInvocationResult(ok=False, output_text="", error="OBSIDIAN_NOT_CONFIGURED")
                if name == "obsidian_list_notes":
                    params = {"action": "list", "target": str(args.get("folder") or "")}
                elif name == "obsidian_search_notes":
                    params = {"action": "search", "query": str(args.get("query") or "")}
                elif name == "obsidian_read_note":
                    params = {"action": "read", "target": str(args.get("relative_path") or "")}
                else:
                    params = {
                        "action": "write",
                        "target": str(args.get("relative_path") or ""),
                        "content": str(args.get("content") or ""),
                        "mode": str(args.get("mode") or "create_or_append"),
                    }
                req = self._build_cap_request(
                    "OBSIDIAN_CAPABILITY",
                    params,
                    workspace_id,
                    resolved_user_id,
                    confirmed=True,
                )
                res = self._obsidian_cap.execute(req)
                return DesktopToolInvocationResult(
                    ok=bool(res.success),
                    output_text=res.output_text,
                    data=dict(res.data or {}),
                    error=res.error_message,
                )

            # --- Recordatorios ---
            if name == "reminders_create":
                if self._notification_store is None:
                    return DesktopToolInvocationResult(ok=False, output_text="", error="NOTIFICATION_STORE_UNAVAILABLE")
                due_ts = _parse_due_timestamp(args.get("due_at_iso_or_minutes"))
                rec = self._notification_store.create_reminder(
                    workspace_id=workspace_id,
                    title=str(args.get("title") or ""),
                    due_at=due_ts,
                )
                due_str = datetime.fromtimestamp(rec.due_at).strftime("%Y-%m-%d %H:%M:%S")
                return DesktopToolInvocationResult(
                    ok=True,
                    output_text=f"Recordatorio creado: '{rec.title}' para {due_str} (id: {rec.id}).",
                    data={"id": rec.id, "title": rec.title, "due_at": rec.due_at, "status": rec.status},
                )

            if name == "reminders_list":
                if self._notification_store is None:
                    return DesktopToolInvocationResult(ok=False, output_text="", error="NOTIFICATION_STORE_UNAVAILABLE")
                status_f = str(args.get("status") or "").strip() or None
                rems = self._notification_store.list_reminders(workspace_id=workspace_id, status=status_f)
                lines = [
                    f"- [{r.status}] {r.title} ({datetime.fromtimestamp(r.due_at).strftime('%Y-%m-%d %H:%M')})"
                    for r in rems
                ]
                return DesktopToolInvocationResult(
                    ok=True,
                    output_text="Recordatorios:\n" + ("\n".join(lines) if lines else "(ninguno)"),
                    data={
                        "reminders": [
                            {"id": r.id, "title": r.title, "due_at": r.due_at, "status": r.status}
                            for r in rems
                        ],
                        "count": len(rems),
                    },
                )

            return DesktopToolInvocationResult(ok=False, output_text="", error=f"Herramienta de integración desconocida: {name}")
        except Exception as exc:  # noqa: BLE001
            return DesktopToolInvocationResult(ok=False, output_text="", error=f"Error en {name}: {exc}")
