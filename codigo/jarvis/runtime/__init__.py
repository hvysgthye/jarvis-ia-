"""
Subpaquete Runtime Operacional Oficial de JARVIS AI.
"""

from typing import Optional
from .contracts import (
    HealthStatus,
    RuntimeState,
    ComponentHealth,
    RuntimeReport,
)
from .health import HealthCheckable, GenericComponentHealthChecker
from .supervisor import SystemSupervisor
from .engine import RuntimeEngine
from jarvis.bootstrap import SystemConfiguration, create_api_app
from jarvis.gateway.api import register_runtime_factory

# Registrar RuntimeEngine como gestor de ciclo de vida del Gateway sin introducir ciclos
register_runtime_factory(lambda container: RuntimeEngine(container=container))


def create_runtime_api_app(config: Optional[SystemConfiguration] = None):
    """Construye la app FastAPI gobernada por RuntimeEngine (TASK-C2)."""
    register_runtime_factory(lambda container: RuntimeEngine(container=container))
    return create_api_app(config=config)


__all__ = [
    "HealthStatus",
    "RuntimeState",
    "ComponentHealth",
    "RuntimeReport",
    "HealthCheckable",
    "GenericComponentHealthChecker",
    "SystemSupervisor",
    "RuntimeEngine",
    "create_runtime_api_app",
]
