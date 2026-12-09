"""
Aplicación principal desacoplada `JarvisDesktopApp` (Fase 14.3 — ADR-030).

Orquesta instancia única, keystore nativo del SO, cliente HTTP/SSE ADR-012,
bandeja del sistema, atajos globales, overlay de voz y cierre limpio sin huérfanos.
"""

import threading
import time
from typing import Optional

import httpx

from .contracts import (
    DesktopClientConfig,
    DesktopSessionCredential,
    DesktopStateSnapshot,
    HotkeyBinding,
    TrayState,
    VoiceOverlayState,
)
from .exceptions import DesktopAuthError, GatewayUnavailableError
from .gateway_client import DesktopGatewayClient
from .keystore import DesktopKeystore
from .lifecycle import (
    HotkeyRegistry,
    SingleInstanceGuard,
    VoiceOverlayController,
    compute_tray_state,
)


class JarvisDesktopApp:
    """Fachada del cliente nativo desacoplado JARVIS Desktop (consumidor estricto del Gateway)."""

    def __init__(
        self,
        config: DesktopClientConfig,
        *,
        transport: Optional[httpx.BaseTransport] = None,
    ) -> None:
        self.config = config
        self._lock = threading.RLock()
        self.single_instance = SingleInstanceGuard(config.single_instance_lock_path)
        self.keystore = DesktopKeystore(config.keystore_dir)
        self.client = DesktopGatewayClient(config, self.keystore, transport=transport)
        self.hotkeys = HotkeyRegistry()
        self.voice_overlay = VoiceOverlayController(on_cancel_turn=self.client.cancel_all_streams)

        self._tray_state = TrayState.GATEWAY_UNAVAILABLE
        self._gateway_available = False
        self._pending_approvals_count = 0
        self._cockpit_visible = False
        self._started = False

    @property
    def cockpit_visible(self) -> bool:
        return self._cockpit_visible

    def start(self) -> DesktopStateSnapshot:
        """Arranca la instancia única, registra hotkeys globales y sincroniza salud del Gateway."""
        with self._lock:
            if not self._started:
                self.single_instance.acquire()
                self._register_default_hotkeys()
                self._started = True
        return self.refresh_status()

    def _register_default_hotkeys(self) -> None:
        self.hotkeys.register(
            HotkeyBinding("toggle_cockpit", "Ctrl+Shift+J", "toggle_cockpit", enabled=True),
            self._toggle_cockpit,
        )
        self.hotkeys.register(
            HotkeyBinding("push_to_talk", "Ctrl+Shift+Space", "push_to_talk", enabled=True),
            lambda: self.voice_overlay.set_state(VoiceOverlayState.LISTENING),
        )
        self.hotkeys.register(
            HotkeyBinding("barge_in_cancel", "Escape", "barge_in_cancel", enabled=True),
            lambda: self.voice_overlay.cancel_turn(),
        )

    def _toggle_cockpit(self) -> None:
        with self._lock:
            self._cockpit_visible = not self._cockpit_visible

    def authenticate(self, access_token: str) -> None:
        """Almacena la credencial Bearer exclusivamente en el keystore nativo del SO (0 texto plano)."""
        cred = DesktopSessionCredential(
            workspace_id=self.config.workspace_id,
            user_id=self.config.user_id,
            access_token=access_token,
            issued_at=time.time(),
        )
        self.keystore.store_session(cred)

    def logout(self) -> None:
        """Cancela streams activos y purga credenciales de memoria y keystore."""
        self.client.cancel_all_streams()
        self.keystore.clear_session(self.config.workspace_id, self.config.user_id)
        self.voice_overlay.set_state(VoiceOverlayState.IDLE)

    def is_authenticated(self) -> bool:
        return self.keystore.load_session(self.config.workspace_id, self.config.user_id) is not None

    def refresh_status(self) -> DesktopStateSnapshot:
        """Consulta `/v1/intelligence/health` y aprobaciones ADR-002 actualizando el estado de bandeja."""
        health = self.client.check_health()
        pending_count = 0

        if health.available and self.is_authenticated():
            try:
                apr_resp = self.client.list_approvals(include_resolved=False)
                approvals = apr_resp.get("approvals", [])
                pending_count = sum(1 for a in approvals if str(a.get("status", "")).upper() == "PENDING")
            except (DesktopAuthError, GatewayUnavailableError):
                pending_count = 0
            except Exception:  # noqa: BLE001
                pending_count = 0

        tray = compute_tray_state(health, pending_approvals_count=pending_count)
        with self._lock:
            self._tray_state = tray
            self._gateway_available = health.available
            self._pending_approvals_count = pending_count

        return self.snapshot()

    def snapshot(self) -> DesktopStateSnapshot:
        with self._lock:
            return DesktopStateSnapshot(
                tray_state=self._tray_state,
                voice_overlay_state=self.voice_overlay.state,
                gateway_available=self._gateway_available,
                pending_approvals_count=self._pending_approvals_count,
                active_streams_count=self.client.active_streams_count,
                authenticated=self.is_authenticated(),
                hotkeys=self.hotkeys.list_bindings(),
                captured_at=time.time(),
            )

    def shutdown(self) -> int:
        """Cierra todos los streams SSE activos (0 huérfanos), cliente HTTP y lock de instancia única."""
        cancelled = self.client.cancel_all_streams()
        self.voice_overlay.set_state(VoiceOverlayState.IDLE)
        self.client.close()
        self.single_instance.release()
        with self._lock:
            self._started = False
            self._tray_state = TrayState.GATEWAY_UNAVAILABLE
            self._gateway_available = False
        return cancelled
