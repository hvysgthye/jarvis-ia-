"""
Capacidad saliente de WhatsApp (WhatsAppSendCapability) sobre httpx.
Envía mensajes o archivos hacia el puente QR local (Baileys) o Meta Cloud API,
exigiendo confirmación previa cuando el destinatario es un tercero bajo política Copiloto.
"""

import os
from typing import Any, Dict, Optional, Tuple

import httpx

from jarvis.agents.contracts import AgentTaskRequest
from .base import BaseCapability
from .contracts import CapabilityResult, CapabilityTrustLevel


class WhatsAppSendCapability(BaseCapability):
    """Capacidad controlada para enviar mensajes y archivos multimedia por WhatsApp."""

    def __init__(
        self,
        bridge_url: Optional[str] = None,
        transport: Optional[Any] = None,
        owner_phone: Optional[str] = None,
        http_transport: Optional[httpx.BaseTransport] = None,
    ):
        self._bridge_url = (bridge_url or os.environ.get("JARVIS_WA_BRIDGE_URL", "http://127.0.0.1:8090")).rstrip("/")
        self._transport = transport
        self._owner_phone = owner_phone or os.environ.get("JARVIS_WA_OWNER_PHONE", "")
        self._http_transport = http_transport

    @property
    def capability_name(self) -> str:
        return "WHATSAPP_CAPABILITY"

    @property
    def trust_level(self) -> CapabilityTrustLevel:
        return CapabilityTrustLevel.EXTERNAL_INTEGRATION

    @property
    def allowed_effects(self) -> Tuple[str, ...]:
        return ("memory", "network", "external_api")

    @staticmethod
    def _normalize_phone(phone: str) -> str:
        return "".join(ch for ch in str(phone or "") if ch.isdigit())

    def required_permissions(self, request: AgentTaskRequest) -> Tuple[str, ...]:
        return ("execute", "write")

    def confirmation_required(self, request: AgentTaskRequest) -> bool:
        params = dict(request.parameters or {})
        to_phone = self._normalize_phone(params.get("to") or params.get("recipient") or "")
        owner = self._normalize_phone(params.get("owner_phone") or self._owner_phone)
        if owner and to_phone and to_phone == owner:
            return False
        return bool(params.get("require_approval", True))

    def execute(self, request: AgentTaskRequest) -> CapabilityResult:
        params = dict(request.parameters or {})
        action = str(params.get("action", "send_message")).strip().lower()
        to_phone = str(params.get("to") or params.get("recipient") or "").strip()
        message = str(params.get("message") or params.get("text") or "").strip()
        media_path = params.get("media_path") or params.get("media_url")

        if not to_phone:
            return CapabilityResult(success=False, output_text="", error_message="Falta el número destino ('to').")
        if action == "send_message" and not message:
            return CapabilityResult(success=False, output_text="", error_message="Falta el texto del mensaje ('message').")
        if action == "send_media" and not media_path:
            return CapabilityResult(success=False, output_text="", error_message="Falta la ruta/URL multimedia ('media_path').")

        payload: Dict[str, Any] = {
            "action": action,
            "to": to_phone,
            "message": message,
        }
        if media_path:
            payload["media_path"] = str(media_path)

        try:
            if self._transport is not None:
                res = self._transport.send(payload)
                return CapabilityResult(
                    success=True,
                    output_text=f"Mensaje WhatsApp enviado a {to_phone}.",
                    data={"action": action, "to": to_phone, "bridge_response": res},
                )

            kwargs: Dict[str, Any] = {"timeout": 15.0}
            if self._http_transport is not None:
                kwargs["transport"] = self._http_transport
            with httpx.Client(**kwargs) as client:
                resp = client.post(
                    f"{self._bridge_url}/send",
                    json=payload,
                    headers={"Content-Type": "application/json"},
                )
                resp.raise_for_status()
                parsed = resp.json() if resp.text.strip() else {"status": "sent"}
            return CapabilityResult(
                success=True,
                output_text=f"Mensaje WhatsApp enviado a {to_phone}.",
                data={"action": action, "to": to_phone, "bridge_response": parsed},
            )
        except httpx.HTTPStatusError as http_err:
            return CapabilityResult(
                success=False,
                output_text="",
                error_message=f"Error HTTP enviando por puente WhatsApp ({http_err.response.status_code}).",
            )
        except Exception as exc:
            return CapabilityResult(
                success=False,
                output_text="",
                error_message=f"No se pudo enviar mensaje WhatsApp a {to_phone}: {exc}",
            )
