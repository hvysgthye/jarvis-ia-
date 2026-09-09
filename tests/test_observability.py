"""
Pruebas Unitarias de Observabilidad Enterprise (codigo/observability/).
Fase III — Programa B.
"""

import sys
import unittest
from pathlib import Path

# Añadir directorio 'codigo' al path
codigo_path = Path(__file__).resolve().parent.parent / "codigo"
if str(codigo_path) not in sys.path:
    sys.path.insert(0, str(codigo_path))

from jarvis.observability import (
    AlertManager,
    DistributedTracing,
    EnterpriseLogger,
    LogLevel,
    MetricsEngine,
)


class TestEnterpriseObservability(unittest.TestCase):

    def test_01_metrics_engine_recording(self):
        metrics = MetricsEngine()
        metrics.record_metric("llm_latency_ms", 125.5, unit="ms", tags={"model": "gpt-4o"})

        retrieved = metrics.get_metrics_by_name("llm_latency_ms")
        self.assertEqual(len(retrieved), 1)
        self.assertEqual(retrieved[0].value, 125.5)

    def test_02_distributed_tracing(self):
        trace_ctx = DistributedTracing.create_trace_context(correlation_id="corr_test_123")
        self.assertTrue(trace_ctx.trace_id.startswith("trace_"))
        self.assertEqual(trace_ctx.correlation_id, "corr_test_123")

        child_span = DistributedTracing.create_child_span(trace_ctx)
        self.assertEqual(child_span.trace_id, trace_ctx.trace_id)
        self.assertNotEqual(child_span.span_id, trace_ctx.span_id)

    def test_03_enterprise_logger(self):
        logger = EnterpriseLogger(min_level=LogLevel.DEBUG)
        logger.info("Sistema iniciando en modo Enterprise")
        logger.warning("Memoria en uso elevado")

        logs = logger.get_logs()
        self.assertEqual(len(logs), 2)
        self.assertEqual(logs[0].level, LogLevel.INFO)

    def test_04_alert_manager(self):
        alert_mgr = AlertManager()
        alert = alert_mgr.raise_alert("CRITICAL", "MemoryEngine", "Timeout en consulta de contexto")

        self.assertEqual(len(alert_mgr.get_alerts()), 1)
        self.assertEqual(alert.component, "MemoryEngine")

    def test_05_log_level_filtering(self):
        logger = EnterpriseLogger(min_level=LogLevel.WARNING)
        logger.info("Este log debe ser ignorado")
        logger.error("Este log debe guardarse")

        logs = logger.get_logs()
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0].level, LogLevel.ERROR)

    def test_06_metrics_all(self):
        metrics = MetricsEngine()
        metrics.record_metric("m1", 10.0)
        metrics.record_metric("m2", 20.0)
        self.assertEqual(len(metrics.get_all_metrics()), 2)


if __name__ == "__main__":
    unittest.main()
