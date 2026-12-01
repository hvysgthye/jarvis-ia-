"""
Logger Enterprise Estructurado (EnterpriseLogger).
Fase III — Programa B.
"""

import time
from typing import Any, Dict, List, Optional
from .contracts import LogEntry, LogLevel, TraceContext


class EnterpriseLogger:
    """Logger de nivel Enterprise con niveles TRACE, DEBUG, INFO, WARNING, ERROR, CRITICAL."""

    def __init__(self, min_level: LogLevel = LogLevel.INFO):
        self._min_level = min_level
        self._logs: List[LogEntry] = []

    def log(self, level: LogLevel, message: str, trace_ctx: Optional[TraceContext] = None, extra: Dict[str, Any] = None) -> None:
        if level.value < self._min_level.value:
            return

        entry = LogEntry(
            level=level,
            message=message,
            trace_context=trace_ctx,
            extra=extra or {},
            timestamp=time.time()
        )
        self._logs.append(entry)

    def info(self, message: str, trace_ctx: Optional[TraceContext] = None) -> None:
        self.log(LogLevel.INFO, message, trace_ctx)

    def warning(self, message: str, trace_ctx: Optional[TraceContext] = None) -> None:
        self.log(LogLevel.WARNING, message, trace_ctx)

    def error(self, message: str, trace_ctx: Optional[TraceContext] = None) -> None:
        self.log(LogLevel.ERROR, message, trace_ctx)

    def get_logs(self) -> List[LogEntry]:
        return self._logs.copy()


import sqlite3
import json
import threading
import queue
import sys
import atexit

class SQLiteLogger(EnterpriseLogger):
    """Logger respaldado por SQLite con cola asincrona para no bloquear el hilo principal (Gate 4)."""
    
    def __init__(self, db_path: str, min_level: LogLevel = LogLevel.INFO):
        super().__init__(min_level)
        self.db_path = db_path
        self._queue = queue.Queue()
        self._stop_event = threading.Event()
        self._init_db()
        self._worker_thread = threading.Thread(target=self._worker_loop, daemon=True)
        self._worker_thread.start()
        atexit.register(self._shutdown)

    def _init_db(self):
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS system_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    level TEXT NOT NULL,
                    message TEXT NOT NULL,
                    trace_id TEXT,
                    span_id TEXT,
                    correlation_id TEXT,
                    extra TEXT,
                    timestamp REAL NOT NULL
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_logs_trace ON system_logs(trace_id)")
            conn.commit()
        finally:
            conn.close()

    def _worker_loop(self):
        conn = sqlite3.connect(self.db_path, isolation_level=None)
        conn.execute("PRAGMA journal_mode=WAL")
        while not self._stop_event.is_set() or not self._queue.empty():
            try:
                # 100ms timeout
                item = self._queue.get(timeout=0.1)
            except queue.Empty:
                continue
            # task_done() debe llamarse exactamente una vez por cada get() exitoso,
            # incluso si falla INSERT, evitando deadlocks en get_logs_by_trace()/_queue.join().
            try:
                conn.execute(
                    "INSERT INTO system_logs (level, message, trace_id, span_id, correlation_id, extra, timestamp) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    item
                )
            except Exception as exc:  # noqa: BLE001
                sys.stderr.write(
                    f"[SQLiteLogger] worker INSERT failed, item dropped: {exc!r}\n"
                )
            finally:
                self._queue.task_done()
        conn.close()
        
    def _shutdown(self):
        self._stop_event.set()
        if self._worker_thread.is_alive():
            self._worker_thread.join(timeout=2.0)

    def log(self, level: LogLevel, message: str, trace_ctx: Optional[TraceContext] = None, extra: Dict[str, Any] = None) -> None:
        if level.value < self._min_level.value:
            return
        
        super().log(level, message, trace_ctx, extra)

        trace_id = trace_ctx.trace_id if trace_ctx else None
        span_id = trace_ctx.span_id if trace_ctx else None
        corr_id = trace_ctx.correlation_id if trace_ctx else None
        
        # Enqueue de forma asincrona para no bloquear I/O
        self._queue.put((level.name, message, trace_id, span_id, corr_id, json.dumps(extra or {}), time.time()))

    def get_logs_by_trace(self, trace_id: str) -> List[LogEntry]:
        self._queue.join() # Flush events for accurate reading
        conn = sqlite3.connect(self.db_path)
        cursor = conn.execute("SELECT * FROM system_logs WHERE trace_id = ? ORDER BY timestamp ASC", (trace_id,))
        results = []
        for row in cursor.fetchall():
            tc = TraceContext(trace_id=row[3], span_id=row[4], correlation_id=row[5]) if row[3] else None
            results.append(LogEntry(
                level=LogLevel[row[1]],
                message=row[2],
                trace_context=tc,
                extra=json.loads(row[6]),
                timestamp=row[7]
            ))
        conn.close()
        return results
