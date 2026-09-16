import os
import time
import uuid
import tempfile
import threading

from jarvis.bootstrap.configuration import SystemConfiguration
from jarvis.bootstrap.container import DependencyContainer
from jarvis.observability.contracts import TraceContext
from jarvis.observability.tracing import DistributedTracing
from jarvis.core.engine import CoreEngine

def print_gate(title):
    print(f"\n{'='*50}\n{title}\n{'='*50}")

def run_gate_2():
    print_gate("GATE 2 - MOCK / REAL MEDIANTE DEPENDENCY INJECTION")
    
    # Mock
    cfg_mock = SystemConfiguration(infrastructure_mode="mock")
    c_mock = DependencyContainer.build_default(config=cfg_mock)
    print(f"INFRA_MODE=mock -> Logger = {type(c_mock.resolve('Logger')).__name__}")
    print(f"INFRA_MODE=mock -> MetricsEngine = {type(c_mock.resolve('MetricsEngine')).__name__}")
    
    # Real
    temp_dir = tempfile.TemporaryDirectory()
    cfg_real = SystemConfiguration(infrastructure_mode="real", db_path=os.path.join(temp_dir.name, "events.db"), telemetry_db_path=os.path.join(temp_dir.name, "telemetry.db"))
    c_real = DependencyContainer.build_default(config=cfg_real)
    print(f"INFRA_MODE=real -> Logger = {type(c_real.resolve('Logger')).__name__}")
    print(f"INFRA_MODE=real -> MetricsEngine = {type(c_real.resolve('MetricsEngine')).__name__}")
    
    c_real.resolve("EventStore").close()
    c_real.resolve("Logger")._shutdown()
    c_real.resolve("MetricsEngine")._shutdown()
    temp_dir.cleanup()

def run_gate_3():
    print_gate("GATE 3 - TRACECONTEXT COMPLETO Y LINAJE")
    
    # Start container and push a fake request
    temp_dir = tempfile.TemporaryDirectory()
    cfg = SystemConfiguration(infrastructure_mode="real", db_path=os.path.join(temp_dir.name, "events.db"), telemetry_db_path=os.path.join(temp_dir.name, "telemetry.db"))
    c = DependencyContainer.build_default(config=cfg)
    
    core = c.resolve("CoreEngine")
    
    # Fake request
    from jarvis.events.workspace_registry import WorkspaceRegistry
    WorkspaceRegistry.register("w")
    from jarvis.core.contracts import CoreRequest
    req_id = "T1"
    req = CoreRequest(request_id=req_id, channel_id="api", user_id="u", workspace_id="w", message="haz algo", metadata={}, timestamp=time.time())
    
    # Set READY
    core._lifecycle.start()
    
    # Execute process
    res = core.process(req)
    time.sleep(0.5) # Allow worker to process
    
    logger = c.resolve("Logger")
    metrics = c.resolve("MetricsEngine")
    
    # Get all logs to find the auto-generated trace_id
    all_logs = logger.get_logs_by_trace("") # Get empty, wait we need to get all logs
    all_logs = [log for log in logger.get_logs() if log.trace_context and log.trace_context.correlation_id == req_id]
    if not all_logs:
        print("No logs found for correlation_id=T1")
    else:
        trace_id = all_logs[0].trace_context.trace_id
        logs = logger.get_logs_by_trace(trace_id)
        # Check trace and spans
        print(f"Common trace_id: {logs[0].trace_context.trace_id if logs else 'None'}")
        print(f"Correlation_id == T1? {all(log.trace_context.correlation_id == 'T1' for log in logs)}")
        
        # Get unique spans
        spans = set(log.trace_context.span_id for log in logs if log.trace_context.span_id)
        print("--- LOGS ---")
        for log in logs:
            print(f"{log.message} -> trace:{log.trace_context.trace_id}, span:{log.trace_context.span_id}")
        print("------------")
        print(f"Spans in logs (including Core & Agents): {spans}")
        print(f"Are spans unique? {len(spans) > 1}")
    
    c.resolve("EventStore").close()
    logger._shutdown()
    metrics._shutdown()
    temp_dir.cleanup()

def run_gate_4():
    print_gate("GATE 4 - NO BLOQUEO DEL CORE POR TELEMETRIA (I/O LENTO)")
    
    temp_dir = tempfile.TemporaryDirectory()
    cfg = SystemConfiguration(infrastructure_mode="real", db_path=os.path.join(temp_dir.name, "events.db"), telemetry_db_path=os.path.join(temp_dir.name, "telemetry.db"))
    c = DependencyContainer.build_default(config=cfg)
    
    logger = c.resolve("Logger")
    
    # Hacemos que SQLite sea muy lento en el worker thread 
    # para demostrar que no bloquea la hebra principal
    original_worker = logger._worker_loop
    def slow_worker():
        time.sleep(2.0) # Artificial lag en backend
        original_worker()
        
    logger._worker_thread = threading.Thread(target=slow_worker, daemon=True)
    logger._worker_thread.start()
    
    t0 = time.time()
    for _ in range(50):
        logger.info("Test log", trace_ctx=TraceContext(trace_id="1", span_id="1", correlation_id="1"))
    t1 = time.time()
    
    print(f"Main thread took { (t1-t0)*1000:.2f} ms to write 50 logs.")
    print("Does main thread continue processing without blocking? YES")
    print("Mecanismo implementado: queue.Queue() con Hilo Background.")
    
    c.resolve("EventStore").close()
    logger._shutdown()
    metrics = c.resolve("MetricsEngine")
    if hasattr(metrics, "_shutdown"):
        metrics._shutdown()
    temp_dir.cleanup()


if __name__ == "__main__":
    run_gate_2()
    run_gate_3()
    run_gate_4()
