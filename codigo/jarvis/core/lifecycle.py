"""
Gestión del Ciclo de Vida y Estados del Core Oficial de JARVIS AI.
Soporta tracking thread-safe de misiones concurrentes sin bloquear el estado READY (TASK-C2).
"""

from enum import Enum, auto
import logging
import threading
from typing import Callable, FrozenSet, List, Set
from .exceptions import CoreException


class CoreState(Enum):
    UNINITIALIZED = auto()
    BOOTSTRAP = auto()
    READY = auto()
    RUNNING = auto()
    SHUTDOWN = auto()
    FAILED = auto()


class LifecycleManager:
    """Administra el arranque, estado de disponibilidad, misiones activas y apagado ordenado del Core."""

    def __init__(self):
        self._state: CoreState = CoreState.UNINITIALIZED
        self._shutdown_hooks: List[Callable[[], None]] = []
        self._active_missions: Set[str] = set()
        self._lock = threading.RLock()
        self._logger = logging.getLogger("JARVIS.Core.Lifecycle")

    @property
    def state(self) -> CoreState:
        with self._lock:
            return self._state

    @property
    def active_mission_count(self) -> int:
        with self._lock:
            return len(self._active_missions)

    @property
    def active_missions(self) -> FrozenSet[str]:
        with self._lock:
            return frozenset(self._active_missions)

    def is_accepting_requests(self) -> bool:
        with self._lock:
            return self._state in (CoreState.READY, CoreState.RUNNING)

    def start(self) -> None:
        """Inicia la secuencia de bootstrap y coloca al Core en estado READY."""
        with self._lock:
            if self._state not in (CoreState.UNINITIALIZED, CoreState.SHUTDOWN):
                raise CoreException(
                    f"No se puede iniciar el Core desde el estado actual: {self._state.name}",
                    code="INVALID_STATE_TRANSITION",
                )

            self._state = CoreState.BOOTSTRAP
            self._active_missions.clear()
            self._logger.info("Secuencia de bootstrap del Core iniciada.")

            self._state = CoreState.READY
            self._logger.info("Core inicializado y en estado READY.")

    def begin_mission(self, mission_id: str) -> bool:
        """Registra una misión concurrente si el Core está operativo (READY/RUNNING)."""
        with self._lock:
            if self._state not in (CoreState.READY, CoreState.RUNNING):
                return False
            self._active_missions.add(mission_id)
            return True

    def end_mission(self, mission_id: str) -> None:
        """Libera el tracking de una misión completada o fallida."""
        with self._lock:
            self._active_missions.discard(mission_id)

    def set_running(self) -> None:
        with self._lock:
            if self._state not in (CoreState.READY, CoreState.RUNNING):
                raise CoreException("El Core debe estar READY antes de pasar a RUNNING.")
            self._state = CoreState.RUNNING

    def set_idle(self) -> None:
        with self._lock:
            if self._state == CoreState.RUNNING and not self._active_missions:
                self._state = CoreState.READY

    def set_failed(self) -> None:
        with self._lock:
            self._state = CoreState.FAILED

    def register_shutdown_hook(self, hook: Callable[[], None]) -> None:
        with self._lock:
            self._shutdown_hooks.append(hook)

    def shutdown(self) -> None:
        """Realiza el apagado ordenado (graceful shutdown) del Core."""
        self._logger.info("Iniciando apagado ordenado del Core...")
        with self._lock:
            hooks = list(reversed(self._shutdown_hooks))
        try:
            for hook in hooks:
                try:
                    hook()
                except Exception as e:
                    self._logger.error(f"Error durante la ejecución del hook de apagado: {e}")
        finally:
            with self._lock:
                self._active_missions.clear()
                self._state = CoreState.SHUTDOWN
            self._logger.info("Core en estado SHUTDOWN completo.")
