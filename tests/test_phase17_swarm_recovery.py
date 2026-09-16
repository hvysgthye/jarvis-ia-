import os
import time
import tempfile
from typing import Dict, Any

from jarvis.bootstrap.configuration import SystemConfiguration
from jarvis.bootstrap.container import DependencyContainer
from jarvis.events.contracts import SystemEvent
from jarvis.events.workspace_registry import WorkspaceRegistry

def create_container(db_path: str, telemetry_path: str) -> DependencyContainer:
    cfg = SystemConfiguration(infrastructure_mode="real", db_path=db_path, telemetry_db_path=telemetry_path)
    return DependencyContainer.build_default(config=cfg)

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

def test_swarm_recovery():
    print("Testing ARB-17 Swarm Debate Recovery")
    temp_dir = tempfile.TemporaryDirectory()
    db_events = os.path.join(temp_dir.name, "events.db")
    db_telemetry = os.path.join(temp_dir.name, "telemetry.db")
    workspace = "swarm_ws"
    WorkspaceRegistry.register(workspace)

    # 1. Agente A propone, Agente B vota a favor y CRASH
    c1 = create_container(db_events, db_telemetry)
    store1 = c1.resolve("EventStore")
    
    corr_id = "mission_swarm_123"
    # Seed events
    store1.append(create_event("MissionReceived", corr_id, {"intent": "Debate testing"}, workspace))
    store1.append(create_event("SwarmDebateStarted", corr_id, {"expected": 2}, workspace))
    store1.append(create_event("AgentTaskDispatched", corr_id, {"agent_type": "proposer", "task_id": "t1"}, workspace))
    store1.append(create_event("AgentProposed", corr_id, {"proposal_id": "p1", "agent_id": "agentA", "content": "Solucion A"}, workspace))
    store1.append(create_event("AgentVoted", corr_id, {"proposal_id": "p1", "agent_id": "agentB", "in_favor": True}, workspace))
    
    # CRASH (cerramos sin emitir MissionCompleted ni resolver consenso)
    store1.close()
    c1.resolve("Logger")._shutdown()
    c1.resolve("MetricsEngine")._shutdown()
    c1.resolve("SystemEventBus").stop()
    del c1

    # 2. RECOVERY
    c2 = create_container(db_events, db_telemetry)
    core = c2.resolve("CoreEngine")
    
    # Esto inyectara `events` al orchestrator -> swarm_orch
    recovered = core.recover_state(workspace)
    
    swarm_orch = core._orchestrator._swarm_orch
    mission = swarm_orch._pending_missions.get(corr_id)
    
    print(f"Pending mission found? {mission is not None}")
    if mission:
        print(f"Recovered proposals: {len(mission['proposals'])} (Expected: 1)")
        print(f"Recovered votes: {len(mission['votes'])} (Expected: 1)")
        print(f"Is Consensus Reached? {mission['consensus_reached']} (Should be True if we re-evaluate)")
        
    store2 = c2.resolve("EventStore")
    all_events = store2.list(workspace)
    completed_events = [e for e in all_events if e.event_type == "MissionCompleted"]
    print(f"MissionCompleted emitted? {len(completed_events) > 0}")

    store2.close()
    c2.resolve("Logger")._shutdown()
    c2.resolve("MetricsEngine")._shutdown()
    
    c2.resolve("SystemEventBus").stop()
    import gc; gc.collect()
    temp_dir.cleanup()

    
    # Assertions
    assert mission is not None, "Swarm mission was not recovered"
    assert len(mission['proposals']) == 1, "Proposals were not recovered"
    assert len(mission['votes']) == 1, "Votes were not recovered"
    assert len(completed_events) > 0, "Consensus was not resolved upon recovery!"

if __name__ == "__main__":
    test_swarm_recovery()
    print("ALL PASS: Anti-Tautologia comprobada!")
