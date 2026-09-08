"""
Contratos y Estructuras de Datos del Runtime Operacional de JARVIS AI.

Responsabilidades:
- Definir los enums de estado de salud (HealthStatus) y estado de runtime (RuntimeState).
- Definir las dataclasses inmutables de auditoría operacional (ComponentHealth, RuntimeReport).

Dependencias Permitidas:
- dataclasses, enum y typing nativos de Python.
"""

from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Any, Dict, List, Optional


class HealthStatus(Enum):
    HEALTHY = "HEALTHY"
    DEGRADED = "DEGRADED"
    UNHEALTHY = "UNHEALTHY"


class RuntimeState(Enum):
    CREATED = auto()
    BOOTSTRAPPING = auto()
    INITIALIZING = auto()
    READY = auto()
    RUNNING = auto()
    DEGRADED = auto()
    RECOVERING = auto()
    SHUTTING_DOWN = auto()
    STOPPED = auto()
    FAILED = auto()


@dataclass(frozen=True)
class ComponentHealth:
    """Informe de salud individual emitido por un subsistema."""
    component_id: str
    status: HealthStatus
    details: Dict[str, Any] = field(default_factory=dict)
    timestamp: float = field(default=0.0)


@dataclass(frozen=True)
class RuntimeReport:
    """Reporte de observabilidad inmutable emitido por el RuntimeEngine."""
    runtime_id: str
    global_status: str
    uptime_seconds: float
    active_components_count: int
    degraded_components: List[str] = field(default_factory=list)
    restarts_history_count: int = 0
    critical_errors_count: int = 0
    health_map: Dict[str, ComponentHealth] = field(default_factory=dict)
    timestamp: float = field(default=0.0)
