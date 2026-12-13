"""
Capacidad saliente de WhatsApp (WhatsAppSendCapability) sobre httpx.
Envía mensajes o archivos hacia el puente QR local (Baileys) o Meta Cloud API,
exigiendo confirmación previa cuando el destinatario es un tercero bajo política Copiloto.
"""

import os
import re
from typing import Any, Dict, FrozenSet, Optional, Tuple

import httpx

from jarvis.agents.contracts import AgentTaskRequest
from .base import BaseCapability
from .contracts import CapabilityResult, CapabilityTrustLevel

_MAX_MEDIA_BYTES = 16 * 1024 * 1024
_ALLOWED_MEDIA_EXTENSIONS: FrozenSet[str] = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".webp",
        ".gif",
        ".pdf",
        ".txt",
        ".csv",
        ".md",
        ".mp3",
        ".ogg",
        ".wav",
        ".mp4",
        ".docx",
        ".xlsx",
    }
)
_WINDOWS_RESERVED_DEVICES: FrozenSet[str] = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)


def resolve_safe_whatsapp_media_path(
    candidate_path: str,
    staging_dir: Optional[str] = None,
) -> str:
    """Confina `send_media` estrictamente dentro de `WA_MEDIA_STAGING_DIR` (anti-LFI / anti-symlink)."""
    if not isinstance(candidate_path, str) or not candidate_path.strip():
        raise PermissionError("media_path vacío o inválido.")
    raw = candidate_path.strip()
    if "\x00" in raw or "\r" in raw or "\n" in raw:
        raise PermissionError("media_path contiene caracteres de control prohibidos.")
    if raw.startswith("\\\\") or raw.startswith("//"):
        raise PermissionError("Rutas UNC prohibidas en send_media.")

    for seg in re.split(r"[\\/]+", raw):
        stem = seg.split(".", 1)[0].upper()
        if stem in _WINDOWS_RESERVED_DEVICES:
            raise PermissionError(f"Dispositivo reservado prohibido en media_path: {seg!r}.")

    root_raw = staging_dir or os.environ.get("WA_MEDIA_STAGING_DIR", "").strip() or "data/media_staging"
    os.makedirs(root_raw, exist_ok=True)
    real_root = os.path.realpath(os.path.abspath(root_raw))
    joined = os.path.abspath(raw) if os.path.isabs(raw) else os.path.abspath(os.path.join(real_root, raw))

    try:
        rel_lex = os.path.relpath(joined, real_root)
    except ValueError as exc:
        raise PermissionError("Acceso denegado: media_path fuera de WA_MEDIA_STAGING_DIR.") from exc

    if not rel_lex or rel_lex == "." or rel_lex.startswith("..") or os.path.isabs(rel_lex):
        raise PermissionError("Acceso denegado: media_path fuera de WA_MEDIA_STAGING_DIR.")

    # Verificar explícitamente cada segmento para bloquear symlinks
    probe = real_root
    for seg in rel_lex.split(os.sep):
        if not seg or seg == ".":
            continue
        probe = os.path.join(probe, seg)
        if os.path.islink(probe):
            raise PermissionError("Acceso denegado: symlinks prohibidos en send_media.")

    real_target = os.path.realpath(joined)
    try:
        common = os.path.commonpath([real_root, real_target])
    except ValueError as exc:
        raise PermissionError("Escape fuera de WA_MEDIA_STAGING_DIR bloqueado.") from exc

    if os.path.normcase(common) != os.path.normcase(real_root) or os.path.normcase(real_target) == os.path.normcase(real_root):
        raise PermissionError("Acceso denegado: media_path fuera de WA_MEDIA_STAGING_DIR.")

    if not os.path.isfile(real_target):
        raise FileNotFoundError(f"Archivo multimedia no encontrado en WA_MEDIA_STAGING_DIR: {candidate_path}")

    if os.path.getsize(real_target) > _MAX_MEDIA_BYTES:
        raise PermissionError(f"Archivo excede el límite máximo permitido de {_MAX_MEDIA_BYTES} bytes (16 MB).")

    ext = os.path.splitext(real_target)[1].lower()
    if ext not in _ALLOWED_MEDIA_EXTENSIONS:
        raise PermissionError(f"Extensión de archivo no permitida en send_media: '{ext or '(sin extensión)'}'.")

    return real_target


class WhatsAppSendCapability(BaseCapability):
    """Capacidad controlada para enviar mensajes y archivos multimedia por WhatsApp."""

    def __init__(
        self,
        bridge_url: Optional[str] = None,
        transport: Optional[Any] = None,
        owner_phone: Optional[str] = None,
        http_transport: Optional[httpx.BaseTransport] = None,
        bridge_secret: Optional[str] = None,
        media_staging_dir: Optional[str] = None,
    ):
        self._bridge_url = (bridge_url or os.environ.get("JARVIS_WA_BRIDGE_URL", "http://127.0.0.1:8090")).rstrip("/")
        self._transport = transport
        self._owner_phone = owner_phone or os.environ.get("JARVIS_WA_OWNER_PHONE", "")
        self._http_transport = http_transport
        self._bridge_secret = bridge_secret
        self._media_staging_dir = media_staging_dir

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

    def _resolve_bridge_secret(self) -> str:
        if self._bridge_secret is not None:
            return str(self._bridge_secret).strip()
        return os.environ.get("JARVIS_WA_BRIDGE_SECRET", "").strip()

    def required_permissions(self, request: AgentTaskRequest) -> Tuple[str, ...]:
        return ("execute", "write")

    def confirmation_required(self, request: AgentTaskRequest) -> bool:
        params = dict(request.parameters or {})
        action = str(params.get("action", "send_message")).strip().lower()
        # P0 ADR-002: send_media SIEMPRE exige confirmación humana explícita (incluso hacia owner_phone)
        if action == "send_media":
            return True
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
            return CapabilityResult(success=False, output_text="", error_message="Falta la ruta multimedia ('media_path').")

        payload: Dict[str, Any] = {
            "action": action,
            "to": to_phone,
            "message": message,
        }
        if action == "send_media":
            try:
                safe_media = resolve_safe_whatsapp_media_path(
                    str(media_path),
                    staging_dir=self._media_staging_dir,
                )
            except (PermissionError, FileNotFoundError) as sec_exc:
                return CapabilityResult(success=False, output_text="", error_message=str(sec_exc))
            payload["media_path"] = safe_media
        elif media_path:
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
            req_headers = {"Content-Type": "application/json"}
            bridge_secret = self._resolve_bridge_secret()
            if bridge_secret:
                req_headers["X-Jarvis-Bridge-Token"] = bridge_secret
            with httpx.Client(**kwargs) as client:
                resp = client.post(
                    f"{self._bridge_url}/send",
                    json=payload,
                    headers=req_headers,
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
