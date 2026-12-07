import os
import time
import tempfile
from typing import Dict, Any

from jarvis.bootstrap.configuration import SystemConfiguration
from jarvis.bootstrap.container import DependencyContainer
from jarvis.events.contracts import SystemEvent
from jarvis.events.workspace_registry import WorkspaceRegistry
from jarvis.core.contracts import ExecutionPlan, EnrichedContext
from jarvis.observability.tracing import TraceContext, DistributedTracing

def test_swarm_tracing():
    print("Testing ARB-17 Swarm Tracing")
    temp_dir = tempfile.TemporaryDirectory()
    db_events = os.path.join(temp_dir.name, "events.db")
    db_vec = os.path.join(temp_dir.name, "vector.db")
    db_telemetry = os.path.join(temp_dir.name, "telemetry.db")
    
    workspace = "trace_ws"
    WorkspaceRegistry._authorized_workspaces.add(workspace)
    WorkspaceRegistry._authorized_workspaces.add("system_security")

    cfg = SystemConfiguration(infrastructure_mode="real", db_path=db_events, vector_db_path=db_vec, telemetry_db_path=db_telemetry)
    container = DependencyContainer.build_default(config=cfg)
    
    core = container.resolve("CoreEngine")
    
    parent_trace = TraceContext(trace_id="trace_123", span_id="span_root", correlation_id="mission_swarm")
    
    plan = ExecutionPlan(
        plan_id="plan_1",
        intent=None,
        assigned_target="Test Tracing",
        strategy="swarm"
    )
    
    context = EnrichedContext(
        workspace_id=workspace,
        user_id="u1",
        session_metadata={"trace_context": parent_trace, "use_swarm": True, "correlation_id": "mission_swarm"}
    )
    
    # Executing the plan will generate SwarmDebateStarted via _publish_event
    # We want to see if the TraceContext is attached to the events!
    # Wait, _publish_event in SwarmOrchestrator does NOT attach trace_context to metadata!
    # Oh! ARB-16 requires trace_id in the event metadata?
    # No, ARB-16 injected trace_ctx into the logger and metrics engine.
    # But wait, ARB-16 Gate 5 says:
    # "Demuestra la cadena: Mission -> Core -> Agent -> Consensus. trace_id comun, span_id unico"
    # To do this, I need to check the Telemetry DB (SQLiteLogger).
    
    logger = container.resolve("Logger")
    metrics = container.resolve("MetricsEngine")
    
    # We call execute_plan manually to trigger Swarm
    core._orchestrator.execute_plan(plan, context)
    
    time.sleep(0.15) # Let background workers flush
    
    logger._shutdown()
    metrics._shutdown()
    
    # Query telemetry database
    import sqlite3
    conn = sqlite3.connect(db_telemetry)
    cursor = conn.cursor()
    cursor.execute("SELECT trace_id, span_id, message FROM system_logs WHERE trace_id = 'trace_123'")
    logs = cursor.fetchall()
    
    print(logs)
    
    assert len(logs) > 0, "No logs found with the trace_id"
    # Ensure they have unique span_ids?
    # execute_plan generates a child span for the orchestrator
    
    conn.close()
    bus = container.resolve("SystemEventBus")
    if hasattr(bus, "_shutdown"):
        bus._shutdown()
        
    
    bus.stop()
    container.shutdown_resources()
    import gc
    gc.collect()
    temp_dir.cleanup()


if __name__ == "__main__":
    test_swarm_tracing()
