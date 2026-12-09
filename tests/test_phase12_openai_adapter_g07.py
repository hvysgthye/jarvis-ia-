"""
Pruebas de Certificación de Compuerta G07 — OpenAICompatibleAdapter HTTP Puro y Guardia LOCAL_ONLY (ADR-022).
"""

from dataclasses import FrozenInstanceError
import json
import httpx
import pytest

from jarvis.adapters.openai_compatible import (
    ChatCompletionMessage,
    OpenAICompatibleAdapter,
    OpenAICompatibleConfig,
    OpenAICompatibleRequest,
    PrivacyEgressViolationError,
    is_loopback_base_url,
)


def _sample_request(*, privacy_scope: str = "PRIVATE", stream: bool = False) -> OpenAICompatibleRequest:
    return OpenAICompatibleRequest(
        messages=(
            ChatCompletionMessage(role="system", content="Postura constructive_challenger"),
            ChatCompletionMessage(role="user", content="Verifica estado del sistema"),
        ),
        privacy_scope=privacy_scope,
        workspace_id="ws_g07",
        stream=stream,
    )


def test_01_standard_chat_complete_and_contract_immutability():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("Authorization")
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "model": "qwen2.5:14b",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "Sistema operativo en verde."},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 24, "completion_tokens": 11, "total_tokens": 35},
            },
        )

    cfg = OpenAICompatibleConfig(
        base_url="http://127.0.0.1:11434",
        api_key="test_secret_token",
        model="qwen2.5:14b",
        offline_mode=True,
    )
    adapter = OpenAICompatibleAdapter(cfg, transport=httpx.MockTransport(handler), sleep_fn=lambda _: None)

    resp = adapter.chat_complete(_sample_request(privacy_scope="LOCAL_ONLY"))
    assert captured["url"] == "http://127.0.0.1:11434/v1/chat/completions"
    assert captured["auth"] == "Bearer test_secret_token"
    assert captured["body"]["stream"] is False
    assert resp.content == "Sistema operativo en verde."
    assert resp.total_tokens == 35
    assert resp.attempts == 1
    assert resp.status_code == 200

    with pytest.raises((FrozenInstanceError, AttributeError)):
        resp.content = "mutated"  # type: ignore[misc]
    with pytest.raises((FrozenInstanceError, AttributeError)):
        cfg.offline_mode = False  # type: ignore[misc]


def test_02_sse_streaming_parses_data_chunks_and_stops_at_done():
    sse_body = (
        'data: {"choices":[{"delta":{"role":"assistant"}}]}\n\n'
        'data: {"choices":[{"delta":{"content":"Hola "}}]}\n\n'
        'data: {"choices":[{"delta":{"content":"JARVIS "}}]}\n\n'
        'data: {"choices":[{"delta":{"content":"Local-First"}}]}\n\n'
        "data: [DONE]\n\n"
        'data: {"choices":[{"delta":{"content":"NO_DEBE_EMITIRSE"}}]}\n\n'
    )

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        assert body["stream"] is True
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            content=sse_body.encode("utf-8"),
        )

    cfg = OpenAICompatibleConfig(base_url="http://localhost:8080/v1", model="local-llm")
    adapter = OpenAICompatibleAdapter(cfg, transport=httpx.MockTransport(handler), sleep_fn=lambda _: None)

    chunks = list(adapter.stream_chat_complete(_sample_request(privacy_scope="LOCAL_ONLY", stream=True)))
    assert chunks == ["Hola ", "JARVIS ", "Local-First"]
    assert "".join(chunks) == "Hola JARVIS Local-First"


def test_03_bounded_retries_on_503_429_and_timeout_but_no_retry_on_400():
    # 1. Reintentos exitosos ante 503 -> 429 -> 200
    calls = {"n": 0}

    def retry_handler(_request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(503, text="Service Unavailable")
        if calls["n"] == 2:
            return httpx.Response(429, text="Rate Limited")
        return httpx.Response(
            200,
            json={
                "model": "gpt-compat",
                "choices": [{"message": {"content": "Recuperado tras reintentos"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            },
        )

    cfg = OpenAICompatibleConfig(base_url="https://api.example.com", max_retries=2)
    adapter = OpenAICompatibleAdapter(cfg, transport=httpx.MockTransport(retry_handler), sleep_fn=lambda _: None)
    resp = adapter.chat_complete(_sample_request(privacy_scope="PRIVATE"))
    assert resp.attempts == 3
    assert resp.content == "Recuperado tras reintentos"

    # 2. Reintentos ante ReadTimeout -> falla de forma acotada tras 1 + max_retries intentos
    timeout_calls = {"n": 0}

    def timeout_handler(request: httpx.Request) -> httpx.Response:
        timeout_calls["n"] += 1
        raise httpx.ReadTimeout("Simulated read timeout", request=request)

    adapter_to = OpenAICompatibleAdapter(
        OpenAICompatibleConfig(base_url="https://api.example.com", max_retries=2),
        transport=httpx.MockTransport(timeout_handler),
        sleep_fn=lambda _: None,
    )
    with pytest.raises(RuntimeError, match="3 intento"):
        adapter_to.chat_complete(_sample_request(privacy_scope="PRIVATE"))
    assert timeout_calls["n"] == 3

    # 3. Error 400 (no transitorio) NO se reintenta (solo 1 llamada)
    bad_calls = {"n": 0}

    def bad_request_handler(_request: httpx.Request) -> httpx.Response:
        bad_calls["n"] += 1
        return httpx.Response(400, text="Bad Request")

    adapter_400 = OpenAICompatibleAdapter(
        OpenAICompatibleConfig(base_url="https://api.example.com", max_retries=2),
        transport=httpx.MockTransport(bad_request_handler),
        sleep_fn=lambda _: None,
    )
    with pytest.raises(RuntimeError, match="HTTP 400"):
        adapter_400.chat_complete(_sample_request(privacy_scope="PRIVATE"))
    assert bad_calls["n"] == 1


def test_04_fail_closed_privacy_egress_guard_blocks_before_opening_http():
    network_hits = {"count": 0}

    def forbidden_handler(_request: httpx.Request) -> httpx.Response:
        network_hits["count"] += 1
        return httpx.Response(200, json={"choices": []})

    transport = httpx.MockTransport(forbidden_handler)

    # 1. privacy_scope == "LOCAL_ONLY" hacia endpoint externo -> bloqueado ANTES de HTTP
    ext_adapter = OpenAICompatibleAdapter(
        OpenAICompatibleConfig(base_url="https://api.openai.com", offline_mode=False),
        transport=transport,
    )
    with pytest.raises(PrivacyEgressViolationError):
        ext_adapter.chat_complete(_sample_request(privacy_scope="LOCAL_ONLY"))
    with pytest.raises(PrivacyEgressViolationError):
        ext_adapter.stream_chat_complete(_sample_request(privacy_scope="LOCAL_ONLY", stream=True))

    # 2. Host engañoso (localhost.evil.com) -> NO es loopback -> bloqueado
    spoof_adapter = OpenAICompatibleAdapter(
        OpenAICompatibleConfig(base_url="http://localhost.evil.com:8080", offline_mode=False),
        transport=transport,
    )
    assert is_loopback_base_url("http://localhost.evil.com:8080") is False
    assert is_loopback_base_url("http://[::1]:11434") is True
    with pytest.raises(PrivacyEgressViolationError):
        spoof_adapter.chat_complete(_sample_request(privacy_scope="LOCAL_ONLY"))

    # 3. offline_mode=True hacia endpoint externo incluso con privacy_scope="PRIVATE" -> bloqueado
    offline_ext = OpenAICompatibleAdapter(
        OpenAICompatibleConfig(base_url="https://inference.cloud.example", offline_mode=True),
        transport=transport,
    )
    with pytest.raises(PrivacyEgressViolationError):
        offline_ext.chat_complete(_sample_request(privacy_scope="PRIVATE"))
    with pytest.raises(PrivacyEgressViolationError):
        offline_ext.stream_chat_complete(_sample_request(privacy_scope="PRIVATE", stream=True))

    # Confirmar 0 conexiones HTTP intentadas
    assert network_hits["count"] == 0
