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

import sqlite3
import json

class SQLiteMetricsEngine(MetricsEngine):
    """Motor de metricas respaldado por SQLite para observabilidad duradera."""

    def __init__(self, db_path: str, max_entries: int = 1000):
        super().__init__(max_entries)
        self.db_path = db_path
        self._local = threading.local()
        self._init_db()

    def _get_conn(self) -> sqlite3.Connection:
        if not hasattr(self._local, "conn"):
            self._local.conn = sqlite3.connect(self.db_path, isolation_level=None)
            self._local.conn.execute("PRAGMA journal_mode=WAL")
        return self._local.conn

    def _init_db(self):
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS system_metrics (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    metric_name TEXT NOT NULL,
                    value REAL NOT NULL,
                    unit TEXT NOT NULL,
                    tags TEXT,
                    timestamp REAL NOT NULL
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_metrics_name ON system_metrics(metric_name)")
            conn.commit()
        finally:
            conn.close()

    def record_metric(self, name: str, value: float, unit: str = "ms", tags: Dict[str, str] = None) -> None:
        super().record_metric(name, value, unit, tags)
        conn = self._get_conn()
        conn.execute(
            "INSERT INTO system_metrics (metric_name, value, unit, tags, timestamp) VALUES (?, ?, ?, ?, ?)",
            (name, value, unit, json.dumps(tags or {}), time.time())
        )

    def get_metrics_by_name(self, name: str) -> List[MetricEntry]:
        conn = self._get_conn()
        cursor = conn.execute("SELECT * FROM system_metrics WHERE metric_name = ? ORDER BY timestamp ASC", (name,))
        results = []
        for row in cursor.fetchall():
            results.append(MetricEntry(
                metric_name=row[1],
                value=row[2],
                unit=row[3],
                tags=json.loads(row[4]),
                timestamp=row[5]
            ))
        return results

