"""
Subpaquete de Observabilidad Enterprise (codigo/observability/).
Fase III — Programa B.
"""

from .contracts import LogLevel, TraceContext, MetricEntry, LogEntry, Alert
from .metrics import MetricsEngine, SQLiteMetricsEngine
from .tracing import DistributedTracing
from .logger import EnterpriseLogger, SQLiteLogger
from .alerts import AlertManager

__all__ = [
    "LogLevel",
    "TraceContext",
    "MetricEntry",
    "LogEntry",
    "Alert",
    "MetricsEngine",
    "SQLiteMetricsEngine",
    "DistributedTracing",
    "EnterpriseLogger",
    "SQLiteLogger",
    "AlertManager",
]
