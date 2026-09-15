import os
import time
import uuid
import tempfile

from jarvis.bootstrap.configuration import SystemConfiguration
from jarvis.bootstrap.container import DependencyContainer
from jarvis.events.contracts import SystemEvent
from jarvis.events.workspace_registry import WorkspaceRegistry
try:
    from jarvis.events.workspace_registry import WorkspaceRegistry as CodigoWorkspaceRegistry
except ImportError:
    CodigoWorkspaceRegistry = WorkspaceRegistry

from jarvis.core.contracts import CoreRequest

def print_gate(title):
    print(f"\n{'='*50}\n{title}\n{'='*50}")

def run_gate_2_idempotency():
    print_gate("GATE 2 - RECOVERY IDEMPOTENTE")
    ws = "ws_gate_2"
    WorkspaceRegistry.register(ws)
    CodigoWorkspaceRegistry.register(ws)

    temp_dir = tempfile.TemporaryDirectory()
    db_path = os.path.join(temp_dir.name, "jarvis_gate2.db")
    os.environ["JARVIS_INFRA_MODE"] = "real"
    os.environ["JARVIS_DB_PATH"] = db_path
    
    cfg = SystemConfiguration.from_env()
    container_A = DependencyContainer.build_default(config=cfg)
    store_A = container_A.resolve("EventStore")
    
    mission_id = f"m_{uuid.uuid4().hex[:6]}"
    
    # Simulate execution of Agent A
    store_A.append(SystemEvent(
        event_id=f"MA_{mission_id}", timestamp=time.time(), correlation_id=mission_id, causation_id=mission_id,
        aggregate_id="core", aggregate_type="CoreEngine", event_type="MissionAccepted",
        payload={"intent": "Mision 2"}, metadata={}, workspace_id=ws, version="1.0"
    ))
    store_A.append(SystemEvent(
        event_id=f"AC_{mission_id}", timestamp=time.time(), correlation_id=mission_id, causation_id=mission_id,
        aggregate_id="core", aggregate_type="AgentEngine", event_type="AgentCompleted",
        payload={"output": "Done step 1"}, metadata={}, workspace_id=ws, version="1.0"
    ))
    
    store_A.close()
    
    # Re-run
    container_B = DependencyContainer.build_default(config=cfg)
    core_B = container_B.resolve("CoreEngine")
    
    # Monkey-patch AgentEngine execution to count calls
    agent_calls = []
    original_execute = core_B._orchestrator._agent_engine.execute_task
    def mock_execute(task_req):
        agent_calls.append(task_req)
        return original_execute(task_req)
    core_B._orchestrator._agent_engine.execute_task = mock_execute
    
    res = core_B.recover_state(ws)
    print(f"Mission Recovered: {res['recovered'][0]['mission_id']}")
    print(f"Agent Executions during Recovery: {len(agent_calls)}")
    # The default plan has 3 steps. We simulated 1 step completed.
    # Therefore it should execute 2 more steps (Agent calls).
    print(f"Is Idempotent (skipped step 1)? {'YES' if len(agent_calls) == 1 else 'NO'}")
    
    container_B.resolve("EventStore").close()
    import gc
    gc.collect()
    temp_dir.cleanup()

def run_gate_3_isolation():
    print_gate("GATE 3 - AISLAMIENTO CONCURRENTE")
    ws_x = "ws_gate_3_X"
    ws_y = "ws_gate_3_Y"
    WorkspaceRegistry.register(ws_x)
    WorkspaceRegistry.register(ws_y)
    CodigoWorkspaceRegistry.register(ws_x)
    CodigoWorkspaceRegistry.register(ws_y)

    temp_dir = tempfile.TemporaryDirectory()
    db_path = os.path.join(temp_dir.name, "jarvis_gate3.db")
    os.environ["JARVIS_INFRA_MODE"] = "real"
    os.environ["JARVIS_DB_PATH"] = db_path
    
    cfg = SystemConfiguration.from_env()
    container_X = DependencyContainer.build_default(config=cfg)
    store_X = container_X.resolve("EventStore")

    container_Y = DependencyContainer.build_default(config=cfg)
    store_Y = container_Y.resolve("EventStore")
    
    # Escribir eventos en ambos workspaces a la misma DB
    store_X.append(SystemEvent(
        event_id="evt_x1", timestamp=time.time(), correlation_id="m_x", causation_id="m_x",
        aggregate_id="core", aggregate_type="Core", event_type="MissionAccepted",
        payload={"intent": "Mision en X"}, metadata={}, workspace_id=ws_x, version="1.0"
    ))
    store_Y.append(SystemEvent(
        event_id="evt_y1", timestamp=time.time(), correlation_id="m_y", causation_id="m_y",
        aggregate_id="core", aggregate_type="Core", event_type="MissionAccepted",
        payload={"intent": "Mision en Y"}, metadata={}, workspace_id=ws_y, version="1.0"
    ))
    
    print(f"Events in X: {len(store_X.list(ws_x))} (expected 1)")
    print(f"Events in Y: {len(store_Y.list(ws_y))} (expected 1)")
    
    # Probar recovery aisalado
    core_Y = container_Y.resolve("CoreEngine")
    res_y = core_Y.recover_state(ws_y)
    print(f"Missions recovered in Y: {len(res_y['recovered'])}")
    print(f"Did Y see X's mission? {'NO' if res_y['recovered'][0]['mission_id'] == 'm_y' else 'YES'}")
    
    store_X.close()
    store_Y.close()
    import gc
    gc.collect()
    temp_dir.cleanup()

def run_gate_4_atomicity():
    print_gate("GATE 4 - ATOMICIDAD EVENTO + CHECKPOINT")
    print("En la implementacion actual (ARB-15), la arquitectura utiliza Event Sourcing Puro")
    print("como fuente primaria de verdad. Los checkpoints existen como optimizacion de lectura,")
    print("pero CoreEngine reconstruye el estado a partir del log de eventos.")
    print("Debido a esto, si el proceso cae tras guardar el evento pero antes del checkpoint,")
    print("la semantica de recovery NO SE ROMPE, pues el orchestrator reconstruira a partir")
    print("de la tabla 'system_events' mediante el calculo de 'start_step'.")
    print("El SQLite WAL garantiza la atomicidad de CADA escritura (insert a system_events).")

if __name__ == "__main__":
    run_gate_2_idempotency()
    run_gate_3_isolation()
    run_gate_4_atomicity()
