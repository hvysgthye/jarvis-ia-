import time
import uuid
import pytest
from fastapi.testclient import TestClient
from starlette import status
from starlette.websockets import WebSocketDisconnect

from jarvis.bootstrap.configuration import SystemConfiguration
from jarvis.bootstrap.container import DependencyContainer
from jarvis.events.contracts import SystemEvent
from jarvis.events.workspace_registry import WorkspaceRegistry
from jarvis.gateway.api import app, get_container
from jarvis.security import Role, UserIdentity


def _setup_secured_container(ws_allowed: str, ws_other: str):
    WorkspaceRegistry.register(ws_allowed)
    WorkspaceRegistry.register(ws_other)

    container = DependencyContainer.build_default(SystemConfiguration(infrastructure_mode="mock"))
    cred_store = container.resolve("CredentialStore")
    id_provider = container.resolve("IdentityProvider")
    auth_mgr = container.resolve("AuthenticationManager")

    dev_user = UserIdentity(
        user_id="u_dev_sec",
        username="dev_sec",
        role=Role.DEVELOPER,
        metadata={"workspaces": [ws_allowed]},
    )
    guest_user = UserIdentity(
        user_id="u_guest_sec",
        username="guest_sec",
        role=Role.GUEST,
        metadata={"workspaces": [ws_allowed]},
    )
    admin_user = UserIdentity(
        user_id="u_admin_sec",
        username="admin_sec",
        role=Role.ADMIN,
    )

    for ident, pwd in [(dev_user, "DevPass!123"), (guest_user, "GuestPass!123"), (admin_user, "AdminPass!123")]:
        id_provider.register_identity(ident)
        cred_store.register_user(ident.username, pwd)

    tokens = {
        "dev": auth_mgr.authenticate("dev_sec", "DevPass!123", "u_dev_sec"),
        "guest": auth_mgr.authenticate("guest_sec", "GuestPass!123", "u_guest_sec"),
        "admin": auth_mgr.authenticate("admin_sec", "AdminPass!123", "u_admin_sec"),
    }
    return container, tokens


@pytest.fixture
def secured_gateway(monkeypatch):
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "true")
    ws_allowed = f"ws_sec_a_{uuid.uuid4().hex[:6]}"
    ws_other = f"ws_sec_b_{uuid.uuid4().hex[:6]}"
    container, tokens = _setup_secured_container(ws_allowed, ws_other)

    app.dependency_overrides[get_container] = lambda: container
    try:
        with TestClient(app) as client:
            yield client, container, tokens, ws_allowed, ws_other
    finally:
        app.dependency_overrides.clear()
        WorkspaceRegistry._authorized_workspaces.discard(ws_allowed)
        WorkspaceRegistry._authorized_workspaces.discard(ws_other)


def test_http_unauthenticated_requests_return_401(secured_gateway):
    client, _, _, ws_allowed, _ = secured_gateway

    r_post = client.post("/api/v1/missions", json={"intent": "Hola"}, headers={"X-Workspace-ID": ws_allowed})
    assert r_post.status_code == 401
    assert r_post.headers.get("www-authenticate") == "Bearer"

    r_bad = client.post(
        "/api/v1/missions",
        json={"intent": "Hola"},
        headers={"X-Workspace-ID": ws_allowed, "Authorization": "Bearer sess_invalid_token"},
    )
    assert r_bad.status_code == 401

    r_get = client.get("/api/v1/missions/m_any", headers={"X-Workspace-ID": ws_allowed})
    assert r_get.status_code == 401


def test_http_rbac_and_cross_workspace_return_403(secured_gateway):
    client, _, tokens, ws_allowed, ws_other = secured_gateway

    # GUEST solo tiene 'read', no 'execute' -> 403 en POST
    r_guest = client.post(
        "/api/v1/missions",
        json={"intent": "Ejecutar tarea"},
        headers={"X-Workspace-ID": ws_allowed, "Authorization": f"Bearer {tokens['guest']}"},
    )
    assert r_guest.status_code == 403

    # DEVELOPER asignado solo a ws_allowed intentando usar ws_other -> 403
    r_cross_post = client.post(
        "/api/v1/missions",
        json={"intent": "Acceso cruzado"},
        headers={"X-Workspace-ID": ws_other, "Authorization": f"Bearer {tokens['dev']}"},
    )
    assert r_cross_post.status_code == 403

    r_cross_get = client.get(
        "/api/v1/missions/m_other",
        headers={"X-Workspace-ID": ws_other, "Authorization": f"Bearer {tokens['dev']}"},
    )
    assert r_cross_get.status_code == 403


def test_reserved_system_workspace_always_blocked_http_and_ws(secured_gateway, monkeypatch):
    client, _, tokens, _, _ = secured_gateway

    # Incluso siendo ADMIN con token válido, 'system' y 'system_security' están bloqueados desde API externa
    for reserved in ("system", "system_security"):
        r = client.post(
            "/api/v1/missions",
            json={"intent": "Intentar tocar sistema"},
            headers={"X-Workspace-ID": reserved, "Authorization": f"Bearer {tokens['admin']}"},
        )
        assert r.status_code == 403

        with pytest.raises(WebSocketDisconnect) as exc_info:
            with client.websocket_connect(
                "/api/v1/ws/missions/m_sys",
                headers={"x-workspace-id": reserved, "authorization": f"Bearer {tokens['admin']}"},
            ):
                pass
        assert exc_info.value.code == status.WS_1008_POLICY_VIOLATION

    # Incluso con JARVIS_AUTH_ENABLED=false, 'system' permanece bloqueado
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "false")
    r_no_auth = client.post(
        "/api/v1/missions",
        json={"intent": "Bypass system sin auth"},
        headers={"X-Workspace-ID": "system"},
    )
    assert r_no_auth.status_code == 403


def test_authorized_mission_lifecycle_and_websocket_stream(secured_gateway):
    client, container, tokens, ws_allowed, ws_other = secured_gateway
    headers = {"X-Workspace-ID": ws_allowed, "Authorization": f"Bearer {tokens['dev']}"}

    r_post = client.post("/api/v1/missions", json={"intent": "Consultar estado autorizado"}, headers=headers)
    assert r_post.status_code == 202
    assert r_post.headers.get("x-content-type-options") == "nosniff"
    assert r_post.headers.get("x-frame-options") == "DENY"
    assert r_post.headers.get("cache-control") == "no-store"
    assert r_post.headers.get("referrer-policy") == "no-referrer"

    mission_id = r_post.json()["correlation_id"]
    deadline = time.time() + 3.0
    final_status = None
    while time.time() < deadline:
        r_get = client.get(f"/api/v1/missions/{mission_id}", headers=headers)
        assert r_get.status_code == 200
        final_status = r_get.json()["status"]
        if final_status == "COMPLETED":
            break
        time.sleep(0.05)
    assert final_status == "COMPLETED"

    # WebSocket sin token -> 1008
    with pytest.raises(WebSocketDisconnect) as exc_no_tok:
        with client.websocket_connect(
            f"/api/v1/ws/missions/{mission_id}",
            headers={"x-workspace-id": ws_allowed},
        ):
            pass
    assert exc_no_tok.value.code == status.WS_1008_POLICY_VIOLATION

    # WebSocket en workspace no autorizado para dev -> 1008
    with pytest.raises(WebSocketDisconnect) as exc_cross:
        with client.websocket_connect(
            f"/api/v1/ws/missions/{mission_id}",
            headers={"x-workspace-id": ws_other, "authorization": f"Bearer {tokens['dev']}"},
        ):
            pass
    assert exc_cross.value.code == status.WS_1008_POLICY_VIOLATION

    # WebSocket con ?token= en URL debe ser rechazado (P0: fuga de tokens en logs)
    with pytest.raises(WebSocketDisconnect) as exc_query_tok:
        with client.websocket_connect(
            f"/api/v1/ws/missions/{mission_id}?token={tokens['dev']}",
            headers={"x-workspace-id": ws_allowed},
        ):
            pass
    assert exc_query_tok.value.code == status.WS_1008_POLICY_VIOLATION

    # WebSocket autenticado vía ticket efímero single-use (/api/v1/auth/ws-ticket) -> replay histórico hasta MissionCompleted
    t_resp = client.post(
        "/api/v1/auth/ws-ticket",
        json={"workspace_id": ws_allowed, "mission_id": mission_id},
        headers=headers,
    )
    assert t_resp.status_code == 200
    ws_ticket = t_resp.json()["ticket"]
    with client.websocket_connect(
        f"/api/v1/ws/missions/{mission_id}?ticket={ws_ticket}",
        headers={"x-workspace-id": ws_allowed},
    ) as ws:
        received_types = []
        while True:
            try:
                msg = ws.receive_json()
                received_types.append(msg["event_type"])
                if msg["event_type"] == "MissionCompleted":
                    break
            except WebSocketDisconnect:
                break
        assert "MissionCompleted" in received_types


def test_payload_validation_and_sanitized_500_errors(secured_gateway, monkeypatch):
    client, container, tokens, ws_allowed, _ = secured_gateway
    headers = {"X-Workspace-ID": ws_allowed, "Authorization": f"Bearer {tokens['dev']}"}

    # Payload vacío / espacios / >10000 caracteres -> 422
    assert client.post("/api/v1/missions", json={"intent": ""}, headers=headers).status_code == 422
    assert client.post("/api/v1/missions", json={"intent": "   "}, headers=headers).status_code == 422
    assert client.post("/api/v1/missions", json={"intent": "x" * 10001}, headers=headers).status_code == 422

    # Fallo interno en bus.publish NO debe filtrar detalles internos en HTTP 500
    bus = container.resolve("SystemEventBus")

    def _boom_publish(_evt: SystemEvent):
        raise RuntimeError("SECRET_DB_DSN=postgres://internal-password")

    with monkeypatch.context() as mp:
        mp.setattr(bus, "publish", _boom_publish)
        r_err = client.post("/api/v1/missions", json={"intent": "Disparar error"}, headers=headers)
        assert r_err.status_code == 500
        assert r_err.json()["detail"] == "Internal server error"
        assert "SECRET_DB_DSN" not in r_err.text


def test_auth_disabled_regression_mode_still_validates_payload_and_workspace(monkeypatch):
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "false")
    ws_id = f"ws_sec_reg_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_id)
    container = DependencyContainer.build_default(SystemConfiguration(infrastructure_mode="mock"))
    app.dependency_overrides[get_container] = lambda: container
    try:
        with TestClient(app) as client:
            # Workspace no registrado sigue devolviendo 403 antes de tocar RateLimiter
            r_unauth_ws = client.post(
                "/api/v1/missions",
                json={"intent": "Hola"},
                headers={"X-Workspace-ID": "ws_not_registered_xyz"},
            )
            assert r_unauth_ws.status_code == 403

            # Workspace registrado funciona sin token en modo regresión test
            r_ok = client.post(
                "/api/v1/missions",
                json={"intent": "Hola regresión"},
                headers={"X-Workspace-ID": ws_id},
            )
            assert r_ok.status_code == 202
    finally:
        app.dependency_overrides.clear()
        WorkspaceRegistry._authorized_workspaces.discard(ws_id)
