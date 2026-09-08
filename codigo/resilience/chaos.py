"""
Inyección de Fallos Controlados (ChaosTestingEngine).
Fase III — Programa E.
"""

from typing import Dict, Optional


class ChaosInjectionException(Exception):
    """Excepción inyectada por el simulador de caos para pruebas de tolerancia a fallos."""
    pass


class ChaosTestingEngine:
    """Motor de inyección de fallos simulados (caos)."""

    def __init__(self, enabled: bool = False):
        self._enabled = enabled
        self._injections: Dict[str, str] = {}  # target_component -> failure_type

    def enable_chaos(self) -> None:
        self._enabled = True

    def disable_chaos(self) -> None:
        self._enabled = False

    def inject_failure(self, component: str, failure_type: str = "TIMEOUT") -> None:
        self._injections[component] = failure_type

    def evaluate_chaos(self, component: str) -> None:
        if not self._enabled:
            return
        failure = self._injections.get(component)
        if failure:
            raise ChaosInjectionException(f"Caos inyectado en '{component}': {failure}")
