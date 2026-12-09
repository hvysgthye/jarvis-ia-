"""
Contratos inmutables del cliente desacoplado JARVIS Desktop (Fase 14.3 — ADR-030).

Frontera estricta:
- Cero dependencias de SQLite ni de módulos internos de `codigo/jarvis/`.
- Todos los contratos de datos son `Enum` o `@dataclass(frozen=True)`.
"""

from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Any, Mapping, Optional, Tuple


class TrayState(str, Enum):
    """Estados visibles de la bandeja del sistema (ADR-030 §5)."""

    CONNECTED = "CONNECTED"
    LOCAL_ONLY_OFFLINE = "LOCAL_ONLY_OFFLINE"
    APPROVAL_PENDING_ADR002 = "APPROVAL_PENDING_ADR002"
    GATEWAY_UNAVAILABLE = "GATEWAY_UNAVAILABLE"


class VoiceOverlayState(str, Enum):
    """Estados visibles del overlay de voz coherentes con ADR-028 y ADR-030."""

    IDLE = "IDLE"
    LISTENING = "LISTENING"
    TRANSCRIBING = "TRANSCRIBING"
    THINKING = "THINKING"
    SPEAKING = "SPEAKING"
    BLOCKED = "BLOCKED"


@dataclass(frozen=True)
class DesktopClientConfig:
    """Configuración inmutable del cliente JARVIS Desktop hacia JARVIS Modular."""

    gateway_base_url: str = "http://127.0.0.1:8000"
    workspace_id: str = "default"
    user_id: str = "default_user"
    timeout_s: float = 15.0
    allow_non_loopback: bool = False
    single_instance_lock_path: Optional[str] = None
    keystore_dir: Optional[str] = None


@dataclass(frozen=True)
class DesktopSessionCredential:
    """Credencial de sesión Bearer en memoria con representación redactada (0 secretos en logs)."""

    workspace_id: str
    user_id: str
    access_token: str = field(repr=False)
    issued_at: float = 0.0

    def __repr__(self) -> str:
        return (
            f"DesktopSessionCredential(workspace_id={self.workspace_id!r}, "
            f"user_id={self.user_id!r}, access_token='[REDACTED]', issued_at={self.issued_at!r})"
        )


@dataclass(frozen=True)
class GatewayHealthSnapshot:
    """Instantánea de salud reportada por `GET /v1/intelligence/health`."""

    available: bool
    status: str
    offline_mode: bool
    local_only_guard_active: bool
    detail: str = ""


@dataclass(frozen=True)
class DesktopSSEEvent:
    """Evento SSE inmutable recibido desde `POST /v1/intelligence/chat/stream`."""

    event: str
    data: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        frozen = MappingProxyType(dict(self.data)) if self.data else MappingProxyType({})
        object.__setattr__(self, "data", frozen)


@dataclass(frozen=True)
class HotkeyBinding:
    """Definición inmutable de atajo global del cliente Desktop."""

    hotkey_id: str
    accelerator: str
    action: str
    enabled: bool = True


@dataclass(frozen=True)
class DesktopStateSnapshot:
    """Instantánea inmutable del ciclo de vida del cliente Desktop."""

    tray_state: TrayState
    voice_overlay_state: VoiceOverlayState
    gateway_available: bool
    pending_approvals_count: int
    active_streams_count: int
    authenticated: bool
    hotkeys: Tuple[HotkeyBinding, ...]
    captured_at: float
