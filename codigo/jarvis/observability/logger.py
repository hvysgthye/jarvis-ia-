"""
Logger Enterprise Estructurado (EnterpriseLogger).
Fase III — Programa B.
"""

import atexit
import json
import os
import queue
import re
import sqlite3
import sys
import threading
import time
from collections import deque
from typing import Any, Dict, List, Optional
from .contracts import LogEntry, LogLevel, TraceContext

_SECRET_PATTERNS = (
    (re.compile(r"(Bearer\s+)[A-Za-z0-9\-_\.=]+", re.IGNORECASE), r"\1[REDACTED]"),
    (re.compile(r"AIza[0-9A-Za-z\-_]{10,}"), "[REDACTED_GOOGLE_KEY]"),
    (re.compile(r"AQ\.[0-9A-Za-z._\-]{10,}"), "[REDACTED_GOOGLE_KEY]"),
    (
        re.compile(
            r"((?:GEMINI_API_KEY|JARVIS_API_TOKEN|API_KEY|SECRET_KEY|SECRET|PASSWORD|TOKEN)\s*[:=]\s*)['\"]?[^\s,;'\"]+['\"]?",
            re.IGNORECASE,
        ),
        r"\1[REDACTED]",
    ),
)
_SENSITIVE_EXTRA_KEYS = frozenset(
    {"api_key", "apikey", "token", "access_token", "refresh_token", "password", "secret", "authorization", "gemini_api_key"}
)


def redact_secrets(text: Any) -> Any:
    """Enmascara credenciales y tokens antes de registrar en memoria, stdout o SQLite."""
    if not isinstance(text, str):
        return text
    redacted = text
    for pattern, replacement in _SECRET_PATTERNS:
        redacted = pattern.sub(replacement, redacted)
    return redacted


def redact_extra(extra: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not extra:
        return {}
    clean: Dict[str, Any] = {}
    for key, val in extra.items():
        if str(key).lower() in _SENSITIVE_EXTRA_KEYS:
            clean[key] = "[REDACTED]"
        elif isinstance(val, dict):
            clean[key] = redact_extra(val)
        elif isinstance(val, str):
            clean[key] = redact_secrets(val)
        else:
            clean[key] = val
    return clean


class EnterpriseLogger:
    """Logger de nivel Enterprise con niveles TRACE, DEBUG, INFO, WARNING, ERROR, CRITICAL."""

    def __init__(self, min_level: LogLevel = LogLevel.INFO, max_entries: int = 1000):
        self._min_level = min_level
        self._max_entries = max_entries
        self._logs: deque = deque(maxlen=max_entries)
        self._lock = threading.Lock()

    @property
    def max_entries(self) -> int:
        return self._max_entries

    def log(self, level: LogLevel, message: str, trace_ctx: Optional[TraceContext] = None, extra: Dict[str, Any] = None) -> None:
        if level.value < self._min_level.value:
            return

        safe_message = redact_secrets(message)
        safe_extra = redact_extra(extra)
        entry = LogEntry(
            level=level,
            message=safe_message,
            trace_context=trace_ctx,
            extra=safe_extra,
            timestamp=time.time()
        )
        with self._lock:
            self._logs.append(entry)
        if os.environ.get("JARVIS_LOG_JSON", "").strip().lower() in ("1", "true", "yes"):
            payload = {
                "timestamp": entry.timestamp,
                "level": level.name,
                "message": safe_message,
                "trace_id": trace_ctx.trace_id if trace_ctx else None,
                "span_id": trace_ctx.span_id if trace_ctx else None,
                "correlation_id": trace_ctx.correlation_id if trace_ctx else None,
                "extra": safe_extra,
            }
            sys.stdout.write(json.dumps(payload, default=str) + "\n")

    def info(self, message: str, trace_ctx: Optional[TraceContext] = None) -> None:
        self.log(LogLevel.INFO, message, trace_ctx)

    def warning(self, message: str, trace_ctx: Optional[TraceContext] = None) -> None:
        self.log(LogLevel.WARNING, message, trace_ctx)

    def error(self, message: str, trace_ctx: Optional[TraceContext] = None) -> None:
        self.log(LogLevel.ERROR, message, trace_ctx)

    def get_logs(self) -> List[LogEntry]:
        with self._lock:
            return list(self._logs)


class SQLiteLogger(EnterpriseLogger):
    """Logger respaldado por SQLite con cola asincrona para no bloquear el hilo principal (Gate 4)."""

    def __init__(
        self,
        db_path: str,
        min_level: LogLevel = LogLevel.INFO,
        max_entries: int = 1000,
        max_queue_size: int = 5000,
        max_db_rows: int = 50000,
    ):
        super().__init__(min_level, max_entries=max_entries)
        self.db_path = db_path
        self._max_queue_size = max_queue_size
        self._max_db_rows = max_db_rows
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
        conn = sqlite3.connect(self.db_path, isolation_level=None, timeout=5.0)
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA busy_timeout = 5000")
            conn.execute("PRAGMA synchronous = NORMAL")
            while not self._stop_event.is_set() or not self._queue.empty():
                try:
                    item = self._queue.get(timeout=0.05)
                except queue.Empty:
                    continue
                if item is None:
                    self._queue.task_done()
                    continue
                try:
                    conn.execute(
                        "INSERT INTO system_logs (level, message, trace_id, span_id, correlation_id, extra, timestamp) VALUES (?, ?, ?, ?, ?, ?, ?)",
                        item
                    )
                    if self._max_db_rows > 0:
                        conn.execute(
                            "DELETE FROM system_logs WHERE id <= (SELECT id FROM system_logs ORDER BY id DESC LIMIT 1 OFFSET ?)",
                            (self._max_db_rows,)
                        )
                except Exception as exc:  # noqa: BLE001
                    sys.stderr.write(f"[SQLiteLogger] worker INSERT failed, item dropped: {exc!r}\n")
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

    def log(self, level: LogLevel, message: str, trace_ctx: Optional[TraceContext] = None, extra: Dict[str, Any] = None) -> None:
        if level.value < self._min_level.value:
            return

        safe_message = redact_secrets(message)
        safe_extra = redact_extra(extra)
        super().log(level, safe_message, trace_ctx, safe_extra)

        trace_id = trace_ctx.trace_id if trace_ctx else None
        span_id = trace_ctx.span_id if trace_ctx else None
        corr_id = trace_ctx.correlation_id if trace_ctx else None

        # Enqueue de forma asincrona y no bloqueante; si esta llena descarta el mas antiguo
        item = (level.name, safe_message, trace_id, span_id, corr_id, json.dumps(safe_extra, default=str), time.time())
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

    def get_logs_by_trace(self, trace_id: str) -> List[LogEntry]:
        self._queue.join() # Flush events for accurate reading
        conn = sqlite3.connect(self.db_path)
        try:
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
        finally:
            conn.close()
