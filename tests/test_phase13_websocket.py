import pytest
import time
import uuid
from fastapi.testclient import TestClient
from starlette import status
from starlette.websockets import WebSocketDisconnect

from jarvis.gateway.api import app
from jarvis.bootstrap.container import DependencyContainer
from jarvis.events.contracts import SystemEvent
from jarvis.events.workspace_registry import WorkspaceRegistry
from jarvis.security.contracts import Role, UserIdentity
try:
    from jarvis.events.workspace_registry import WorkspaceRegistry as CodigoWorkspaceRegistry
except ImportError:
    CodigoWorkspaceRegistry = WorkspaceRegistry


@pytest.fixture
def ws_client():
    container = DependencyContainer.build_default()
    app.state.container = container
    WorkspaceRegistry.register("ws_tenant_1")
    WorkspaceRegistry.register("ws_tenant_2")
    CodigoWorkspaceRegistry.register("ws_tenant_1")
    CodigoWorkspaceRegistry.register("ws_tenant_2")

    
    bus = container.resolve("SystemEventBus")
    bus.start()
    core = container.resolve("CoreEngine")
    core.start()

    session_mgr = container.resolve("SessionManager")
    token = session_mgr.create_session(
        UserIdentity(
            user_id="p13_ws_user",
            username="p13_ws_user",
            role=Role.ADMIN,
            permissions=["*"],
            metadata={"workspaces": ["ws_tenant_1", "ws_tenant_2"]},
        )
    )
    client = TestClient(app, headers={"Authorization": f"Bearer {token}"})
    yield client, container
    
    core.shutdown()
    bus.stop()


def test_websocket_missing_workspace_rejected_1008(ws_client):
    """Verifica que sin identidad de workspace se rechace la conexión con WS_1008_POLICY_VIOLATION."""
    client, _ = ws_client
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect("/api/v1/ws/missions/m_test_1"):
            pass
    assert exc_info.value.code == status.WS_1008_POLICY_VIOLATION


def test_websocket_cross_workspace_rejected_1008(ws_client):
    """Verifica que si la misión pertenece a otro workspace se rechace inmediatamente."""
    client, container = ws_client
    store = container.resolve("EventStore")
    
    mission_id = f"m_{uuid.uuid4().hex[:8]}"
    evt = SystemEvent(
        event_id=f"evt_{uuid.uuid4().hex[:8]}",
        timestamp=time.time(),
        correlation_id=mission_id,
        causation_id=mission_id,
        aggregate_id="gateway",
        aggregate_type="GatewayAPI",
        event_type="MissionReceived",
        payload={"intent": "test intent"},
        metadata={},
        workspace_id="ws_tenant_1"
    )
    store.append(evt)
    
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect(f"/api/v1/ws/missions/{mission_id}", headers={"x-workspace-id": "ws_tenant_2"}):
            pass
    assert exc_info.value.code == status.WS_1008_POLICY_VIOLATION


def test_websocket_initial_replay_and_live_events(ws_client):
    """Verifica replay inicial de eventos persistidos y recepción de eventos en vivo con cierre limpio."""
    client, container = ws_client
    store = container.resolve("EventStore")
    bus = container.resolve("SystemEventBus")
    
    mission_id = f"m_{uuid.uuid4().hex[:8]}"
    ws_id = "ws_tenant_1"
    
    evt_hist = SystemEvent(
        event_id=f"evt_hist_{uuid.uuid4().hex[:6]}",
        timestamp=time.time(),
        correlation_id=mission_id,
        causation_id=mission_id,
        aggregate_id="core",
        aggregate_type="CoreEngine",
        event_type="MissionAccepted",
        payload={"intent": "procesar datos"},
        metadata={},
        workspace_id=ws_id
    )
    store.append(evt_hist)
    
    t_resp = client.post("/api/v1/auth/ws-ticket", json={"workspace_id": ws_id, "mission_id": mission_id}, headers={"X-Workspace-ID": ws_id})
    assert t_resp.status_code == 200
    ticket = t_resp.json()["ticket"]

    with client.websocket_connect(f"/api/v1/ws/missions/{mission_id}?ticket={ticket}", headers={"x-workspace-id": ws_id}) as ws:
        msg1 = ws.receive_json()
        assert msg1["event_id"] == evt_hist.event_id
        assert msg1["event_type"] == "MissionAccepted"
        assert msg1["correlation_id"] == mission_id
        assert msg1["workspace_id"] == ws_id
        
        evt_live = SystemEvent(
            event_id=f"evt_live_{uuid.uuid4().hex[:6]}",
            timestamp=time.time(),
            correlation_id=mission_id,
            causation_id=evt_hist.event_id,
            aggregate_id="core",
            aggregate_type="CoreEngine",
            event_type="MissionCompleted",
            payload={"execution_id": "exec_123"},
            metadata={},
            workspace_id=ws_id
        )
        bus.publish(evt_live)
        
        msg2 = ws.receive_json()
        assert msg2["event_id"] == evt_live.event_id
        assert msg2["event_type"] == "MissionCompleted"
        assert msg2["correlation_id"] == mission_id


def test_websocket_clean_disconnect_and_no_orphaned_subscribers(ws_client):
    """Verifica que al desconectarse el WebSocket, el suscriptor se desuscribe sin dejar huérfanos."""
    client, container = ws_client
    bus = container.resolve("SystemEventBus")
    
    initial_subs_count = len(bus._global_subscribers)
    mission_id = f"m_{uuid.uuid4().hex[:8]}"
    ws_id = "ws_tenant_1"
    
    t_resp = client.post("/api/v1/auth/ws-ticket", json={"workspace_id": ws_id, "mission_id": mission_id}, headers={"X-Workspace-ID": ws_id})
    assert t_resp.status_code == 200
    ticket = t_resp.json()["ticket"]

    with client.websocket_connect(f"/api/v1/ws/missions/{mission_id}?ticket={ticket}", headers={"x-workspace-id": ws_id}):
        assert len(bus._global_subscribers) == initial_subs_count + 1
    
    assert len(bus._global_subscribers) == initial_subs_count


def test_websocket_isolation_between_workspaces(ws_client):
    """Verifica que eventos de un workspace no se filtren hacia la conexión de otro workspace."""
    client, container = ws_client
    bus = container.resolve("SystemEventBus")
    
    m1 = f"m_{uuid.uuid4().hex[:8]}"
    ws1 = "ws_tenant_1"
    ws2 = "ws_tenant_2"
    
    t_resp = client.post("/api/v1/auth/ws-ticket", json={"workspace_id": ws1, "mission_id": m1}, headers={"X-Workspace-ID": ws1})
    assert t_resp.status_code == 200
    ticket = t_resp.json()["ticket"]

    with client.websocket_connect(f"/api/v1/ws/missions/{m1}?ticket={ticket}", headers={"x-workspace-id": ws1}) as ws:
        evt_other = SystemEvent(
            event_id=f"evt_other_{uuid.uuid4().hex[:6]}",
            timestamp=time.time(),
            correlation_id=m1,
            causation_id="cause_2",
            aggregate_id="core",
            aggregate_type="CoreEngine",
            event_type="MissionAccepted",
            payload={"intent": "ws2 intent"},
            metadata={},
            workspace_id=ws2
        )
        bus.publish(evt_other)
        
        evt_target = SystemEvent(
            event_id=f"evt_target_{uuid.uuid4().hex[:6]}",
            timestamp=time.time(),
            correlation_id=m1,
            causation_id="cause_1",
            aggregate_id="core",
            aggregate_type="CoreEngine",
            event_type="MissionCompleted",
            payload={"result": "ok"},
            metadata={},
            workspace_id=ws1
        )
        bus.publish(evt_target)
        
        msg = ws.receive_json()
        assert msg["event_id"] == evt_target.event_id
        assert msg["workspace_id"] == ws1
        assert msg["payload"]["result"] == "ok"
