"""
Protocolo e Auditores de Salud (Health Checks) para JARVIS AI.

Responsabilidades:
- Definir la interfaz abstracta HealthCheckable.
- Proveer auditores de salud para Gateway, Core, Memory, Agents.

Dependencias Permitidas:
- abc, typing y time.
- .contracts (ComponentHealth, HealthStatus).
"""

import time
from abc import ABC, abstractmethod
from typing import Any, Dict, Optional
from .contracts import ComponentHealth, HealthStatus


class HealthCheckable(ABC):
    """Interfaz abstracta que debe implementar cualquier subsistema auditable."""

    @property
    @abstractmethod
    def component_id(self) -> str:
        pass

    @abstractmethod
    def check_health(self) -> ComponentHealth:
        """Ejecuta una inspección de salud e informa el ComponentHealth."""
        pass


class GenericComponentHealthChecker(HealthCheckable):
    """Auditor genérico de salud para componentes integrados."""

    def __init__(self, component_id: str, target_object: Any):
        self._component_id = component_id
        self._target_object = target_object

    @property
    def component_id(self) -> str:
        return self._component_id

    def check_health(self) -> ComponentHealth:
        timestamp_now = time.time()
        checker = getattr(self._target_object, "check_health", None)
        if self._target_object is not self and callable(checker):
            try:
                delegated = checker()
                if isinstance(delegated, ComponentHealth):
                    return delegated
            except Exception as exc:  # noqa: BLE001
                return ComponentHealth(
                    component_id=self._component_id,
                    status=HealthStatus.UNHEALTHY,
                    details={"error": str(exc), "check_mode": "delegated"},
                    timestamp=timestamp_now,
                )

        if hasattr(self._target_object, "state"):
            state_val = str(getattr(self._target_object, "state"))
            upper = state_val.upper()
            if any(tok in upper for tok in ("READY", "RUNNING", "IDLE")):
                status = HealthStatus.HEALTHY
            elif any(tok in upper for tok in ("FAILED", "ERROR", "SHUTDOWN", "STOPPED")):
                status = HealthStatus.UNHEALTHY
            else:
                status = HealthStatus.DEGRADED
            return ComponentHealth(
                component_id=self._component_id,
                status=status,
                details={"state": state_val, "check_mode": "in_process_state"},
                timestamp=timestamp_now,
            )

        if hasattr(self._target_object, "is_running"):
            running = bool(getattr(self._target_object, "is_running"))
            return ComponentHealth(
                component_id=self._component_id,
                status=HealthStatus.HEALTHY if running else HealthStatus.UNHEALTHY,
                details={"is_running": running, "check_mode": "in_process_flag"},
                timestamp=timestamp_now,
            )

        return ComponentHealth(
            component_id=self._component_id,
            status=HealthStatus.HEALTHY,
            details={"checked_type": type(self._target_object).__name__, "check_mode": "instance_bound"},
            timestamp=timestamp_now,
        )
