"""
Pruebas contractuales Fase D: GeminiAdapter, OllamaAdapter (/api/chat + tools + stream)
y ModelRouter (failover, CircuitBreaker, recorte de contexto y costes por workspace).
"""

import json
import httpx
import pytest

from jarvis.adapters import (
    ChatMessage,
    GeminiAdapter,
    LLMRequest,
    ModelRouter,
    OllamaAdapter,
    ToolCallRequest,
    ToolDefinition,
)
from jarvis.bootstrap.configuration import SystemConfiguration


def test_gemini_adapter_tool_calling_multiturn_and_cost():
    captured_payloads = []
    captured_headers = []

    def _handler(request: httpx.Request) -> httpx.Response:
        captured_headers.append(dict(request.headers))
        captured_payloads.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"text": "Consultando archivo..."},
                                {
                                    "functionCall": {
                                        "name": "read_file",
                                        "args": {"path": "README.md"},
                                    }
                                },
                            ]
                        },
                        "finishReason": "STOP",
                    }
                ],
                "usageMetadata": {
                    "promptTokenCount": 120,
                    "candidatesTokenCount": 30,
                    "totalTokenCount": 150,
                },
            },
        )

    adapter = GeminiAdapter(
        api_key="AIzaDummySecret123",
        default_model="gemini-2.5-flash",
        transport=httpx.MockTransport(_handler),
    )

    tool_def = ToolDefinition(
        name="read_file",
        description="Lee un archivo en el workspace",
        parameters_schema={"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
    )
    req = LLMRequest(
        prompt="Lee el README",
        system_instruction="Eres un asistente técnico.",
        messages=(
            ChatMessage(role="user", content="Lee README.md"),
            ChatMessage(
                role="assistant",
                content="",
                tool_calls=(ToolCallRequest(call_id="c1", name="ping", arguments={"ok": True}),),
            ),
            ChatMessage(role="tool", name="ping", content='{"status": "ok"}'),
        ),
        tools=(tool_def,),
        workspace_id="ws_gem",
    )

    resp = adapter.generate(req)
    assert resp.success is True
    assert resp.provider_name == "gemini_api"
    assert resp.finish_reason == "tool_calls"
    assert len(resp.tool_calls) == 1
    assert resp.tool_calls[0].name == "read_file"
    assert dict(resp.tool_calls[0].arguments) == {"path": "README.md"}
    assert resp.usage_tokens["total_tokens"] == 150
    assert resp.estimated_cost_usd > 0.0

    # Validar cabecera segura y formato Gemini v1beta
    assert captured_headers[0]["x-goog-api-key"] == "AIzaDummySecret123"
    sent = captured_payloads[0]
    assert sent["systemInstruction"]["parts"][0]["text"] == "Eres un asistente técnico."
    assert sent["tools"][0]["functionDeclarations"][0]["name"] == "read_file"
    assert sent["contents"][2]["parts"][0]["functionResponse"]["name"] == "ping"


def test_gemini_adapter_retries_transient_503_and_streams_sse():
    attempts = {"count": 0}

    def _handler(request: httpx.Request) -> httpx.Response:
        if "streamGenerateContent" in str(request.url):
            sse = (
                'data: {"candidates":[{"content":{"parts":[{"text":"Hola "}]}}]}\n\n'
                'data: {"candidates":[{"content":{"parts":[{"text":"JARVIS"}]}}]}\n\n'
            )
            return httpx.Response(200, text=sse)
        attempts["count"] += 1
        if attempts["count"] == 1:
            return httpx.Response(503, text="Service Unavailable")
        return httpx.Response(
            200,
            json={
                "candidates": [{"content": {"parts": [{"text": "Recuperado"}]}}],
                "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 5, "totalTokenCount": 15},
            },
        )

    adapter = GeminiAdapter(
        api_key="AIzaDummyRetry",
        max_retries=1,
        retry_delay=0.0,
        transport=httpx.MockTransport(_handler),
    )

    resp = adapter.generate(LLMRequest(prompt="Ping"))
    assert resp.success is True
    assert resp.text_output == "Recuperado"
    assert attempts["count"] == 2

    chunks = list(adapter.generate_stream(LLMRequest(prompt="Saluda", stream=True)))
    assert "".join(chunks) == "Hola JARVIS"


def test_ollama_adapter_chat_tools_and_ndjson_stream():
    urls_called = []

    def _handler(request: httpx.Request) -> httpx.Response:
        urls_called.append(str(request.url))
        body = json.loads(request.content.decode("utf-8"))
        if body.get("stream"):
            ndjson = (
                json.dumps({"message": {"content": "Parte 1 "}, "done": False}) + "\n"
                + json.dumps({"message": {"content": "Parte 2"}, "done": True}) + "\n"
            )
            return httpx.Response(200, text=ndjson)
        return httpx.Response(
            200,
            json={
                "message": {
                    "role": "assistant",
                    "content": "Llamando herramienta",
                    "tool_calls": [
                        {"function": {"name": "search_files", "arguments": {"pattern": "*.py"}}}
                    ],
                },
                "prompt_eval_count": 40,
                "eval_count": 12,
            },
        )

    adapter = OllamaAdapter(
        host_url="http://localhost:11434",
        default_model="llama3",
        transport=httpx.MockTransport(_handler),
    )
    req = LLMRequest(
        prompt="Busca archivos py",
        messages=(ChatMessage(role="user", content="Busca archivos py"),),
        tools=(ToolDefinition(name="search_files", description="Busca archivos"),),
    )
    resp = adapter.generate(req)
    assert resp.success is True
    assert urls_called[0].endswith("/api/chat")
    assert len(resp.tool_calls) == 1
    assert resp.tool_calls[0].name == "search_files"
    assert dict(resp.tool_calls[0].arguments) == {"pattern": "*.py"}
    assert resp.usage_tokens["total_tokens"] == 52
    assert resp.estimated_cost_usd == 0.0

    chunks = list(adapter.generate_stream(req))
    assert "".join(chunks) == "Parte 1 Parte 2"


def test_model_router_failover_circuit_breaker_context_trim_and_workspace_usage():
    gemini_calls = {"n": 0}
    ollama_prompts = []

    def _gemini_fail(request: httpx.Request) -> httpx.Response:
        gemini_calls["n"] += 1
        return httpx.Response(503, text="Gemini overloaded")

    def _ollama_ok(request: httpx.Request) -> httpx.Response:
        ollama_prompts.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            json={
                "message": {"role": "assistant", "content": "Respondido por Ollama fallback"},
                "prompt_eval_count": 25,
                "eval_count": 10,
            },
        )

    gemini = GeminiAdapter(
        api_key="AIzaTest",
        max_retries=0,
        transport=httpx.MockTransport(_gemini_fail),
    )
    ollama = OllamaAdapter(
        host_url="http://localhost:11434",
        max_retries=0,
        transport=httpx.MockTransport(_ollama_ok),
    )
    router = ModelRouter(
        adapters=[gemini, ollama],
        max_context_tokens=256,
        failure_threshold=2,
        reset_timeout_seconds=60.0,
    )

    long_messages = tuple(
        ChatMessage(role="user" if i % 2 == 0 else "assistant", content=f"Mensaje {i} " + ("x" * 160))
        for i in range(10)
    )
    req = LLMRequest(prompt="Resumen", messages=long_messages, max_tokens=64, workspace_id="ws_alpha")

    # Llamadas 1 y 2: Gemini falla -> Ollama responde (failover), en la 2da abre el CircuitBreaker
    r1 = router.generate(req)
    assert r1.success is True
    assert r1.provider_name == "ollama_local"
    assert len(ollama_prompts[0]["messages"]) < len(long_messages)

    r2 = router.generate(req)
    assert r2.success is True

    # Llamada 3: CircuitBreaker de Gemini ya esta OPEN -> va directo a Ollama sin llamar a Gemini
    calls_before = gemini_calls["n"]
    r3 = router.generate(LLMRequest(prompt="Directo", workspace_id="ws_beta"))
    assert r3.success is True
    assert gemini_calls["n"] == calls_before

    usage_alpha = router.get_workspace_usage("ws_alpha")
    usage_beta = router.get_workspace_usage("ws_beta")
    assert usage_alpha["calls"] == 2
    assert usage_alpha["failovers"] == 2
    assert usage_alpha["total_tokens"] == 70
    assert usage_beta["calls"] == 1
    assert usage_beta["total_tokens"] == 35


def test_configuration_rejects_retired_providers():
    cfg_openai = SystemConfiguration(environment="production", infrastructure_mode="real", llm_provider="openai")
    with pytest.raises(ValueError, match="retirado"):
        cfg_openai.validate_production_readiness()

    cfg_anthropic = SystemConfiguration(environment="production", infrastructure_mode="real", llm_provider="anthropic")
    with pytest.raises(ValueError, match="retirado"):
        cfg_anthropic.validate_production_readiness()
