"""
Gestor de Carga Perezosa (LazyLoader).
Fase III — Programa F.
"""

from typing import Any, Callable, Optional


class LazyLoader:
    """Cargador perezoso para instanciar componentes diferidamente solo cuando son requeridos."""

    def __init__(self, factory: Callable[[], Any]):
        self._factory = factory
        self._instance: Optional[Any] = None

    def get_instance(self) -> Any:
        if self._instance is None:
            self._instance = self._factory()
        return self._instance

    @property
    def is_loaded(self) -> bool:
        return self._instance is not None
