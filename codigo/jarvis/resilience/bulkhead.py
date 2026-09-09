"""
Aislamiento de Recursos (Bulkhead Pattern).
Fase III — Programa E.
"""

from typing import Dict


class BulkheadFullException(Exception):
    """Lanzada cuando un Bulkhead alcanza su capacidad máxima de concurrencia."""
    pass


class Bulkhead:
    """Aislador de concurrencia para evitar fallos en cascada entre subsistemas."""

    def __init__(self, max_concurrent: int = 5):
        self._max_concurrent = max_concurrent
        self._current_active = 0

    def enter(self) -> None:
        if self._current_active >= self._max_concurrent:
            raise BulkheadFullException("Capacidad máxima de concurrencia en Bulkhead alcanzada.")
        self._current_active += 1

    def leave(self) -> None:
        if self._current_active > 0:
            self._current_active -= 1
