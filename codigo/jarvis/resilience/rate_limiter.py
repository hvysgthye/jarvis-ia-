"""
Limitador de Tasa (RateLimiter) thread-safe y acotado en memoria para Adapters, Tools y Gateway.
Fase III — Programa E + Hardening Fase B (TASK-B4).
"""

from collections import OrderedDict
import threading
import time
from typing import List


class RateLimiterExceededException(Exception):
    """Lanzada cuando se excede la tasa máxima de llamadas."""

    pass


class RateLimiter:
    """RateLimiter thread-safe basado en ventana deslizante de tiempo con límite de claves LRU."""

    def __init__(
        self,
        max_calls_per_window: int = 10,
        window_seconds: float = 1.0,
        max_keys: int = 10000,
    ):
        self._max_calls = max_calls_per_window
        self._window_seconds = window_seconds
        self._max_keys = max(1, int(max_keys))
        self._calls: "OrderedDict[str, List[float]]" = OrderedDict()
        self._lock = threading.Lock()

    def _evict_if_needed(self, now: float) -> None:
        if len(self._calls) < self._max_keys:
            return
        # 1. Purgar claves completamente expiradas
        expired_keys = [
            k
            for k, ts_list in self._calls.items()
            if not any(now - t <= self._window_seconds for t in ts_list)
        ]
        for k in expired_keys:
            self._calls.pop(k, None)

        # 2. Si aún excede max_keys, desalojar por orden LRU (más antiguas primero)
        while len(self._calls) >= self._max_keys:
            self._calls.popitem(last=False)

    def acquire(self, key: str = "default") -> None:
        now = time.time()
        with self._lock:
            if key in self._calls:
                active = [t for t in self._calls[key] if now - t <= self._window_seconds]
                self._calls[key] = active
                self._calls.move_to_end(key)
            else:
                self._evict_if_needed(now)
                active = []
                self._calls[key] = active

            if len(active) >= self._max_calls:
                raise RateLimiterExceededException(f"Tasa máxima de llamadas excedida para '{key}'.")

            active.append(now)
