import pytest
from fastapi.testclient import TestClient
import uuid
import time
from concurrent.futures import ThreadPoolExecutor

from jarvis.gateway.api import app, get_container
from jarvis.bootstrap.container import DependencyContainer

from jarvis.events.workspace_registry import WorkspaceRegistry
from jarvis.security.contracts import Role, UserIdentity


def _auth_header_for(container, workspaces):
    session_mgr = container.resolve("SessionManager")
    identity = UserIdentity(
        user_id="p13_gw_user",
        username="p13_gw_user",
        role=Role.ADMIN,
        permissions=["*"],
        metadata={"workspaces": list(workspaces)},
    )
    tok = session_mgr.create_session(identity)
    return {"Authorization": f"Bearer {tok}"}

# Sobrescribimos el container para que use base de datos en memoria para tests
@pytest.fixture
def container():
    WorkspaceRegistry.register("ws_test_b")
    WorkspaceRegistry.register("ws_test_status")
    WorkspaceRegistry.register("ws_1")
    WorkspaceRegistry.register("ws_2")
    WorkspaceRegistry.register("ws_idemp")
    
    c = DependencyContainer.build_default()
    core = c.resolve("CoreEngine")
    if core.state.name != "READY":
        core.start()
    # Para tests B/C, nos aseguramos de que el EventBus est activo
    bus = c.resolve("SystemEventBus")
    if not bus.is_running:
        bus.start()
    return c

@pytest.fixture
def client(container):
    app.dependency_overrides[get_container] = lambda: container
    auth_hdr = _auth_header_for(
        container, ["ws_test_b", "ws_test_status", "ws_1", "ws_2", "ws_idemp"]
    )
    with TestClient(app, headers=auth_hdr) as c:
        yield c
    app.dependency_overrides.clear()
    bus = container.resolve("SystemEventBus")
    bus.stop()
    core = container.resolve("CoreEngine")
    core.shutdown()

def test_b_post_missions_returns_202(client):
    """B: POST /missions debe ser no bloqueante y devolver 202."""
    payload = {"intent": "Realizar una busqueda de prueba"}
    headers = {"X-Workspace-ID": "ws_test_b"}
    
    start = time.time()
    response = client.post("/api/v1/missions", json=payload, headers=headers)
    end = time.time()
    
    assert response.status_code == 202
    assert (end - start) < 0.5  # Debe ser muy rpido, no esperar a que se resuelva la misin
    data = response.json()
    assert "correlation_id" in data
    assert data["correlation_id"] is not None

def test_b_get_mission_status(client):
    """B: GET /missions/{id} permite consultar estado posteriormente."""
    payload = {"intent": "Realizar busqueda"}
    headers = {"X-Workspace-ID": "ws_test_status"}
    
    post_resp = client.post("/api/v1/missions", json=payload, headers=headers)
    assert post_resp.status_code == 202
    mission_id = post_resp.json()["correlation_id"]
    
    # Consultar estado inmediatamente (podra ser PENDING o IN_PROGRESS)
    get_resp = client.get(f"/api/v1/missions/{mission_id}", headers=headers)
    assert get_resp.status_code == 200
    data = get_resp.json()
    assert data["status"] in ["PENDING", "IN_PROGRESS", "COMPLETED", "FAILED"]

def test_c_workspace_isolation(client):
    """C: GET /missions/{id} impide consultar una misin de otro workspace."""
    payload = {"intent": "Secreto de WS 1"}
    headers1 = {"X-Workspace-ID": "ws_1"}
    post_resp = client.post("/api/v1/missions", json=payload, headers=headers1)
    mission_id = post_resp.json()["correlation_id"]
    
    headers2 = {"X-Workspace-ID": "ws_2"}
    get_resp = client.get(f"/api/v1/missions/{mission_id}", headers=headers2)
    assert get_resp.status_code == 404 or get_resp.status_code == 403

def test_c_idempotency_concurrent(client):
    """C: Idempotencia bajo concurrencia. Dos solicitudes idnticas generan una sola ejecucin."""
    correlation_id = f"MISSION_{uuid.uuid4().hex}"
    payload = {"intent": "Generar reporte"}
    headers = {"X-Workspace-ID": "ws_idemp", "X-Idempotency-Key": correlation_id}
    
    def fire_request():
        return client.post("/api/v1/missions", json=payload, headers=headers)
    
    # Disparamos 3 peticiones al mismo tiempo
    with ThreadPoolExecutor(max_workers=3) as executor:
        futures = [executor.submit(fire_request) for _ in range(3)]
        responses = [f.result() for f in futures]
        
    for r in responses:
        assert r.status_code == 202
        assert r.json()["correlation_id"] == correlation_id
        
    # Verificar que en el EventStore slo existe UN MissionAccepted
    # Nos demoramos un poco para que el EventBus despache y el Core lo guarde
    c = app.dependency_overrides[get_container]()
    store = c.resolve("EventStore")
    deadline = time.time() + 1.0
    events = []
    count = 0
    while time.time() < deadline:
        events = store.query("MissionAccepted", "ws_idemp")
        count = len([e for e in events if e.correlation_id == correlation_id])
        if count >= 1:
            break
        time.sleep(0.02)
    time.sleep(0.05)
    events = store.query("MissionAccepted", "ws_idemp")
    count = len([e for e in events if e.correlation_id == correlation_id])
    assert count == 1, f"Idempotencia fallida: Se registraron {count} misiones en lugar de 1."
