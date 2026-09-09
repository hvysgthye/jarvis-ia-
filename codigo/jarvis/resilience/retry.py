"""
Motor de Reintentos con Backoff Exponencial (RetryEngine).
Fase III — Programa E.
"""

import time
from typing import Any, Callable, Optional
from .contracts import RetryPolicy


class RetryEngine:
    """Ejecutor de reintentos resilientes con política de Backoff."""

    def __init__(self, policy: Optional[RetryPolicy] = None):
        self._policy = policy or RetryPolicy()

    def execute_with_retry(self, action: Callable[[], Any]) -> Any:
        delay = self._policy.initial_delay_seconds
        last_exception = None

        for attempt in range(1, self._policy.max_retries + 1):
            try:
                return action()
            except Exception as e:
                last_exception = e
                if attempt >= self._policy.max_retries:
                    break
                time.sleep(delay)
                if self._policy.exponential_backoff:
                    delay *= self._policy.backoff_factor

        raise last_exception
