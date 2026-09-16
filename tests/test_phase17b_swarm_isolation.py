import os
import time
import tempfile
from typing import Dict, Any

from jarvis.bootstrap.configuration import SystemConfiguration
from jarvis.bootstrap.container import DependencyContainer
from jarvis.events.contracts import SystemEvent
from jarvis.events.workspace_registry import WorkspaceRegistry

def create_event(evt_type: str, corr_id: str, payload: Dict[str, Any], workspace: str) -> SystemEvent:
    import uuid
    return SystemEvent(
        event_id=f"evt_{uuid.uuid4().hex[:8]}",
        timestamp=time.time(),
        correlation_id=corr_id,
        causation_id="cause",
        aggregate_id=corr_id,
        aggregate_type="Swarm",
        event_type=evt_type,
        payload=payload,
        metadata={},
        workspace_id=workspace
    )

def test_swarm_workspace_isolation():
    print("Testing ARB-17 Swarm Workspace Isolation")
    temp_dir = tempfile.TemporaryDirectory()
    db_events = os.path.join(temp_dir.name, "events.db")
    db_telemetry = os.path.join(temp_dir.name, "telemetry.db")
    
    ws_A = "workspace-A"
    ws_B = "workspace-B"
    WorkspaceRegistry._authorized_workspaces.add(ws_A)
    WorkspaceRegistry._authorized_workspaces.add(ws_B)

    # 1. Agente A propone en A, Agente B propone en B
    c1 = create_container(db_events, db_telemetry)
    store1 = c1.resolve("EventStore")
    
    corr_A = "mission_A"
    corr_B = "mission_B"
    
    store1.append(create_event("MissionReceived", corr_A, {"intent": "Debate A"}, ws_A))
    store1.append(create_event("SwarmDebateStarted", corr_A, {"expected": 2}, ws_A))
    store1.append(create_event("AgentProposed", corr_A, {"proposal_id": "pA", "agent_id": "agentA", "content": "Solucion A"}, ws_A))
    store1.append(create_event("AgentVoted", corr_A, {"proposal_id": "pA", "agent_id": "agentCriticA", "in_favor": True}, ws_A))
    
    store1.append(create_event("MissionReceived", corr_B, {"intent": "Debate B"}, ws_B))
    store1.append(create_event("SwarmDebateStarted", corr_B, {"expected": 2}, ws_B))
    store1.append(create_event("AgentProposed", corr_B, {"proposal_id": "pB", "agent_id": "agentB", "content": "Solucion B"}, ws_B))
    store1.append(create_event("AgentVoted", corr_B, {"proposal_id": "pB", "agent_id": "agentCriticB", "in_favor": True}, ws_B))
    
    store1.close()
    c1.resolve("Logger")._shutdown()
    c1.resolve("MetricsEngine")._shutdown()
    c1.resolve("SystemEventBus").stop()
    del c1

    # 2. RECOVERY A
    c2 = create_container(db_events, db_telemetry)
    core = c2.resolve("CoreEngine")
    
    core.recover_state(ws_A)
    swarm_orch = core._orchestrator._swarm_orch
    mission_A = swarm_orch._pending_missions.get(corr_A)
    mission_B = swarm_orch._pending_missions.get(corr_B)
    
    assert mission_A is not None
    assert mission_B is None
    
    print("A recovers only A events: True")
    
    c2.resolve("EventStore").close()
    c2.resolve("Logger")._shutdown()
    c2.resolve("MetricsEngine")._shutdown()
    c2.resolve("SystemEventBus").stop()
    
    # 3. RECOVERY B
    c3 = create_container(db_events, db_telemetry)
    core3 = c3.resolve("CoreEngine")
    
    core3.recover_state(ws_B)
    swarm_orch3 = core3._orchestrator._swarm_orch
    mission_A3 = swarm_orch3._pending_missions.get(corr_A)
    mission_B3 = swarm_orch3._pending_missions.get(corr_B)
    
    assert mission_B3 is not None
    assert mission_A3 is None
    
    print("B recovers only B events: True")

    c3.resolve("EventStore").close()
    c3.resolve("Logger")._shutdown()
    c3.resolve("MetricsEngine")._shutdown()
    
    c3.resolve("SystemEventBus").stop()
    import gc; gc.collect()
    temp_dir.cleanup()


def create_container(db_path: str, telemetry_path: str) -> DependencyContainer:
    cfg = SystemConfiguration(infrastructure_mode="real", db_path=db_path, telemetry_db_path=telemetry_path)
    return DependencyContainer.build_default(config=cfg)

if __name__ == "__main__":
    test_swarm_workspace_isolation()
