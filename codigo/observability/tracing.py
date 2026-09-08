"""
Trazabilidad Distribuida (DistributedTracing) para JARVIS AI.
Fase III — Programa B.
"""

import uuid
from typing import Optional
from .contracts import TraceContext


class DistributedTracing:
    """Generador y propagador de contextos de trazabilidad distribuida."""

    @staticmethod
    def create_trace_context(correlation_id: Optional[str] = None) -> TraceContext:
        corr_id = correlation_id or f"corr_{uuid.uuid4().hex[:8]}"
        trace_id = f"trace_{uuid.uuid4().hex}"
        span_id = f"span_{uuid.uuid4().hex[:8]}"
        return TraceContext(trace_id=trace_id, span_id=span_id, correlation_id=corr_id)

    @staticmethod
    def create_child_span(parent_context: TraceContext) -> TraceContext:
        new_span_id = f"span_{uuid.uuid4().hex[:8]}"
        return TraceContext(
            trace_id=parent_context.trace_id,
            span_id=new_span_id,
            correlation_id=parent_context.correlation_id
        )
