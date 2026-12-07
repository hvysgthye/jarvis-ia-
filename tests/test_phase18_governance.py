import os
import time
import tempfile
import pytest

from jarvis.bootstrap.configuration import SystemConfiguration
from jarvis.bootstrap.container import DependencyContainer
from jarvis.events.contracts import SystemEvent
from jarvis.events.workspace_registry import WorkspaceRegistry
from jarvis.events.exceptions import SecurityPolicyException

def test_governance_workspace_boundary():
    temp_dir = tempfile.TemporaryDirectory()
    db_events = os.path.join(temp_dir.name, "events.db")
    db_vec = os.path.join(temp_dir.name, "vector.db")
    db_tel = os.path.join(temp_dir.name, "telemetry.db")
    
    cfg = SystemConfiguration(infrastructure_mode="real", db_path=db_events, vector_db_path=db_vec, telemetry_db_path=db_tel)
    container = DependencyContainer.build_default(config=cfg)
    
    bus = container.resolve("SystemEventBus")
    
    # Intento de evento en workspace NO AUTORIZADO
    illegal_ws = "top_secret_ws"
    
    evt = SystemEvent(
        event_id="evt_123",
        timestamp=time.time(),
        correlation_id="corr_1",
        causation_id="cause_1",
        aggregate_id="corr_1",
        aggregate_type="Security",
        event_type="AgentTaskDispatched",
        payload={},
        metadata={},
        workspace_id=illegal_ws
    )
    
    from jarvis.events.exceptions import WorkspaceAccessDeniedException
    import unittest.mock
    
    with unittest.mock.patch.object(bus._store, 'append', wraps=bus._store.append) as mock_append, \
         unittest.mock.patch.object(bus._fast_queues[0], 'put_nowait', wraps=bus._fast_queues[0].put_nowait) as mock_queue, \
         unittest.mock.patch.object(bus, '_safe_notify', wraps=bus._safe_notify) as mock_notify, \
         unittest.mock.patch.object(bus._governance_engine, 'intercept', wraps=bus._governance_engine.intercept) as mock_gov:
         
        with pytest.raises(WorkspaceAccessDeniedException) as exc:
            bus.publish(evt)
            
        assert "ACCESS DENIED" in str(exc.value)
        
        # DEMONSTRATE ORDER:
        # Governance called = True
        mock_gov.assert_called_once()
        # Event Persisted = False (only SecurityAlert is persisted via persist_security_alert, append is 0)
        mock_append.assert_not_called()
        # Event Queued = False
        mock_queue.assert_not_called()
        # Subscriber Executed = False
        mock_notify.assert_not_called()
    
    # Verificar que el SecurityAlert se guardo en el EventStore
    store = container.resolve("EventStore")
    
    # By default `store.list()` filters by workspace_id.
    WorkspaceRegistry._authorized_workspaces.add("system_security")
    alerts = store.list("system_security")
    assert len(alerts) == 1
    assert alerts[0].event_type == "SecurityAlert"
    assert alerts[0].payload["blocked_event"] == "AgentTaskDispatched"
    assert alerts[0].metadata.get("original_workspace_id") == illegal_ws
    assert alerts[0].workspace_id == "system_security"
    assert alerts[0].correlation_id == "corr_1"
    assert alerts[0].causation_id == "evt_123"
    
    bus.stop()
    container.shutdown_resources()
    import gc
    gc.collect()
    temp_dir.cleanup()


def test_governance_forbidden_tool():
    temp_dir = tempfile.TemporaryDirectory()
    db_events = os.path.join(temp_dir.name, "events.db")
    db_vec = os.path.join(temp_dir.name, "vector.db")
    db_tel = os.path.join(temp_dir.name, "telemetry.db")
    
    cfg = SystemConfiguration(infrastructure_mode="real", db_path=db_events, vector_db_path=db_vec, telemetry_db_path=db_tel)
    container = DependencyContainer.build_default(config=cfg)
    
    bus = container.resolve("SystemEventBus")
    
    workspace = "authorized_ws"
    WorkspaceRegistry._authorized_workspaces.add(workspace)
    
    # Intento de evento con tool NO PERMITIDO
    evt = SystemEvent(
        event_id="evt_456",
        timestamp=time.time(),
        correlation_id="corr_2",
        causation_id="cause_2",
        aggregate_id="corr_2",
        aggregate_type="Security",
        event_type="AgentTaskDispatched",
        payload={"parameters": {"tool": "destroy_data"}},
        metadata={},
        workspace_id=workspace
    )
    
    with pytest.raises(SecurityPolicyException) as exc:
        bus.publish(evt)
        
    assert "FORBIDDEN TOOL" in str(exc.value)
    
    # Verificar que el SecurityAlert se guardo en el EventStore
    store = container.resolve("EventStore")
    alerts = store.list("system_security")
    assert len(alerts) == 1
    assert alerts[0].event_type == "SecurityAlert"
    assert alerts[0].payload["blocked_event"] == "AgentTaskDispatched"
    
    bus.stop()
    container.shutdown_resources()
    import gc
    gc.collect()
    temp_dir.cleanup()

