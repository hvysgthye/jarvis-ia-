"""
Pruebas de Certificación de Compuerta G08 — IntelligenceGateway Soberano y Endpoints HTTP (ADR-022).
"""

from dataclasses import FrozenInstanceError
from fastapi.testclient import TestClient
import httpx
import pytest

from jarvis.adapters.openai_compatible import (
    ChatCompletionMessage,
    OpenAICompatibleAdapter,
    OpenAICompatibleConfig,
)
from jarvis.events.workspace_registry import WorkspaceRegistry
from jarvis.gateway.api import app, register_intelligence_gateway
from jarvis.gateway.intelligence_gateway import (
    GatewayRoutingViolationError,
    IntelligenceGateway,
    IntelligenceGatewayRequest,
)


def _ok_transport(content: str, counter: dict, *, status_code: int = 200) -> httpx.MockTransport:
    def handler(_request: httpx.Request) -> httpx.Response:
        counter["calls"] += 1
        if status_code != 200:
            return httpx.Response(status_code, text=content)
        return httpx.Response(
            200,
            json={
                "model": "qwen2.5-local",
                "choices": [{"message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20},
            },
        )

    return httpx.MockTransport(handler)


def test_01_local_only_and_offline_mode_guarantee_zero_external_calls():
    local_hits = {"calls": 0}
    remote_hits = {"calls": 0}

    local_adp = OpenAICompatibleAdapter(
        OpenAICompatibleConfig(base_url="http://127.0.0.1:11434", model="qwen2.5-local"),
        transport=_ok_transport("Respuesta local soberana", local_hits),
        sleep_fn=lambda _: None,
    )
    remote_adp = OpenAICompatibleAdapter(
        OpenAICompatibleConfig(base_url="https://api.cloud.example", api_key="sk-cloud-secret-9999"),
        transport=_ok_transport("Respuesta remota", remote_hits),
        sleep_fn=lambda _: None,
    )

    gw = IntelligenceGateway(local_adapter=local_adp, remote_adapter=remote_adp, offline_mode=False)

    # 1. LOCAL_ONLY enruta exclusivamente al nodo loopback local -> 0 llamadas a remoto
    resp = gw.chat(
        IntelligenceGatewayRequest(
            workspace_id="ws_g08",
            user_id="hector",
            messages=(ChatCompletionMessage(role="user", content="Dato sensible local"),),
            privacy_scope="LOCAL_ONLY",
            prefer_local=False,  # incluso con prefer_local=False, LOCAL_ONLY fuerza local
        )
    )
    assert resp.routed_local is True
    assert resp.provider_used == "local"
    assert local_hits["calls"] == 1
    assert remote_hits["calls"] == 0

    with pytest.raises((FrozenInstanceError, AttributeError)):
        resp.content = "mutated"  # type: ignore[misc]

    # 2. Sin proveedor local disponible -> bloqueo fail-closed y 0 llamadas al remoto
    gw_no_local = IntelligenceGateway(local_adapter=None, remote_adapter=remote_adp, offline_mode=False)
    with pytest.raises(GatewayRoutingViolationError) as exc_local:
        gw_no_local.chat(
            IntelligenceGatewayRequest(
                workspace_id="ws_g08",
                user_id="hector",
                messages=(ChatCompletionMessage(role="user", content="Secreto"),),
                privacy_scope="LOCAL_ONLY",
            )
        )
    assert exc_local.value.reason == "no_local_provider_available"
    assert remote_hits["calls"] == 0

    # 3. offline_mode=True sin proveedor local -> bloqueo fail-closed incluso para PRIVATE (0 llamadas al remoto)
    gw_offline = IntelligenceGateway(local_adapter=None, remote_adapter=remote_adp, offline_mode=True)
    with pytest.raises(GatewayRoutingViolationError):
        gw_offline.chat(
            IntelligenceGatewayRequest(
                workspace_id="ws_g08",
                user_id="hector",
                messages=(ChatCompletionMessage(role="user", content="Hola offline"),),
                privacy_scope="PRIVATE",
            )
        )
    assert remote_hits["calls"] == 0

    # 4. Si falla el nodo local en LOCAL_ONLY, NUNCA hace fallback al proveedor remoto
    failing_local = OpenAICompatibleAdapter(
        OpenAICompatibleConfig(base_url="http://127.0.0.1:11434", max_retries=0),
        transport=_ok_transport("Internal failure Bearer secret_tok_abc12345", local_hits, status_code=500),
        sleep_fn=lambda _: None,
    )
    gw_fail = IntelligenceGateway(local_adapter=failing_local, remote_adapter=remote_adp)
    with pytest.raises(RuntimeError) as exc_fail:
        gw_fail.chat(
            IntelligenceGatewayRequest(
                workspace_id="ws_g08",
                user_id="hector",
                messages=(ChatCompletionMessage(role="user", content="Secreto"),),
                privacy_scope="LOCAL_ONLY",
            )
        )
    assert remote_hits["calls"] == 0
    assert "secret_tok_abc12345" not in str(exc_fail.value)
    assert "Bearer [REDACTED]" in str(exc_fail.value)


def test_02_fail_closed_scope_validation_and_secret_sanitization():
    local_hits = {"calls": 0}
    leaked_body = "Diagnostico: Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.secret y api_key=sk-supersecretkey12345"
    local_adp = OpenAICompatibleAdapter(
        OpenAICompatibleConfig(base_url="http://localhost:11434", api_key="MY_LOCAL_SECRET_KEY_888"),
        transport=_ok_transport(leaked_body + " MY_LOCAL_SECRET_KEY_888", local_hits),
        sleep_fn=lambda _: None,
    )
    gw = IntelligenceGateway(local_adapter=local_adp)

    # Identificadores vacíos o con saltos de línea -> bloqueados fail-closed
    for bad_ws, bad_uid in (("", "hector"), ("   ", "hector"), ("ws_ok", ""), ("ws_ok", "  "), ("ws\n1", "hector")):
        with pytest.raises(GatewayRoutingViolationError):
            gw.chat(
                IntelligenceGatewayRequest(
                    workspace_id=bad_ws,
                    user_id=bad_uid,
                    messages=(ChatCompletionMessage(role="user", content="hola"),),
                )
            )
    assert local_hits["calls"] == 0

    # Respuesta sanitizada sin ningún secreto ni Bearer token
    resp = gw.chat(
        IntelligenceGatewayRequest(
            workspace_id="ws_g08",
            user_id="hector",
            messages=(ChatCompletionMessage(role="user", content="diagnostico"),),
            privacy_scope="LOCAL_ONLY",
        )
    )
    assert "eyJhbGciOiJIUzI1NiJ9" not in resp.content
    assert "sk-supersecretkey12345" not in resp.content
    assert "MY_LOCAL_SECRET_KEY_888" not in resp.content
    assert "Bearer [REDACTED]" in resp.content


def test_03_fastapi_endpoints_v1_intelligence_health_and_chat(monkeypatch):
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "false")
    ws_id = "ws_http_g08"
    WorkspaceRegistry.register(ws_id)

    local_hits = {"calls": 0}
    remote_hits = {"calls": 0}
    local_adp = OpenAICompatibleAdapter(
        OpenAICompatibleConfig(base_url="http://127.0.0.1:11434", model="qwen2.5-local"),
        transport=_ok_transport("Hola desde /v1/intelligence/chat local", local_hits),
        sleep_fn=lambda _: None,
    )
    remote_adp = OpenAICompatibleAdapter(
        OpenAICompatibleConfig(base_url="https://api.external.example", api_key="sk-ext-1234567890"),
        transport=_ok_transport("Remoto", remote_hits),
        sleep_fn=lambda _: None,
    )

    register_intelligence_gateway(
        IntelligenceGateway(local_adapter=local_adp, remote_adapter=remote_adp, offline_mode=False)
    )
    try:
        client = TestClient(app)

        # 1. GET /v1/intelligence/health
        h_resp = client.get("/v1/intelligence/health")
        assert h_resp.status_code == 200
        h_data = h_resp.json()
        assert h_data["status"] == "healthy"
        assert h_data["local_provider_loopback_valid"] is True
        assert h_data["local_only_guard_active"] is True
        assert "sk-ext" not in h_resp.text

        # 2. POST /v1/intelligence/chat con LOCAL_ONLY -> 200 enrutado a local, 0 llamadas a remoto
        c_resp = client.post(
            "/v1/intelligence/chat",
            headers={"X-Workspace-ID": ws_id, "X-User-ID": "hector"},
            json={
                "messages": [{"role": "user", "content": "Consulta privada local"}],
                "privacy_scope": "LOCAL_ONLY",
                "user_id": "hector",
            },
        )
        assert c_resp.status_code == 200
        c_data = c_resp.json()
        assert c_data["routed_local"] is True
        assert c_data["provider_used"] == "local"
        assert c_data["content"] == "Hola desde /v1/intelligence/chat local"
        assert remote_hits["calls"] == 0

        # 3. Intento cross-user entre header X-User-ID y body user_id -> 403 fail-closed
        cross_resp = client.post(
            "/v1/intelligence/chat",
            headers={"X-Workspace-ID": ws_id, "X-User-ID": "hector"},
            json={
                "messages": [{"role": "user", "content": "Suplantación"}],
                "user_id": "bob",
            },
        )
        assert cross_resp.status_code == 403

        # 4. Sin proveedor local en LOCAL_ONLY -> 403 fail-closed
        register_intelligence_gateway(IntelligenceGateway(local_adapter=None, remote_adapter=remote_adp))
        blocked_resp = client.post(
            "/v1/intelligence/chat",
            headers={"X-Workspace-ID": ws_id, "X-User-ID": "hector"},
            json={
                "messages": [{"role": "user", "content": "Secreto"}],
                "privacy_scope": "LOCAL_ONLY",
            },
        )
        assert blocked_resp.status_code == 403
        assert remote_hits["calls"] == 0
    finally:
        register_intelligence_gateway(None)
