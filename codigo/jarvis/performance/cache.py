"""
Sistema de Caché LRU con TTL (ToolCache / MemoryCache).
Fase III — Programa F.
"""

import time
from collections import OrderedDict
from typing import Any, Dict, Optional


class ToolCache:
    """Caché LRU con expiración TTL para herramientas y consultas de memoria."""

    def __init__(self, capacity: int = 100, ttl_seconds: float = 60.0):
        self._capacity = capacity
        self._ttl = ttl_seconds
        self._cache: OrderedDict = OrderedDict()  # key -> (value, expire_time)
        self._hits = 0
        self._misses = 0

    def get(self, key: str) -> Optional[Any]:
        if key not in self._cache:
            self._misses += 1
            return None

        val, expire_time = self._cache[key]
        if time.time() > expire_time:
            del self._cache[key]
            self._misses += 1
            return None

        self._cache.move_to_end(key)
        self._hits += 1
        return val

    def put(self, key: str, value: Any) -> None:
        if key in self._cache:
            self._cache.move_to_end(key)
        self._cache[key] = (value, time.time() + self._ttl)
        if len(self._cache) > self._capacity:
            self._cache.popitem(last=False)

    @property
    def hit_ratio(self) -> float:
        total = self._hits + self._misses
        return self._hits / total if total > 0 else 0.0
