"""
Motor de Métricas (MetricsEngine) para JARVIS AI.
Fase III — Programa B.
"""

import atexit
import json
import os
import queue
import sqlite3
import sys
import threading
import time
from collections import deque
from typing import Dict, List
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

    def export_prometheus(self) -> str:
        """Renderiza las métricas registradas en formato estándar Prometheus text exposition."""
        snapshot = self.get_all_metrics()
        latest_by_series: Dict[tuple, MetricEntry] = {}
        seen_names = set()
        for entry in snapshot:
            sanitized = "".join(
                ch if (ch.isalnum() or ch in ("_", ":")) else "_" for ch in str(entry.metric_name)
            )
            if not sanitized or sanitized[0].isdigit():
                sanitized = f"jarvis_{sanitized}"
            tag_items = tuple(sorted((str(k), str(v)) for k, v in (entry.tags or {}).items()))
            latest_by_series[(sanitized, tag_items)] = entry

        lines: List[str] = []
        for (prom_name, tag_items), entry in sorted(latest_by_series.items(), key=lambda item: item[0][0]):
            if prom_name not in seen_names:
                seen_names.add(prom_name)
                lines.append(f"# TYPE {prom_name} gauge")
            if tag_items:
                labels = ",".join(
                    f'{"".join(c if (c.isalnum() or c == "_") else "_" for c in k)}="{v.replace(chr(34), chr(92) + chr(34))}"'
                    for k, v in tag_items
                )
                lines.append(f"{prom_name}{{{labels}}} {float(entry.value)}")
            else:
                lines.append(f"{prom_name} {float(entry.value)}")
        return "\n".join(lines) + ("\n" if lines else "")


class SQLiteMetricsEngine(MetricsEngine):
    """Motor de metricas respaldado por SQLite asincrono."""

    def __init__(self, db_path: str, max_entries: int = 1000, max_queue_size: int = 5000):
        super().__init__(max_entries)
        self.db_path = db_path
        self._max_queue_size = max_queue_size
        self._dropped_count = 0
        self._queue = queue.Queue(maxsize=max_queue_size)
        self._stop_event = threading.Event()
        self._init_db()
        self._worker_thread = threading.Thread(target=self._worker_loop, daemon=True)
        self._worker_thread.start()
        atexit.register(self._shutdown)

    def _init_db(self):
        if self.db_path and self.db_path != ":memory:" and not str(self.db_path).startswith("file:"):
            parent = os.path.dirname(os.path.abspath(self.db_path))
            if parent:
                os.makedirs(parent, exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=5.0)
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA busy_timeout = 5000")
            conn.execute("PRAGMA synchronous = NORMAL")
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

    def _worker_loop(self):
        conn = sqlite3.connect(self.db_path, isolation_level=None, timeout=5.0)
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA busy_timeout = 5000")
            conn.execute("PRAGMA synchronous = NORMAL")
            while not self._stop_event.is_set() or not self._queue.empty():
                item = None
                try:
                    item = self._queue.get(timeout=0.05)
                except queue.Empty:
                    continue
                if item is None:
                    self._queue.task_done()
                    continue
                # task_done() must be called exactly once per successful get(),
                # regardless of whether the INSERT succeeds or fails (M3-A fix).
                try:
                    conn.execute(
                        "INSERT INTO system_metrics (metric_name, value, unit, tags, timestamp) VALUES (?, ?, ?, ?, ?)",
                        item
                    )
                except Exception as exc:  # noqa: BLE001
                    # sys.stderr avoids recursion through SQLiteLogger / SQLiteMetricsEngine.
                    sys.stderr.write(
                        f"[SQLiteMetricsEngine] worker INSERT failed, item dropped: {exc!r}\n"
                    )
                finally:
                    self._queue.task_done()
        finally:
            conn.close()

    def shutdown(self) -> None:
        self._stop_event.set()
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            pass
        if self._worker_thread.is_alive():
            self._worker_thread.join(timeout=2.0)
        try:
            atexit.unregister(self._shutdown)
        except (RuntimeError, ValueError):
            pass

    def close(self) -> None:
        self.shutdown()

    def _shutdown(self) -> None:
        self.shutdown()

    def record_metric(self, name: str, value: float, unit: str = "ms", tags: Dict[str, str] = None) -> None:
        super().record_metric(name, value, unit, tags)
        item = (name, value, unit, json.dumps(tags or {}), time.time())
        try:
            self._queue.put_nowait(item)
        except queue.Full:
            try:
                self._queue.get_nowait()
                self._queue.task_done()
                self._dropped_count += 1
            except queue.Empty:
                pass
            try:
                self._queue.put_nowait(item)
            except queue.Full:
                self._dropped_count += 1

    def get_metrics_by_name(self, name: str) -> List[MetricEntry]:
        self._queue.join()
        conn = sqlite3.connect(self.db_path)
        try:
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
        finally:
            conn.close()
