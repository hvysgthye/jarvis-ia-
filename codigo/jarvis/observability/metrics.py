"""
Motor de Métricas (MetricsEngine) para JARVIS AI.
Fase III — Programa B.
"""

import time
import threading
from collections import deque
from typing import Dict, List, Optional
from .contracts import MetricEntry


class MetricsEngine:
    """Motor de recolección y agregación de métricas Enterprise con retención acotada (ARB-13 Fase E)."""

    def __init__(self, max_entries: int = 1000):
        self._max_entries = max_entries
        self._metrics: deque = deque(maxlen=max_entries)
        self._lock = threading.Lock()

    @property
    def max_entries(self) -> int:
        return self._max_entries

    def record_metric(self, name: str, value: float, unit: str = "ms", tags: Dict[str, str] = None) -> None:
        entry = MetricEntry(
            metric_name=name,
            value=value,
            unit=unit,
            tags=tags or {},
            timestamp=time.time()
        )
        with self._lock:
            self._metrics.append(entry)

    def get_metrics_by_name(self, name: str) -> List[MetricEntry]:
        with self._lock:
            return [m for m in self._metrics if m.metric_name == name]

    def get_all_metrics(self) -> List[MetricEntry]:
        with self._lock:
            return list(self._metrics)

