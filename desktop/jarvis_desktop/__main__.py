"""
Punto de entrada ejecutable `python -m jarvis_desktop` (Fase 5 — Agente Nativo Ligero Windows 11).

Implementa un residente ligero (~15 MB RAM, 0 Chromium embebido, 0 SQLite, 0 jarvis.*):
- Icono nativo en System Tray de Windows 11 vía `Shell_NotifyIconW` con menú contextual.
- Atajos globales `RegisterHotKey`:
  - `Ctrl+Alt+J`: enfocar o abrir una única ventana PWA del Cockpit (sin pestañas duplicadas).
  - `Ctrl+Alt+Space`: activar HUD/Voz Push-to-Talk en la ventana PWA.
- Detector acústico PCM de doble palmada integrado (algoritmo compatible con `clap_sentinel.py`,
  100 % en RAM vía `winmm.waveIn*` cuando se ejecuta en Windows y está habilitado).
"""

from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import json
import math
import os
import struct
import sys
import threading
import time
from typing import Callable, Optional, Sequence

from .app import JarvisDesktopApp, focus_or_open_pwa_window
from .contracts import DesktopClientConfig, VoiceOverlayState
from .exceptions import SingleInstanceConflictError
import logging

_logger = logging.getLogger(__name__)

# Constantes Win32 para System Tray y Hotkeys Globales
_WM_DESTROY = 0x0002
_WM_COMMAND = 0x0111
_WM_TIMER = 0x0113
_WM_HOTKEY = 0x0312
_WM_USER = 0x0400
_WM_TRAYICON = _WM_USER + 20
_WM_LBUTTONDBLCLK = 0x0203
_WM_RBUTTONUP = 0x0205

_NIM_ADD = 0x00000000
_NIM_MODIFY = 0x00000001
_NIM_DELETE = 0x00000002
_NIF_MESSAGE = 0x00000001
_NIF_ICON = 0x00000002
_NIF_TIP = 0x00000004

_MOD_ALT = 0x0001
_MOD_CONTROL = 0x0002
_MOD_NOREPEAT = 0x4000
_VK_J = 0x4A
_VK_SPACE = 0x20

_HOTKEY_ID_COCKPIT = 1
_HOTKEY_ID_VOICE = 2

_MENU_ID_OPEN_COCKPIT = 1001
_MENU_ID_VOICE_PTT = 1002
_MENU_ID_TOGGLE_CLAP = 1003
_MENU_ID_REFRESH_STATUS = 1004
_MENU_ID_EXIT = 1005

_MF_STRING = 0x0000
_MF_SEPARATOR = 0x0800
_TPM_RIGHTBUTTON = 0x0002
_TPM_LEFTALIGN = 0x0000
_IDI_APPLICATION = 32512


class DoubleClapDetector:
    """Detector PCM de doble palmada (220ms-900ms) en RAM compatible con `clap_sentinel.py`."""

    def __init__(
        self,
        *,
        sample_rate: int = 16_000,
        min_gap_s: float = 0.22,
        max_gap_s: float = 0.90,
        cooldown_s: float = 2.0,
        min_peak: float = 0.28,
        min_rms: float = 0.035,
        ratio_multiplier: float = 5.0,
    ) -> None:
        self.sample_rate = int(sample_rate)
        self.min_gap_s = float(min_gap_s)
        self.max_gap_s = float(max_gap_s)
        self.cooldown_s = float(cooldown_s)
        self.min_peak = float(min_peak)
        self.min_rms = float(min_rms)
        self.ratio_multiplier = float(ratio_multiplier)

        self._noise_floor = 0.015
        self._first_clap_ts = 0.0
        self._last_peak_ts = 0.0
        self._cooldown_until = 0.0

    def analyze_pcm_chunk(self, raw_pcm: bytes, now: Optional[float] = None) -> bool:
        """Retorna True cuando detecta una doble palmada limpia sobre PCM 16-bit LE mono."""
        if not raw_pcm or len(raw_pcm) < 2:
            return False
        ts = time.monotonic() if now is None else float(now)
        if ts < self._cooldown_until:
            return False

        n_samples = len(raw_pcm) // 2
        samples = struct.unpack(f"<{n_samples}h", raw_pcm[: n_samples * 2])
        peak = 0.0
        sum_sq = 0.0
        for s in samples:
            v = abs(s) / 32768.0
            if v > peak:
                peak = v
            sum_sq += v * v
        rms = math.sqrt(sum_sq / float(n_samples))

        self._noise_floor = self._noise_floor * 0.96 + rms * 0.04
        threshold = max(self.min_peak, self._noise_floor * self.ratio_multiplier)

        if peak >= threshold and rms >= self.min_rms and (ts - self._last_peak_ts) > 0.14:
            self._last_peak_ts = ts
            gap = ts - self._first_clap_ts
            if self._first_clap_ts > 0.0 and self.min_gap_s <= gap <= self.max_gap_s:
                self._first_clap_ts = 0.0
                self._cooldown_until = ts + self.cooldown_s
                return True
            self._first_clap_ts = ts

        if self._first_clap_ts > 0.0 and (ts - self._first_clap_ts) > (self.max_gap_s + 0.08):
            self._first_clap_ts = 0.0
        return False


class _WinMMClapSentinelThread:
    """Hilo ligero de escucha PCM en RAM vía Windows `winmm.dll` (sin dependencias externas)."""

    def __init__(self, on_double_clap: Callable[[], None]) -> None:
        self._on_double_clap = on_double_clap
        self._detector = DoubleClapDetector()
        self._stop_evt = threading.Event()
        self._paused_evt = threading.Event()
        self._thread: Optional[threading.Thread] = None

    @property
    def active(self) -> bool:
        return (
            self._thread is not None
            and self._thread.is_alive()
            and not self._stop_evt.is_set()
            and not self._paused_evt.is_set()
        )

    def start(self) -> None:
        if sys.platform != "win32":
            return
        if self._thread is not None and self._thread.is_alive():
            self._paused_evt.clear()
            return
        self._stop_evt.clear()
        self._paused_evt.clear()
        self._thread = threading.Thread(target=self._run, name="jarvis-desktop-clap", daemon=True)
        self._thread.start()

    def toggle_pause(self) -> bool:
        if self._paused_evt.is_set():
            self._paused_evt.clear()
            return True
        self._paused_evt.set()
        return False

    def stop(self) -> None:
        self._stop_evt.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.5)
        self._thread = None

    def _run(self) -> None:
        class _WAVEFORMATEX(ctypes.Structure):
            _fields_ = [
                ("wFormatTag", wintypes.WORD),
                ("nChannels", wintypes.WORD),
                ("nSamplesPerSec", wintypes.DWORD),
                ("nAvgBytesPerSec", wintypes.DWORD),
                ("nBlockAlign", wintypes.WORD),
                ("wBitsPerSample", wintypes.WORD),
                ("cbSize", wintypes.WORD),
            ]

        class _WAVEHDR(ctypes.Structure):
            _fields_ = [
                ("lpData", ctypes.c_char_p),
                ("dwBufferLength", wintypes.DWORD),
                ("dwBytesRecorded", wintypes.DWORD),
                ("dwUser", ctypes.c_void_p),
                ("dwFlags", wintypes.DWORD),
                ("dwLoops", wintypes.DWORD),
                ("lpNext", ctypes.c_void_p),
                ("reserved", ctypes.c_void_p),
            ]

        winmm = ctypes.windll.winmm  # type: ignore[attr-defined]
        sample_rate = 16_000
        chunk_bytes = int(sample_rate * 0.05) * 2
        wfx = _WAVEFORMATEX(1, 1, sample_rate, sample_rate * 2, 2, 16, 0)
        h_wave_in = ctypes.c_void_p()

        if winmm.waveInOpen(ctypes.byref(h_wave_in), 0xFFFFFFFF, ctypes.byref(wfx), 0, 0, 0) != 0:
            return

        buffers = []
        headers = []
        try:
            for _ in range(4):
                buf = ctypes.create_string_buffer(chunk_bytes)
                hdr = _WAVEHDR()
                hdr.lpData = ctypes.cast(buf, ctypes.c_char_p)
                hdr.dwBufferLength = chunk_bytes
                winmm.waveInPrepareHeader(h_wave_in, ctypes.byref(hdr), ctypes.sizeof(hdr))
                winmm.waveInAddBuffer(h_wave_in, ctypes.byref(hdr), ctypes.sizeof(hdr))
                buffers.append(buf)
                headers.append(hdr)

            winmm.waveInStart(h_wave_in)
            while not self._stop_evt.is_set():
                processed = False
                for buf, hdr in zip(buffers, headers):
                    if hdr.dwFlags & 0x00000001:  # WHDR_DONE
                        processed = True
                        recorded = int(hdr.dwBytesRecorded)
                        if recorded > 0 and not self._paused_evt.is_set():
                            raw = bytes(buf.raw[:recorded])
                            if self._detector.analyze_pcm_chunk(raw):
                                try:
                                    self._on_double_clap()
                                except Exception as _exc:  # noqa: BLE001
                                    _logger.debug("Suppressed non-fatal exception: %s", _exc)
                        hdr.dwFlags &= ~0x00000001
                        winmm.waveInAddBuffer(h_wave_in, ctypes.byref(hdr), ctypes.sizeof(hdr))
                if not processed:
                    time.sleep(0.02)
        finally:
            try:
                winmm.waveInStop(h_wave_in)
                winmm.waveInReset(h_wave_in)
                for hdr in headers:
                    winmm.waveInUnprepareHeader(h_wave_in, ctypes.byref(hdr), ctypes.sizeof(hdr))
                winmm.waveInClose(h_wave_in)
            except Exception as _exc:  # noqa: BLE001
                _logger.debug("Suppressed non-fatal exception: %s", _exc)


class _Win32TrayHost:
    """Host Win32 ligero de System Tray (`Shell_NotifyIconW`) y atajos globales (`RegisterHotKey`)."""

    def __init__(
        self,
        app: JarvisDesktopApp,
        *,
        pwa_url: str,
        enable_clap: bool = True,
    ) -> None:
        self._app = app
        self._pwa_url = pwa_url.rstrip("/")
        self._enable_clap = bool(enable_clap)
        self._clap: Optional[_WinMMClapSentinelThread] = None
        self._hwnd: Optional[int] = None

    def _open_cockpit(self) -> None:
        focus_or_open_pwa_window(self._pwa_url, title_hint="JARVIS")

    def _open_voice_hud(self) -> None:
        self._app.voice_overlay.set_state(VoiceOverlayState.LISTENING)
        if focus_or_open_pwa_window(self._pwa_url, title_hint="JARVIS") != "focused":
            sep = "&" if "?" in self._pwa_url else "?"
            focus_or_open_pwa_window(f"{self._pwa_url}{sep}mode=hud&autolisten=1", title_hint="JARVIS")

    def run_forever(self) -> int:
        if sys.platform != "win32":
            # En sistemas no-Windows ejecutamos bucle de sondeo simple cancelable por Ctrl+C
            try:
                while True:
                    self._app.refresh_status()
                    time.sleep(15.0)
            except KeyboardInterrupt:
                return 0

        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        shell32 = ctypes.windll.shell32  # type: ignore[attr-defined]
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]

        LRESULT = ctypes.c_ssize_t
        WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

        class _WNDCLASSW(ctypes.Structure):
            _fields_ = [
                ("style", wintypes.UINT),
                ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int),
                ("hInstance", wintypes.HINSTANCE),
                ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HANDLE),
                ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR),
                ("lpszClassName", wintypes.LPCWSTR),
            ]

        class _GUID(ctypes.Structure):
            _fields_ = [
                ("Data1", wintypes.DWORD),
                ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8),
            ]

        class _NOTIFYICONDATAW(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("hWnd", wintypes.HWND),
                ("uID", wintypes.UINT),
                ("uFlags", wintypes.UINT),
                ("uCallbackMessage", wintypes.UINT),
                ("hIcon", wintypes.HICON),
                ("szTip", wintypes.WCHAR * 128),
                ("dwState", wintypes.DWORD),
                ("dwStateMask", wintypes.DWORD),
                ("szInfo", wintypes.WCHAR * 256),
                ("uVersion", wintypes.UINT),
                ("szInfoTitle", wintypes.WCHAR * 64),
                ("dwInfoFlags", wintypes.DWORD),
                ("guidItem", _GUID),
                ("hBalloonIcon", wintypes.HICON),
            ]

        user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.DefWindowProcW.restype = LRESULT
        user32.RegisterClassW.argtypes = [ctypes.POINTER(_WNDCLASSW)]
        user32.RegisterClassW.restype = wintypes.ATOM
        user32.CreateWindowExW.argtypes = [
            wintypes.DWORD,
            wintypes.LPCWSTR,
            wintypes.LPCWSTR,
            wintypes.DWORD,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.HWND,
            wintypes.HMENU,
            wintypes.HINSTANCE,
            wintypes.LPVOID,
        ]
        user32.CreateWindowExW.restype = wintypes.HWND
        user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
        user32.RegisterHotKey.restype = wintypes.BOOL
        user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.UnregisterHotKey.restype = wintypes.BOOL
        shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(_NOTIFYICONDATAW)]
        shell32.Shell_NotifyIconW.restype = wintypes.BOOL
        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE
        user32.LoadIconW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
        user32.LoadIconW.restype = wintypes.HICON

        h_instance = kernel32.GetModuleHandleW(None)
        nid = _NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
        nid.uID = 1
        nid.uFlags = _NIF_MESSAGE | _NIF_ICON | _NIF_TIP
        nid.uCallbackMessage = _WM_TRAYICON
        nid.hIcon = user32.LoadIconW(None, ctypes.c_void_p(_IDI_APPLICATION))

        def _update_tooltip() -> None:
            snap = self._app.refresh_status()
            tip = f"JARVIS ({snap.tray_state.value})"
            if snap.pending_approvals_count > 0:
                tip += f" · {snap.pending_approvals_count} pendiente(s)"
            nid.szTip = tip[:127]
            if self._hwnd:
                shell32.Shell_NotifyIconW(_NIM_MODIFY, ctypes.byref(nid))

        def _show_context_menu(hwnd: int) -> None:
            hmenu = user32.CreatePopupMenu()
            if not hmenu:
                return
            try:
                user32.AppendMenuW(hmenu, _MF_STRING, _MENU_ID_OPEN_COCKPIT, "Abrir JARVIS Start Hub (Ctrl+Alt+J)")
                user32.AppendMenuW(hmenu, _MF_STRING, _MENU_ID_VOICE_PTT, "Activar Voz / HUD (Ctrl+Alt+Space)")
                clap_label = (
                    "Pausar detección de aplausos"
                    if (self._clap is not None and self._clap.active)
                    else "Reanudar detección de aplausos"
                )
                user32.AppendMenuW(hmenu, _MF_STRING, _MENU_ID_TOGGLE_CLAP, clap_label)
                user32.AppendMenuW(hmenu, _MF_STRING, _MENU_ID_REFRESH_STATUS, "Actualizar estado")
                user32.AppendMenuW(hmenu, _MF_SEPARATOR, 0, None)
                user32.AppendMenuW(hmenu, _MF_STRING, _MENU_ID_EXIT, "Salir")

                pt = wintypes.POINT()
                user32.GetCursorPos(ctypes.byref(pt))
                user32.SetForegroundWindow(hwnd)
                user32.TrackPopupMenu(
                    hmenu,
                    _TPM_LEFTALIGN | _TPM_RIGHTBUTTON,
                    pt.x,
                    pt.y,
                    0,
                    hwnd,
                    None,
                )
                user32.PostMessageW(hwnd, 0, 0, 0)
            finally:
                user32.DestroyMenu(hmenu)

        def _wnd_proc(hwnd: int, msg: int, wparam: int, lparam: int) -> int:
            if msg == _WM_TRAYICON:
                if lparam == _WM_LBUTTONDBLCLK:
                    self._open_cockpit()
                elif lparam == _WM_RBUTTONUP:
                    _show_context_menu(hwnd)
                return 0
            if msg == _WM_HOTKEY:
                if wparam == _HOTKEY_ID_COCKPIT:
                    self._open_cockpit()
                elif wparam == _HOTKEY_ID_VOICE:
                    self._open_voice_hud()
                return 0
            if msg == _WM_COMMAND:
                cmd_id = wparam & 0xFFFF
                if cmd_id == _MENU_ID_OPEN_COCKPIT:
                    self._open_cockpit()
                elif cmd_id == _MENU_ID_VOICE_PTT:
                    self._open_voice_hud()
                elif cmd_id == _MENU_ID_TOGGLE_CLAP and self._clap is not None:
                    self._clap.toggle_pause()
                elif cmd_id == _MENU_ID_REFRESH_STATUS:
                    _update_tooltip()
                elif cmd_id == _MENU_ID_EXIT:
                    user32.DestroyWindow(hwnd)
                return 0
            if msg == _WM_TIMER:
                _update_tooltip()
                return 0
            if msg == _WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
            return int(user32.DefWindowProcW(hwnd, msg, wparam, lparam))

        wnd_proc_cb = WNDPROC(_wnd_proc)
        class_name = f"JarvisDesktopTrayClass_{os.getpid()}"
        wc = _WNDCLASSW()
        wc.lpfnWndProc = wnd_proc_cb
        wc.hInstance = h_instance
        wc.lpszClassName = class_name
        user32.RegisterClassW(ctypes.byref(wc))

        hwnd = user32.CreateWindowExW(0, class_name, "JARVIS Desktop Tray", 0, 0, 0, 0, 0, None, None, h_instance, None)
        if not hwnd:
            return 1
        self._hwnd = hwnd
        nid.hWnd = hwnd
        nid.szTip = "JARVIS Desktop — Conectando..."
        shell32.Shell_NotifyIconW(_NIM_ADD, ctypes.byref(nid))

        user32.RegisterHotKey(hwnd, _HOTKEY_ID_COCKPIT, _MOD_CONTROL | _MOD_ALT | _MOD_NOREPEAT, _VK_J)
        user32.RegisterHotKey(hwnd, _HOTKEY_ID_VOICE, _MOD_CONTROL | _MOD_ALT | _MOD_NOREPEAT, _VK_SPACE)
        user32.SetTimer(hwnd, 1, 15_000, None)

        if self._enable_clap:
            self._clap = _WinMMClapSentinelThread(on_double_clap=self._open_voice_hud)
            self._clap.start()

        _update_tooltip()

        msg_struct = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg_struct), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg_struct))
                user32.DispatchMessageW(ctypes.byref(msg_struct))
        finally:
            if self._clap is not None:
                self._clap.stop()
            user32.KillTimer(hwnd, 1)
            user32.UnregisterHotKey(hwnd, _HOTKEY_ID_COCKPIT)
            user32.UnregisterHotKey(hwnd, _HOTKEY_ID_VOICE)
            shell32.Shell_NotifyIconW(_NIM_DELETE, ctypes.byref(nid))
        return 0


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m jarvis_desktop",
        description="Agente Nativo Ligero JARVIS Desktop (Windows 11 System Tray + Hotkeys + Clap Sentinel).",
    )
    parser.add_argument(
        "--gateway-url",
        default=os.environ.get("JARVIS_GATEWAY_URL", "http://127.0.0.1:8000"),
        help="URL del Gateway JARVIS (loopback por defecto).",
    )
    parser.add_argument(
        "--pwa-url",
        default=os.environ.get("JARVIS_PWA_URL", "http://127.0.0.1:3000"),
        help="URL de la consola web PWA.",
    )
    parser.add_argument(
        "--workspace-id",
        default=os.environ.get("JARVIS_WORKSPACE_ID", "default_workspace"),
        help="ID del workspace activo.",
    )
    parser.add_argument(
        "--user-id",
        default=os.environ.get("JARVIS_USER_ID", "hector"),
        help="ID de usuario operador.",
    )
    parser.add_argument(
        "--lock-path",
        default=None,
        help="Ruta opcional para el lock de instancia única.",
    )
    parser.add_argument(
        "--disable-clap",
        action="store_true",
        help="Desactiva el hilo PCM de doble palmada en segundo plano.",
    )
    parser.add_argument(
        "--check",
        "--dry-run",
        dest="check_only",
        action="store_true",
        help="Verifica instancia única, keystore y estado del Gateway en JSON y sale limpiamente.",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    cfg = DesktopClientConfig(
        gateway_base_url=args.gateway_url,
        workspace_id=args.workspace_id,
        user_id=args.user_id,
        single_instance_lock_path=args.lock_path,
    )
    app = JarvisDesktopApp(cfg)
    try:
        snap = app.start()
    except SingleInstanceConflictError as exc:
        print(json.dumps({"status": "already_running", "detail": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2

    try:
        if args.check_only:
            payload = {
                "status": "ok",
                "tray_state": snap.tray_state.value,
                "gateway_available": snap.gateway_available,
                "keystore_backend": app.keystore.backend_name,
                "authenticated": snap.authenticated,
                "pwa_url": args.pwa_url,
                "clap_enabled": not args.disable_clap,
            }
            print(json.dumps(payload, ensure_ascii=False))
            return 0

        host = _Win32TrayHost(app, pwa_url=args.pwa_url, enable_clap=not args.disable_clap)
        return host.run_forever()
    finally:
        app.shutdown()


if __name__ == "__main__":
    raise SystemExit(main())
