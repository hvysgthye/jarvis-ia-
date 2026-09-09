"""
Contratos Inmutables de Rendimiento Enterprise (codigo/performance/).
Fase III — Programa F.
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass(frozen=True)
class ScheduledTask:
    """Tarea programada con prioridad para el MissionScheduler."""
    task_id: str
    priority: int  # Mayor número = mayor prioridad
    payload: Dict[str, Any] = field(default_factory=dict)
    timestamp: float = 0.0


@dataclass(frozen=True)
class PerformanceReport:
    """Reporte de métricas de rendimiento del sistema."""
    report_id: str
    mission_throughput_per_sec: float
    average_latency_ms: float
    cache_hit_ratio: float
    cpu_usage_percent: float
    memory_usage_mb: float
    timestamp: float = 0.0
