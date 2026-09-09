"""
Contratos Inmutables de Observabilidad Enterprise (codigo/observability/).
Fase III — Programa B.
"""

from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Any, Dict, List, Optional


class LogLevel(Enum):
    TRACE = 10
    DEBUG = 20
    INFO = 30
    WARNING = 40
    ERROR = 50
    CRITICAL = 60


@dataclass(frozen=True)
class TraceContext:
    """Contexto de trazabilidad distribuida (OpenTelemetry compatible)."""
    trace_id: str
    span_id: str
    correlation_id: str


@dataclass(frozen=True)
class MetricEntry:
    """Métrica inmutable de rendimiento o uso de recursos."""
    metric_name: str
    value: float
    unit: str
    tags: Dict[str, str] = field(default_factory=dict)
    timestamp: float = 0.0


@dataclass(frozen=True)
class LogEntry:
    """Registro inmutable de log estructurado."""
    level: LogLevel
    message: str
    trace_context: Optional[TraceContext] = None
    extra: Dict[str, Any] = field(default_factory=dict)
    timestamp: float = 0.0


@dataclass(frozen=True)
class Alert:
    """Alerta emitida por el AlertManager."""
    alert_id: str
    severity: str  # e.g. "WARNING", "CRITICAL"
    component: str
    reason: str
    timestamp: float = 0.0
