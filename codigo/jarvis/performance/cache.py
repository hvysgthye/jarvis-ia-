"""
Sistema de Caché LRU con TTL thread-safe y aislamiento multi-tenant por workspace (ToolCache).
Fase III — Programa F + Hardening Fase C (TASK-C3).
"""

from collections import OrderedDict
import threading
import time
from typing import Any, Optional


class ToolCache:
    """Caché LRU thread-safe con expiración TTL y soporte de claves aisladas por workspace."""

    def __init__(self, capacity: int = 100, ttl_seconds: float = 60.0):
        self._capacity = max(1, int(capacity))
        self._ttl = ttl_seconds
        self._cache: OrderedDict = OrderedDict()  # key -> (value, expire_time)
        self._hits = 0
        self._misses = 0
        self._lock = threading.Lock()

    @staticmethod
    def _scoped_key(workspace_id: str, key: str) -> str:
        if not workspace_id or not isinstance(workspace_id, str) or not workspace_id.strip():
            raise ValueError("workspace_id debe ser un string no vacío para aislamiento de caché.")
        return f"ws:{workspace_id.strip()}::{key}"

    def get(self, key: str) -> Optional[Any]:
        with self._lock:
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
        with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key)
            self._cache[key] = (value, time.time() + self._ttl)
            if len(self._cache) > self._capacity:
                self._cache.popitem(last=False)

    def get_scoped(self, workspace_id: str, key: str) -> Optional[Any]:
        """Lee un valor de caché estrictamente aislado al workspace indicado."""
        return self.get(self._scoped_key(workspace_id, key))

    def put_scoped(self, workspace_id: str, key: str, value: Any) -> None:
        """Almacena un valor de caché estrictamente aislado al workspace indicado."""
        self.put(self._scoped_key(workspace_id, key), value)

    def invalidate_workspace(self, workspace_id: str) -> int:
        """Elimina todas las entradas pertenecientes al workspace indicado."""
        prefix = self._scoped_key(workspace_id, "")
        with self._lock:
            keys = [k for k in self._cache if isinstance(k, str) and k.startswith(prefix)]
            for k in keys:
                self._cache.pop(k, None)
            return len(keys)

    @property
    def hit_ratio(self) -> float:
        with self._lock:
            total = self._hits + self._misses
            return self._hits / total if total > 0 else 0.0
