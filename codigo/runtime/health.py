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
        if hasattr(self._target_object, "state"):
            state_val = str(getattr(self._target_object, "state"))
            status = HealthStatus.HEALTHY if "READY" in state_val or "RUNNING" in state_val or "IDLE" in state_val else HealthStatus.DEGRADED
            return ComponentHealth(
                component_id=self._component_id,
                status=status,
                details={"state": state_val},
                timestamp=timestamp_now
            )

        return ComponentHealth(
            component_id=self._component_id,
            status=HealthStatus.HEALTHY,
            details={"active": True},
            timestamp=timestamp_now
        )
