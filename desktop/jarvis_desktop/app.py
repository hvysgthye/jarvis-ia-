"""
Aplicación principal desacoplada `JarvisDesktopApp` (Fase 14.3 — ADR-030).

Orquesta instancia única, keystore nativo del SO, cliente HTTP/SSE ADR-012,
bandeja del sistema, atajos globales, overlay de voz y cierre limpio sin huérfanos.
"""

import ctypes
from ctypes import wintypes
import os
import shutil
import subprocess
import sys
import threading
import time
from typing import Optional
from urllib.parse import urlparse
import webbrowser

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


def _find_chromium_pwa_binary() -> Optional[str]:
    """Localiza Microsoft Edge o Google Chrome para abrir la consola como ventana PWA dedicada."""
    if sys.platform == "win32":
        pf = os.environ.get("PROGRAMFILES", r"C:\Program Files")
        pf86 = os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")
        local = os.environ.get("LOCALAPPDATA", "")
        candidates = [
            os.path.join(pf86, "Microsoft", "Edge", "Application", "msedge.exe"),
            os.path.join(pf, "Microsoft", "Edge", "Application", "msedge.exe"),
            os.path.join(pf, "Google", "Chrome", "Application", "chrome.exe"),
            os.path.join(pf86, "Google", "Chrome", "Application", "chrome.exe"),
            os.path.join(local, "Google", "Chrome", "Application", "chrome.exe"),
        ]
        for path in candidates:
            if path and os.path.isfile(path):
                return path
    for name in ("msedge", "google-chrome", "chromium", "chromium-browser"):
        found = shutil.which(name)
        if found:
            return found
    return None


_EXCLUDED_FOCUS_TITLES = (
    "visual studio code",
    "powershell",
    "windows powershell",
    "cmd.exe",
    "command prompt",
    "antigravity",
    "cursor",
    "windows terminal",
)


def _focus_existing_window_win32(title_hint: str) -> bool:
    """Enfoca una ventana visible existente cuyo título contenga `title_hint` sin duplicar pestañas."""
    if sys.platform != "win32":
        return False
    hint = (title_hint or "JARVIS").strip().lower()
    if not hint:
        return False

    user32 = ctypes.windll.user32  # type: ignore[attr-defined]
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wintypes.BOOL
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL

    matched_hwnd: list[int] = []

    def _callback(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title_lower = buf.value.lower()
        if hint in title_lower:
            if hint == "jarvis" and any(ex in title_lower for ex in _EXCLUDED_FOCUS_TITLES):
                return True
            matched_hwnd.append(hwnd)
            return False
        return True

    user32.EnumWindows(WNDENUMPROC(_callback), 0)
    if not matched_hwnd:
        return False
    hwnd = matched_hwnd[0]
    user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    user32.SetForegroundWindow(hwnd)
    return True


def focus_or_open_pwa_window(pwa_url: str, *, title_hint: str = "JARVIS") -> str:
    """
    Enfoca la ventana PWA existente de JARVIS o abre una única ventana `--app=<url>`
    sin spamear pestañas duplicadas en el navegador.
    """
    parsed = urlparse((pwa_url or "").strip())
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"URL PWA inválida (solo http/https): {pwa_url!r}")

    if _focus_existing_window_win32(title_hint):
        return "focused"

    browser_bin = _find_chromium_pwa_binary()
    if browser_bin:
        try:
            subprocess.Popen(
                [browser_bin, f"--app={pwa_url.strip()}"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return "launched_pwa"
        except OSError:
            pass

    webbrowser.open(pwa_url.strip(), new=1, autoraise=True)
    return "launched_browser"


class JarvisDesktopApp:
    """Fachada del cliente nativo desacoplado JARVIS Desktop (consumidor estricto del Gateway)."""

    def __init__(
        self,
        config: DesktopClientConfig,
        *,
        transport: Optional[httpx.BaseTransport] = None,
    ) -> None:
        self.config = config
        self._transport = transport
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
        self._local_session_authenticated = False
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
            HotkeyBinding("toggle_cockpit", "Ctrl+Alt+J", "toggle_cockpit", enabled=True),
            self._toggle_cockpit,
        )
        self.hotkeys.register(
            HotkeyBinding("push_to_talk", "Ctrl+Alt+Space", "push_to_talk", enabled=True),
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
        return (
            self.keystore.load_session(self.config.workspace_id, self.config.user_id) is not None
            or self._local_session_authenticated
        )

    def _probe_personal_local_status(self) -> tuple[bool, int]:
        headers = {
            "X-Workspace-ID": self.config.workspace_id,
            "X-User-ID": self.config.user_id,
        }
        kwargs = {"base_url": self.config.gateway_base_url, "timeout": 2.0}
        if self._transport is not None:
            kwargs["transport"] = self._transport
        try:
            with httpx.Client(**kwargs) as http:
                sess_resp = http.get("/api/v1/auth/session")
                local_authed = False
                if sess_resp.status_code == 200:
                    sess_data = sess_resp.json()
                    local_authed = bool(
                        sess_data.get("authenticated") or sess_data.get("personal_local_mode")
                    )
                pending_count = 0
                if local_authed:
                    apr_resp = http.get("/api/v1/hub/approvals", params={"status": "PENDING"}, headers=headers)
                    if apr_resp.status_code == 200:
                        items = apr_resp.json().get("approvals", [])
                        pending_count = sum(
                            1 for a in items if str(a.get("status", "")).upper() == "PENDING"
                        )
                return local_authed, pending_count
        except Exception:  # noqa: BLE001
            return False, 0

    def refresh_status(self) -> DesktopStateSnapshot:
        """Consulta `/v1/intelligence/health` y aprobaciones pendientes en modo local o keystore."""
        health = self.client.check_health()
        pending_count = 0
        has_keystore = self.keystore.load_session(self.config.workspace_id, self.config.user_id) is not None

        if health.available:
            if has_keystore:
                try:
                    apr_resp = self.client.list_approvals(include_resolved=False)
                    approvals = apr_resp.get("approvals", [])
                    pending_count = sum(1 for a in approvals if str(a.get("status", "")).upper() == "PENDING")
                except (DesktopAuthError, GatewayUnavailableError):
                    pending_count = 0
                except Exception:  # noqa: BLE001
                    pending_count = 0
            else:
                local_ok, local_pending = self._probe_personal_local_status()
                self._local_session_authenticated = local_ok
                pending_count = local_pending
        else:
            self._local_session_authenticated = False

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
