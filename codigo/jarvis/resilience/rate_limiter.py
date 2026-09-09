"""
Limitador de Tasa (RateLimiter) para Adapters, Tools y Gateway.
Fase III — Programa E.
"""

import time
from typing import Dict


class RateLimiterExceededException(Exception):
    """Lanzada cuando se excede la tasa máxima de llamadas."""
    pass


class RateLimiter:
    """RateLimiter basado en ventana deslizante de tiempo."""

    def __init__(self, max_calls_per_window: int = 10, window_seconds: float = 1.0):
        self._max_calls = max_calls_per_window
        self._window_seconds = window_seconds
        self._calls: Dict[str, list] = {}  # key -> list of timestamps

    def acquire(self, key: str = "default") -> None:
        now = time.time()
        if key not in self._calls:
            self._calls[key] = []

        # Limpiar llamadas fuera de la ventana activa
        self._calls[key] = [t for t in self._calls[key] if now - t <= self._window_seconds]

        if len(self._calls[key]) >= self._max_calls:
            raise RateLimiterExceededException(f"Tasa máxima de llamadas excedida para '{key}'.")

        self._calls[key].append(now)
