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
