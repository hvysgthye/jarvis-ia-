import os
import time
import tempfile
import pytest

from jarvis.bootstrap.configuration import SystemConfiguration
from jarvis.bootstrap.container import DependencyContainer
from jarvis.events.contracts import SystemEvent
from jarvis.events.workspace_registry import WorkspaceRegistry
from jarvis.events.exceptions import SecurityPolicyException

def test_governance_resource_quota():
    temp_dir = tempfile.TemporaryDirectory()
    db_events = os.path.join(temp_dir.name, "events.db")
    db_vec = os.path.join(temp_dir.name, "vector.db")
    db_tel = os.path.join(temp_dir.name, "telemetry.db")
    
    cfg = SystemConfiguration(infrastructure_mode="real", db_path=db_events, vector_db_path=db_vec, telemetry_db_path=db_tel)
    container = DependencyContainer.build_default(config=cfg)
    bus = container.resolve("SystemEventBus")
    
    workspace = "quota_ws"
    WorkspaceRegistry._authorized_workspaces.add(workspace)
    WorkspaceRegistry._authorized_workspaces.add("system_security")
    
    corr_id = "quota_test_mission"
    
    # max_steps_per_mission = 30
    for i in range(30):
        evt = SystemEvent(
            event_id=f"evt_{i}",
            timestamp=time.time(),
            correlation_id=corr_id,
            causation_id=f"cause_{i}",
            aggregate_id=corr_id,
            aggregate_type="Security",
            event_type="AgentTaskDispatched",
            payload={},
            metadata={},
            workspace_id=workspace
        )
        bus.publish(evt)
        
    # The 31st should be blocked
    evt_31 = SystemEvent(
        event_id="evt_31",
        timestamp=time.time(),
        correlation_id=corr_id,
        causation_id="cause_31",
        aggregate_id=corr_id,
        aggregate_type="Security",
        event_type="AgentTaskDispatched",
        payload={},
        metadata={},
        workspace_id=workspace
    )
    
    with pytest.raises(SecurityPolicyException) as exc:
        bus.publish(evt_31)
        
    assert "RESOURCE QUOTA EXCEEDED" in str(exc.value)
    
    # Validate SecurityAlert
    store = container.resolve("EventStore")
    alerts = store.list("system_security")
    assert len(alerts) >= 1
    assert alerts[-1].event_type == "SecurityAlert"
    assert "RESOURCE QUOTA EXCEEDED" in alerts[-1].payload["reason"]
    
    # Complete mission to clean up quota
    bus.publish(SystemEvent(
        event_id="evt_complete",
        timestamp=time.time(),
        correlation_id=corr_id,
        causation_id="cause_31",
        aggregate_id=corr_id,
        aggregate_type="Security",
        event_type="MissionCompleted",
        payload={},
        metadata={},
        workspace_id=workspace
    ))
    
    bus.stop()
    container.shutdown_resources()
    import gc
    gc.collect()
    temp_dir.cleanup()

