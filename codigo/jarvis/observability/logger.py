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

class SQLiteLogger(EnterpriseLogger):
    """Logger respaldado por SQLite para observabilidad duradera."""
    
    def __init__(self, db_path: str, min_level: LogLevel = LogLevel.INFO):
        super().__init__(min_level)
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

    def log(self, level: LogLevel, message: str, trace_ctx: Optional[TraceContext] = None, extra: Dict[str, Any] = None) -> None:
        if level.value < self._min_level.value:
            return
        
        # Guardar en memoria (opcional, para compatibilidad de tests)
        super().log(level, message, trace_ctx, extra)

        trace_id = trace_ctx.trace_id if trace_ctx else None
        span_id = trace_ctx.span_id if trace_ctx else None
        corr_id = trace_ctx.correlation_id if trace_ctx else None
        
        conn = self._get_conn()
        conn.execute(
            "INSERT INTO system_logs (level, message, trace_id, span_id, correlation_id, extra, timestamp) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (level.name, message, trace_id, span_id, corr_id, json.dumps(extra or {}), time.time())
        )

    def get_logs_by_trace(self, trace_id: str) -> List[LogEntry]:
        conn = self._get_conn()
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
        return results
