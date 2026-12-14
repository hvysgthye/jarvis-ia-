"""Paquete cliente desacoplado JARVIS Desktop (Fase 14.3 — ADR-030)."""

from .app import JarvisDesktopApp, focus_or_open_pwa_window
from .contracts import (
    DesktopClientConfig,
    DesktopSSEEvent,
    DesktopSessionCredential,
    DesktopStateSnapshot,
    GatewayHealthSnapshot,
    HotkeyBinding,
    TrayState,
    VoiceOverlayState,
)
from .exceptions import (
    DesktopAuthError,
    DesktopClientError,
    GatewayUnavailableError,
    KeystoreSecurityError,
    SingleInstanceConflictError,
)
from .gateway_client import DesktopGatewayClient, is_loopback_url
from .keystore import DesktopKeystore
from .lifecycle import (
    HotkeyRegistry,
    SingleInstanceGuard,
    VoiceOverlayController,
    compute_tray_state,
    is_pid_alive,
)

__all__ = [
    "DesktopAuthError",
    "DesktopClientConfig",
    "DesktopClientError",
    "DesktopGatewayClient",
    "DesktopKeystore",
    "DesktopSSEEvent",
    "DesktopSessionCredential",
    "DesktopStateSnapshot",
    "GatewayHealthSnapshot",
    "GatewayUnavailableError",
    "HotkeyBinding",
    "HotkeyRegistry",
    "JarvisDesktopApp",
    "KeystoreSecurityError",
    "SingleInstanceConflictError",
    "SingleInstanceGuard",
    "TrayState",
    "VoiceOverlayController",
    "VoiceOverlayState",
    "compute_tray_state",
    "focus_or_open_pwa_window",
    "is_loopback_url",
    "is_pid_alive",
]
