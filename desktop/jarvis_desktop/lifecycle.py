"""
Ciclo de Vida de JARVIS Desktop: Instancia Única, Tray, Hotkeys y Overlay de Voz (ADR-030 §5).

Frontera estricta: 0 SQLite, 0 lógica cognitiva, 0 llamadas a modelos locales.
"""

import os
import tempfile
import threading
import time
from typing import Callable, Dict, Optional, Tuple

from .contracts import GatewayHealthSnapshot, HotkeyBinding, TrayState, VoiceOverlayState
from .exceptions import SingleInstanceConflictError


class SingleInstanceGuard:
    """Garantiza instancia única del cliente Desktop mediante lock atómico en archivo de usuario."""

    def __init__(self, lock_path: Optional[str] = None) -> None:
        self._lock_path = (
            os.path.abspath(lock_path)
            if lock_path
            else os.path.join(tempfile.gettempdir(), "jarvis_desktop_single_instance.lock")
        )
        self._acquired = False
        self._lock = threading.RLock()

    @property
    def lock_path(self) -> str:
        return self._lock_path

    @property
    def acquired(self) -> bool:
        return self._acquired

    def acquire(self) -> None:
        with self._lock:
            if self._acquired:
                return
            parent = os.path.dirname(self._lock_path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            try:
                fd = os.open(self._lock_path, os.O_CREAT | os.O_EXCL | os.O_RDWR)
            except FileExistsError as exc:
                raise SingleInstanceConflictError(
                    f"Ya existe una instancia activa de JARVIS Desktop (lock: {self._lock_path})."
                ) from exc
            try:
                os.write(fd, f"{os.getpid()}\n{time.time():.3f}\n".encode("ascii"))
            finally:
                os.close(fd)
            self._acquired = True

    def release(self) -> None:
        with self._lock:
            if not self._acquired:
                return
            try:
                if os.path.exists(self._lock_path):
                    os.remove(self._lock_path)
            finally:
                self._acquired = False


class HotkeyRegistry:
    """Registro configurable y desactivable de atajos globales de escritorio."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._bindings: Dict[str, HotkeyBinding] = {}
        self._callbacks: Dict[str, Callable[[], None]] = {}

    def register(self, binding: HotkeyBinding, callback: Callable[[], None]) -> None:
        if not binding.hotkey_id.strip():
            raise ValueError("hotkey_id es obligatorio.")
        with self._lock:
            self._bindings[binding.hotkey_id] = binding
            self._callbacks[binding.hotkey_id] = callback

    def set_enabled(self, hotkey_id: str, enabled: bool) -> None:
        with self._lock:
            b = self._bindings.get(hotkey_id)
            if b is None:
                raise KeyError(f"Hotkey no registrado: {hotkey_id}")
            self._bindings[hotkey_id] = HotkeyBinding(
                hotkey_id=b.hotkey_id,
                accelerator=b.accelerator,
                action=b.action,
                enabled=bool(enabled),
            )

    def trigger(self, hotkey_id: str) -> float:
        """Dispara un atajo global habilitado y retorna su latencia de activación en ms."""
        t0 = time.perf_counter()
        with self._lock:
            binding = self._bindings.get(hotkey_id)
            cb = self._callbacks.get(hotkey_id)
        if binding is None or cb is None or not binding.enabled:
            return 0.0
        cb()
        return round((time.perf_counter() - t0) * 1000.0, 4)

    def list_bindings(self) -> Tuple[HotkeyBinding, ...]:
        with self._lock:
            return tuple(self._bindings[k] for k in sorted(self._bindings.keys()))


class VoiceOverlayController:
    """Controlador de estado visual del overlay de voz coherente con ADR-028 y ADR-030."""

    def __init__(self, on_cancel_turn: Callable[[], int]) -> None:
        self._lock = threading.RLock()
        self._state = VoiceOverlayState.IDLE
        self._on_cancel_turn = on_cancel_turn

    @property
    def state(self) -> VoiceOverlayState:
        with self._lock:
            return self._state

    def set_state(self, new_state: VoiceOverlayState) -> VoiceOverlayState:
        if not isinstance(new_state, VoiceOverlayState):
            raise ValueError(f"Estado de overlay inválido: {new_state!r}")
        with self._lock:
            self._state = new_state
            return self._state

    def cancel_turn(self) -> int:
        """Envía aborto inmediato a los streams SSE activos (barge-in) y retorna el overlay a IDLE."""
        cancelled = int(self._on_cancel_turn())
        with self._lock:
            self._state = VoiceOverlayState.IDLE
        return cancelled


def compute_tray_state(
    health: GatewayHealthSnapshot,
    *,
    pending_approvals_count: int = 0,
) -> TrayState:
    """Calcula el estado de bandeja del sistema de forma determinista (ADR-030 §5)."""
    if not health.available:
        return TrayState.GATEWAY_UNAVAILABLE
    if pending_approvals_count > 0:
        return TrayState.APPROVAL_PENDING_ADR002
    if health.offline_mode:
        return TrayState.LOCAL_ONLY_OFFLINE
    return TrayState.CONNECTED
