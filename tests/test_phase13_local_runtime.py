"""
Pruebas unitarias y contractuales para LocalModelRuntimeProvider (ADR-024 / Micro-paso 13.1-A).

Valida sin red real (`httpx.MockTransport`):
1. Descubrimiento de modelos en Ollama (`/api/tags` + `/api/ps`) y caché TTL determinista.
2. Descubrimiento de modelos en llama.cpp (`/health` + `/v1/models`).
3. Selección diferenciada `FAST_DIRECT` (`gemma3:4b-it-qat`) vs `DELIBERATIVE_7_PHASE` (`qwen3:8b`)
   y fabricación de `OpenAICompatibleAdapter` funcional.
4. Diferenciación exacta `PASS` vs `FAIL` vs `BLOCKED` (daemon caído, modelo faltante, contrato corrupto).
5. Degradación intra-local controlada (`allow_intra_local_fallback=True` -> `degraded_model=True`).
6. Prohibición absoluta de fallback externo / endpoints no loopback en `LOCAL_ONLY` y `offline_mode=True`.
7. Inmutabilidad AST (`@dataclass(frozen=True)`) y cero importaciones de SDKs propietarios.
"""

import ast
from dataclasses import FrozenInstanceError
from pathlib import Path
from typing import List

import httpx
import pytest

from jarvis.adapters.local_runtime import (
    LocalModelDescriptor,
    LocalModelRuntimeProvider,
    LocalModelUnavailableError,
    LocalRoutingProfile,
    LocalRuntimeBackend,
    LocalRuntimeContractError,
    LocalSelectionOutcome,
    RuntimeAvailabilityState,
)
from jarvis.adapters.openai_compatible import (
    ChatCompletionMessage,
    OpenAICompatibleAdapter,
    OpenAICompatibleRequest,
    PrivacyEgressViolationError,
)


def _ollama_transport(
    *,
    models: List[dict],
    running_models: List[dict] | None = None,
    call_log: List[str] | None = None,
) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if call_log is not None:
            call_log.append(f"{request.method} {request.url.path}")
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": models})
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": running_models or []})
        if request.url.path == "/v1/chat/completions":
            body = request.read().decode("utf-8")
            import json

            parsed = json.loads(body)
            return httpx.Response(
                200,
                json={
                    "model": parsed["model"],
                    "choices": [
                        {
                            "message": {"role": "assistant", "content": f"echo:{parsed['model']}"},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8},
                },
            )
        return httpx.Response(404, json={"error": "not found"})

    return httpx.MockTransport(handler)


def _llama_cpp_transport(
    *,
    health_status_code: int = 200,
    health_body: dict | None = None,
    models: List[dict] | None = None,
    call_log: List[str] | None = None,
) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if call_log is not None:
            call_log.append(f"{request.method} {request.url.path}")
        if request.url.path == "/health":
            return httpx.Response(health_status_code, json=health_body or {"status": "ok"})
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"object": "list", "data": models or []})
        return httpx.Response(404, json={"error": "not found"})

    return httpx.MockTransport(handler)


def test_01_ollama_discovery_and_ttl_cache() -> None:
    calls: List[str] = []
    now = [100.0]

    transport = _ollama_transport(
        models=[
            {
                "name": "gemma3:4b-it-qat",
                "details": {"parameter_size": "4.3B", "quantization_level": "Q4_0"},
            },
            {
                "name": "qwen3:8b",
                "details": {"parameter_size": "8.2B", "quantization_level": "Q4_K_M"},
            },
        ],
        running_models=[{"name": "gemma3:4b-it-qat", "context_length": 8192}],
        call_log=calls,
    )

    provider = LocalModelRuntimeProvider(
        backend=LocalRuntimeBackend.OLLAMA,
        base_url="http://127.0.0.1:11434",
        cache_ttl_s=10.0,
        transport=transport,
        clock_fn=lambda: now[0],
    )

    first = provider.discover_models()
    assert len(first) == 2
    by_id = {m.model_id: m for m in first}
    assert by_id["gemma3:4b-it-qat"].backend == LocalRuntimeBackend.OLLAMA
    assert by_id["gemma3:4b-it-qat"].parameter_size == "4.3B"
    assert by_id["gemma3:4b-it-qat"].quantization == "Q4_0"
    assert by_id["gemma3:4b-it-qat"].context_window == 8192
    assert by_id["gemma3:4b-it-qat"].loaded_in_memory is True
    assert by_id["qwen3:8b"].loaded_in_memory is False
    assert calls == ["GET /api/tags", "GET /api/ps"]

    # Dentro del TTL no vuelve a consultar red.
    now[0] = 105.0
    second = provider.discover_models()
    assert second == first
    assert len(calls) == 2

    # Tras expirar TTL refresca de nuevo.
    now[0] = 111.0
    provider.discover_models()
    assert len(calls) == 4


def test_02_llama_cpp_discovery_and_loading_blocked() -> None:
    calls: List[str] = []
    transport = _llama_cpp_transport(
        models=[
            {
                "id": "gemma3:4b-it-qat",
                "meta": {
                    "n_ctx_train": 32768,
                    "parameter_size": "4B",
                    "quantization": "Q4_0",
                },
            }
        ],
        call_log=calls,
    )

    provider = LocalModelRuntimeProvider(
        backend=LocalRuntimeBackend.LLAMA_CPP,
        base_url="http://localhost:8080",
        transport=transport,
    )
    models = provider.discover_models()
    assert len(models) == 1
    assert models[0].backend == LocalRuntimeBackend.LLAMA_CPP
    assert models[0].model_id == "gemma3:4b-it-qat"
    assert models[0].context_window == 32768
    assert models[0].loaded_in_memory is True
    assert calls == ["GET /health", "GET /v1/models"]

    # Cuando llama-server reporta 503 (loading model) debe clasificarse como BLOCKED.
    loading_provider = LocalModelRuntimeProvider(
        backend=LocalRuntimeBackend.LLAMA_CPP,
        base_url="http://127.0.0.1:8080",
        transport=_llama_cpp_transport(
            health_status_code=503,
            health_body={"status": "loading model"},
        ),
    )
    outcome = loading_provider.select_model_for_route("FAST_DIRECT", privacy_scope="LOCAL_ONLY")
    assert outcome.state == RuntimeAvailabilityState.BLOCKED
    assert outcome.reason_code == "LOCAL_MODEL_UNAVAILABLE"
    assert outcome.adapter is None


def test_03_independent_route_selection_and_adapter_factory() -> None:
    profile = LocalRoutingProfile()
    assert profile.fast_model == "gemma3:4b-it-qat"
    assert profile.deliberative_model == "qwen3:8b"
    assert profile.allow_intra_local_fallback is False
    assert profile.keep_alive == "30s"

    transport = _ollama_transport(
        models=[
            {"name": "gemma3:4b-it-qat", "details": {"parameter_size": "4B"}},
            {"name": "qwen3:8b", "details": {"parameter_size": "8B"}},
        ]
    )
    provider = LocalModelRuntimeProvider(
        backend=LocalRuntimeBackend.OLLAMA,
        profile=profile,
        transport=transport,
    )

    fast_outcome = provider.select_model_for_route("FAST_DIRECT", privacy_scope="LOCAL_ONLY")
    delib_outcome = provider.select_model_for_route("DELIBERATIVE_7_PHASE", privacy_scope="LOCAL_ONLY")

    assert fast_outcome.state == RuntimeAvailabilityState.PASS
    assert fast_outcome.selected_model == "gemma3:4b-it-qat"
    assert fast_outcome.degraded_model is False
    assert isinstance(fast_outcome.adapter, OpenAICompatibleAdapter)
    assert fast_outcome.adapter.config.offline_mode is True

    assert delib_outcome.state == RuntimeAvailabilityState.PASS
    assert delib_outcome.selected_model == "qwen3:8b"
    assert delib_outcome.degraded_model is False
    assert isinstance(delib_outcome.adapter, OpenAICompatibleAdapter)
    assert delib_outcome.adapter.config.model == "qwen3:8b"

    # El adaptador fabricado ejecuta inferencia real contra el transporte inyectado.
    resp = delib_outcome.adapter.chat_complete(
        OpenAICompatibleRequest(
            messages=(ChatCompletionMessage(role="user", content="Analiza el plan."),),
            privacy_scope="LOCAL_ONLY",
        )
    )
    assert resp.model == "qwen3:8b"
    assert resp.content == "echo:qwen3:8b"


def test_04_pass_vs_fail_vs_blocked_differentiation() -> None:
    # 1) BLOCKED: daemon local caído (ConnectError).
    def down_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection refused", request=request)

    down_provider = LocalModelRuntimeProvider(
        backend=LocalRuntimeBackend.OLLAMA,
        transport=httpx.MockTransport(down_handler),
    )
    blocked_outcome = down_provider.select_model_for_route("FAST_DIRECT", privacy_scope="LOCAL_ONLY")
    assert blocked_outcome.state == RuntimeAvailabilityState.BLOCKED
    assert blocked_outcome.selected_model is None
    assert blocked_outcome.reason_code == "LOCAL_MODEL_UNAVAILABLE"
    assert blocked_outcome.adapter is None

    with pytest.raises(LocalModelUnavailableError) as exc_info:
        down_provider.require_adapter_for_route("FAST_DIRECT", privacy_scope="LOCAL_ONLY")
    assert exc_info.value.reason_code == "LOCAL_MODEL_UNAVAILABLE"

    # 2) FAIL: servidor local responde con esquema corrupto / HTTP 500.
    def corrupt_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<<<NOT JSON>>>")

    corrupt_provider = LocalModelRuntimeProvider(
        backend=LocalRuntimeBackend.OLLAMA,
        transport=httpx.MockTransport(corrupt_handler),
    )
    fail_outcome = corrupt_provider.select_model_for_route("FAST_DIRECT", privacy_scope="LOCAL_ONLY")
    assert fail_outcome.state == RuntimeAvailabilityState.FAIL
    assert fail_outcome.selected_model is None
    assert fail_outcome.reason_code == "LOCAL_RUNTIME_CONTRACT_FAILURE"
    assert fail_outcome.adapter is None

    with pytest.raises(LocalRuntimeContractError):
        corrupt_provider.require_adapter_for_route("FAST_DIRECT", privacy_scope="LOCAL_ONLY")

    # 3) FAIL: ruta cognitiva inválida.
    invalid_route = down_provider.select_model_for_route("UNKNOWN_ROUTE", privacy_scope="LOCAL_ONLY")
    assert invalid_route.state == RuntimeAvailabilityState.FAIL
    assert invalid_route.reason_code == "INVALID_COGNITIVE_ROUTE"


def test_05_controlled_intra_local_degradation() -> None:
    # Solo está instalado el modelo rápido, falta el deliberativo (qwen3:8b).
    transport = _ollama_transport(
        models=[{"name": "gemma3:4b-it-qat", "details": {"parameter_size": "4B"}}],
        running_models=[{"name": "gemma3:4b-it-qat"}],
    )

    # Con allow_intra_local_fallback=False (default) -> BLOCKED.
    strict_provider = LocalModelRuntimeProvider(
        backend=LocalRuntimeBackend.OLLAMA,
        profile=LocalRoutingProfile(allow_intra_local_fallback=False),
        transport=transport,
    )
    strict_outcome = strict_provider.select_model_for_route("DELIBERATIVE_7_PHASE", privacy_scope="LOCAL_ONLY")
    assert strict_outcome.state == RuntimeAvailabilityState.BLOCKED
    assert strict_outcome.degraded_model is False
    assert strict_outcome.reason_code == "LOCAL_MODEL_UNAVAILABLE"
    assert strict_outcome.adapter is None

    # Con allow_intra_local_fallback=True -> PASS con degraded_model=True y adapter local.
    degradable_provider = LocalModelRuntimeProvider(
        backend=LocalRuntimeBackend.OLLAMA,
        profile=LocalRoutingProfile(allow_intra_local_fallback=True),
        transport=transport,
    )
    degraded_outcome = degradable_provider.select_model_for_route("DELIBERATIVE_7_PHASE", privacy_scope="LOCAL_ONLY")
    assert degraded_outcome.state == RuntimeAvailabilityState.PASS
    assert degraded_outcome.selected_model == "gemma3:4b-it-qat"
    assert degraded_outcome.degraded_model is True
    assert degraded_outcome.reason_code == "INTRA_LOCAL_FALLBACK"
    assert degraded_outcome.adapter is not None
    assert degraded_outcome.adapter.config.model == "gemma3:4b-it-qat"

    # Si no hay ningún modelo local en el daemon, incluso con allow_intra_local_fallback=True -> BLOCKED.
    empty_provider = LocalModelRuntimeProvider(
        backend=LocalRuntimeBackend.OLLAMA,
        profile=LocalRoutingProfile(allow_intra_local_fallback=True),
        transport=_ollama_transport(models=[]),
    )
    empty_outcome = empty_provider.select_model_for_route("DELIBERATIVE_7_PHASE", privacy_scope="LOCAL_ONLY")
    assert empty_outcome.state == RuntimeAvailabilityState.BLOCKED
    assert empty_outcome.degraded_model is False


def test_06_loopback_enforcement_and_no_external_fallback_in_local_only() -> None:
    network_called = False

    def fail_if_called(request: httpx.Request) -> httpx.Response:
        nonlocal network_called
        network_called = True
        return httpx.Response(200, json={})

    # Rechazo fail-closed en constructor ante endpoint no loopback.
    with pytest.raises(PrivacyEgressViolationError):
        LocalModelRuntimeProvider(
            backend=LocalRuntimeBackend.OLLAMA,
            base_url="https://api.openai.com",
            transport=httpx.MockTransport(fail_if_called),
        )
    assert network_called is False

    with pytest.raises(PrivacyEgressViolationError):
        LocalModelRuntimeProvider(
            backend=LocalRuntimeBackend.LLAMA_CPP,
            base_url="http://192.168.1.99:8080",
            transport=httpx.MockTransport(fail_if_called),
        )
    assert network_called is False

    # Rechazo fail-closed al intentar fallback externo bajo LOCAL_ONLY u offline_mode=True.
    provider = LocalModelRuntimeProvider(
        backend=LocalRuntimeBackend.OLLAMA,
        base_url="http://[::1]:11434",
        transport=httpx.MockTransport(fail_if_called),
    )
    with pytest.raises(PrivacyEgressViolationError):
        provider.select_model_for_route(
            "FAST_DIRECT",
            privacy_scope="LOCAL_ONLY",
            external_fallback_url="https://remote-llm.example.com",
        )
    assert network_called is False

    with pytest.raises(PrivacyEgressViolationError):
        provider.select_model_for_route(
            "FAST_DIRECT",
            privacy_scope="PRIVATE",
            offline_mode=True,
            external_fallback_url="https://remote-llm.example.com",
        )
    assert network_called is False

    # Incluso en PRIVATE con offline_mode=False, el fallback externo silencioso está prohibido (FAIL).
    no_silent_outcome = provider.select_model_for_route(
        "FAST_DIRECT",
        privacy_scope="PRIVATE",
        offline_mode=False,
        external_fallback_url="https://remote-llm.example.com",
    )
    assert no_silent_outcome.state == RuntimeAvailabilityState.FAIL
    assert no_silent_outcome.reason_code == "SILENT_EXTERNAL_FALLBACK_FORBIDDEN"
    assert network_called is False


def test_07_ast_immutability_and_zero_proprietary_sdks() -> None:
    source_path = (
        Path(__file__).resolve().parents[1] / "codigo" / "jarvis" / "adapters" / "local_runtime.py"
    )
    tree = ast.parse(source_path.read_text(encoding="utf-8"))

    # Verificar que no existan importaciones de SDKs propietarios prohibidos.
    forbidden = {"openai", "anthropic", "ollama", "llama_cpp"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                assert root not in forbidden, f"SDK propietario prohibido importado: {alias.name}"
        elif isinstance(node, ast.ImportFrom) and node.module:
            root = node.module.split(".")[0]
            assert root not in forbidden, f"SDK propietario prohibido importado: {node.module}"

    # Verificar que toda clase decorada con @dataclass tenga frozen=True.
    dataclass_count = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            for dec in node.decorator_list:
                if isinstance(dec, ast.Call) and isinstance(dec.func, ast.Name) and dec.func.id == "dataclass":
                    dataclass_count += 1
                    frozen_kw = [kw for kw in dec.keywords if kw.arg == "frozen"]
                    assert frozen_kw and isinstance(frozen_kw[0].value, ast.Constant) and frozen_kw[0].value.value is True, (
                        f"La dataclass {node.name} debe ser @dataclass(frozen=True)."
                    )
                elif isinstance(dec, ast.Name) and dec.id == "dataclass":
                    raise AssertionError(f"La dataclass {node.name} carece de frozen=True.")
    assert dataclass_count == 3

    # Verificar inmutabilidad en tiempo de ejecución.
    desc = LocalModelDescriptor(model_id="gemma3:4b-it-qat", backend=LocalRuntimeBackend.OLLAMA)
    profile = LocalRoutingProfile()
    outcome = LocalSelectionOutcome(
        state=RuntimeAvailabilityState.BLOCKED,
        selected_model=None,
        backend=LocalRuntimeBackend.OLLAMA,
        reason_code="LOCAL_MODEL_UNAVAILABLE",
    )
    with pytest.raises(FrozenInstanceError):
        desc.model_id = "other"  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        profile.fast_model = "other"  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        outcome.degraded_model = True  # type: ignore[misc]
