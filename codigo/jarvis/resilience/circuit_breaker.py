"""
Cortacircuitos de Protección (CircuitBreaker).
Fase III — Programa E.
"""

import time
from typing import Any, Callable, Optional
from .contracts import CircuitState


class CircuitBreakerOpenException(Exception):
    """Lanzada cuando el CircuitBreaker se encuentra en estado OPEN."""
    pass


class CircuitBreaker:
    """Implementación de la Máquina de Estados Closed -> Open -> HalfOpen."""

    def __init__(self, failure_threshold: int = 3, reset_timeout_seconds: float = 5.0):
        self._failure_threshold = failure_threshold
        self._reset_timeout = reset_timeout_seconds
        self._state = CircuitState.CLOSED
        self._failure_count = 0
        self._last_failure_time = 0.0

    @property
    def state(self) -> CircuitState:
        if self._state == CircuitState.OPEN:
            if time.time() - self._last_failure_time > self._reset_timeout:
                self._state = CircuitState.HALF_OPEN
        return self._state

    def execute(self, action: Callable[[], Any]) -> Any:
        current_st = self.state
        if current_st == CircuitState.OPEN:
            raise CircuitBreakerOpenException("CircuitBreaker en estado OPEN. Solicitud rechazada.")

        try:
            result = action()
            if self._state == CircuitState.HALF_OPEN:
                self._state = CircuitState.CLOSED
                self._failure_count = 0
            return result
        except Exception as e:
            self._failure_count += 1
            self._last_failure_time = time.time()
            if self._failure_count >= self._failure_threshold:
                self._state = CircuitState.OPEN
            raise e
