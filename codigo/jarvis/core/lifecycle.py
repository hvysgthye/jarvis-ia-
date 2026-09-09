"""
Gestión del Ciclo de Vida y Estados del Core Oficial de JARVIS AI.
"""

from enum import Enum, auto
import logging
from typing import Callable, List
from .exceptions import CoreException


class CoreState(Enum):
    UNINITIALIZED = auto()
    BOOTSTRAP = auto()
    READY = auto()
    RUNNING = auto()
    SHUTDOWN = auto()
    FAILED = auto()


class LifecycleManager:
    """Administra el arranque, estado de disponibilidad y apagado ordenado del Core."""

    def __init__(self):
        self._state: CoreState = CoreState.UNINITIALIZED
        self._shutdown_hooks: List[Callable[[], None]] = []
        self._logger = logging.getLogger("JARVIS.Core.Lifecycle")

    @property
    def state(self) -> CoreState:
        return self._state

    def start(self) -> None:
        """Inicia la secuencia de bootstrap y coloca al Core en estado READY."""
        if self._state not in (CoreState.UNINITIALIZED, CoreState.SHUTDOWN):
            raise CoreException(
                f"No se puede iniciar el Core desde el estado actual: {self._state.name}",
                code="INVALID_STATE_TRANSITION"
            )

        self._state = CoreState.BOOTSTRAP
        self._logger.info("Secuencia de bootstrap del Core iniciada.")
        
        # Simulación de verificación de componentes internos del Core
        self._state = CoreState.READY
        self._logger.info("Core inicializado y en estado READY.")

    def set_running(self) -> None:
        if self._state != CoreState.READY:
            raise CoreException("El Core debe estar READY antes de pasar a RUNNING.")
        self._state = CoreState.RUNNING

    def set_idle(self) -> None:
        if self._state == CoreState.RUNNING:
            self._state = CoreState.READY

    def set_failed(self) -> None:
        self._state = CoreState.FAILED

    def register_shutdown_hook(self, hook: Callable[[], None]) -> None:
        self._shutdown_hooks.append(hook)

    def shutdown(self) -> None:
        """Realiza el apagado ordenado (graceful shutdown) del Core."""
        self._logger.info("Iniciando apagado ordenado del Core...")
        try:
            for hook in reversed(self._shutdown_hooks):
                try:
                    hook()
                except Exception as e:
                    self._logger.error(f"Error durante la ejecución del hook de apagado: {e}")
        finally:
            self._state = CoreState.SHUTDOWN
            self._logger.info("Core en estado SHUTDOWN completo.")
