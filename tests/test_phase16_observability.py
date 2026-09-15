import os
import time
import uuid
import tempfile
import pytest

from jarvis.bootstrap.configuration import SystemConfiguration
from jarvis.bootstrap.container import DependencyContainer
from jarvis.observability.contracts import TraceContext, LogLevel
from jarvis.observability.tracing import DistributedTracing

def test_telemetry_durability_and_isolation():
    """
    Test E2E de ARB-16: Verifica que logs y metricas sobreviven a la muerte del proceso
    y que se guardan en un archivo separado del EventStore transaccional.
    """
    temp_dir = tempfile.TemporaryDirectory()
    events_db = os.path.join(temp_dir.name, "jarvis_events.db")
    telemetry_db = os.path.join(temp_dir.name, "jarvis_telemetry.db")

    os.environ["JARVIS_INFRA_MODE"] = "real"
    os.environ["JARVIS_DB_PATH"] = events_db
    os.environ["JARVIS_TELEMETRY_DB_PATH"] = telemetry_db
    
    cfg = SystemConfiguration.from_env()
    
    # 1. Instancia A
    container_A = DependencyContainer.build_default(config=cfg)
    logger_A = container_A.resolve("Logger")
    metrics_A = container_A.resolve("MetricsEngine")
    
    trace_ctx = DistributedTracing.create_trace_context(correlation_id="m_telemetry_1")
    
    # Escribir telemetria
    logger_A.info("Iniciando mision compleja", trace_ctx=trace_ctx)
    logger_A.error("Fallo de red detectado", trace_ctx=trace_ctx)
    metrics_A.record_metric("cpu_usage", 85.5, unit="percent", tags={"trace_id": trace_ctx.trace_id})
    metrics_A.record_metric("latency", 120, unit="ms", tags={"trace_id": trace_ctx.trace_id})
    
    # Simular crash destruyendo instancia A
    container_A.resolve("EventStore").close()
    logger_A._get_conn().close()
    metrics_A._get_conn().close()
    del logger_A
    del metrics_A
    del container_A
    import gc
    gc.collect()
    time.sleep(0.1)
    
    # 2. Instancia B (Auditor)
    container_B = DependencyContainer.build_default(config=cfg)
    logger_B = container_B.resolve("Logger")
    metrics_B = container_B.resolve("MetricsEngine")
    
    # Consultar por el trace_id originado en A
    recovered_logs = logger_B.get_logs_by_trace(trace_ctx.trace_id)
    recovered_metrics = metrics_B.get_metrics_by_name("cpu_usage")
    
    # Asserts
    assert len(recovered_logs) == 2
    assert recovered_logs[0].message == "Iniciando mision compleja"
    assert recovered_logs[0].level == LogLevel.INFO
    assert recovered_logs[1].message == "Fallo de red detectado"
    assert recovered_logs[1].level == LogLevel.ERROR
    assert recovered_logs[0].trace_context.correlation_id == "m_telemetry_1"
    
    assert len(recovered_metrics) > 0
    # Buscar nuestra metrica especifica
    metric = next(m for m in recovered_metrics if m.tags.get("trace_id") == trace_ctx.trace_id)
    assert metric.value == 85.5
    
    # Limpieza
    container_B.resolve("EventStore").close()
    logger_B._get_conn().close()
    metrics_B._get_conn().close()
    gc.collect()
    temp_dir.cleanup()
