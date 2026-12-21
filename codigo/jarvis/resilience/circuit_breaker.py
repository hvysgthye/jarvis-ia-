"""
Cortacircuitos de Protección (CircuitBreaker).
Fase III — Programa E.
"""

import threading
import time
from typing import Any, Callable, Tuple, Type
from .contracts import CircuitState


class CircuitBreakerOpenException(Exception):
    """Lanzada cuando el CircuitBreaker se encuentra en estado OPEN."""
    pass


class CircuitBreaker:
    """Implementación thread-safe de la Máquina de Estados Closed -> Open -> HalfOpen."""

    def __init__(self, failure_threshold: int = 3, reset_timeout_seconds: float = 5.0):
        self._failure_threshold = failure_threshold
        self._reset_timeout = reset_timeout_seconds
        self._state = CircuitState.CLOSED
        self._failure_count = 0
        self._last_failure_time = 0.0
        self._half_open_probe_in_flight = False
        self._lock = threading.RLock()

    @property
    def state(self) -> CircuitState:
        with self._lock:
            if self._state == CircuitState.OPEN:
                if time.time() - self._last_failure_time > self._reset_timeout:
                    self._state = CircuitState.HALF_OPEN
                    self._half_open_probe_in_flight = False
            return self._state

    def record_success(self) -> None:
        """Registra un éxito confirmado (resetea fallos en CLOSED y cierra HALF_OPEN -> CLOSED de forma atómica)."""
        with self._lock:
            self._failure_count = 0
            if self._state == CircuitState.HALF_OPEN:
                self._state = CircuitState.CLOSED
                self._half_open_probe_in_flight = False

    def record_failure(self) -> None:
        """Registra un fallo real de infraestructura/proveedor de forma atómica."""
        with self._lock:
            self._failure_count += 1
            self._last_failure_time = time.time()
            if self._state == CircuitState.HALF_OPEN or self._failure_count >= self._failure_threshold:
                self._state = CircuitState.OPEN
                self._half_open_probe_in_flight = False

    def execute(
        self,
        action: Callable[[], Any],
        *,
        ignored_exceptions: Tuple[Type[BaseException], ...] = (),
    ) -> Any:
        acquired_half_open_probe = False
        with self._lock:
            current_st = self.state
            if current_st == CircuitState.OPEN:
                raise CircuitBreakerOpenException("CircuitBreaker en estado OPEN. Solicitud rechazada.")
            if current_st == CircuitState.HALF_OPEN:
                if self._half_open_probe_in_flight:
                    raise CircuitBreakerOpenException(
                        "CircuitBreaker en estado HALF_OPEN: sonda de recuperación en curso."
                    )
                self._half_open_probe_in_flight = True
                acquired_half_open_probe = True

        try:
            result = action()
            self.record_success()
            return result
        except Exception as e:
            if ignored_exceptions and isinstance(e, ignored_exceptions):
                if acquired_half_open_probe:
                    with self._lock:
                        self._half_open_probe_in_flight = False
                raise e
            self.record_failure()
            raise e
        except BaseException:
            if acquired_half_open_probe:
                with self._lock:
                    self._half_open_probe_in_flight = False
            raise
