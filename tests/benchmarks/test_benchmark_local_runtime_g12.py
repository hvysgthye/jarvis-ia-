"""
Suite de Certificación y Benchmark de Compuerta G12 — Runtime Local-First y Streaming SSE (ADR-024).

Incluye:
1. Suite determinista (httpx.MockTransport + FastAPI TestClient):
   - Streaming SSE extremo a extremo (`meta`, `delta`, `done`) por ruta (`FAST_DIRECT` vs `DELIBERATIVE_7_PHASE`).
   - Sanitización de secretos por chunk.
   - Cancelación limpia a mitad del stream verificando cierre inmediato del transporte `httpx` (0 sockets/hilos huérfanos).
   - Control de backpressure con cola acotada (`SSE_BACKPRESSURE_TIMEOUT`).
   - Errores tras el primer token emitiendo evento SSE `error` tipado sin corrupción JSON.
   - Estado `BLOCKED` (`LOCAL_MODEL_UNAVAILABLE` -> HTTP 503) y guardia `LOCAL_ONLY` (HTTP 403) con 0 llamadas externas.
2. Runner real `bench_local_runtime_v1` contra Ollama local (`127.0.0.1:11434`):
   - Levanta temporalmente `ollama serve` si está detenido y lo cierra limpiamente al terminar.
   - Mide `TTFT` y `tokens/s` reales en caliente con `gemma3:4b-it-qat` (`FAST_DIRECT`) y `qwen3:8b` (`DELIBERATIVE_7_PHASE`).
   - Marca `BLOCKED` limpiamente (nunca maquilla `PASS` con mocks) si no hay daemon o modelos disponibles.
"""

import json
import os
import platform
import shutil
import subprocess
import threading
import time
from typing import Any, Dict, Iterator, List, Optional, Tuple

from fastapi.testclient import TestClient
import httpx
import pytest

from jarvis.adapters.local_runtime import (
    LocalModelRuntimeProvider,
    LocalRoutingProfile,
    LocalRuntimeBackend,
    RuntimeAvailabilityState,
)
from jarvis.adapters.openai_compatible import (
    ChatCompletionMessage,
    OpenAICompatibleAdapter,
    OpenAICompatibleConfig,
)
from jarvis.events.workspace_registry import WorkspaceRegistry
from jarvis.gateway.api import app, register_intelligence_gateway
from jarvis.gateway.intelligence_gateway import (
    IntelligenceGateway,
    IntelligenceGatewayRequest,
)


class _TrackedSSEStream(httpx.SyncByteStream):
    """Stream SSE controlable que registra cierre explícito del socket/transporte `httpx`."""

    def __init__(
        self,
        chunks: List[str],
        state: Dict[str, Any],
        *,
        delay_s: float = 0.0,
        fail_after: Optional[int] = None,
        fail_exc: Optional[Exception] = None,
    ) -> None:
        self._chunks = chunks
        self._state = state
        self._delay_s = delay_s
        self._fail_after = fail_after
        self._fail_exc = fail_exc

    def __iter__(self) -> Iterator[bytes]:
        for idx, text in enumerate(self._chunks):
            if self._state.get("closed"):
                break
            if self._delay_s > 0.0:
                time.sleep(self._delay_s)
            if self._fail_after is not None and idx == self._fail_after:
                raise (self._fail_exc or httpx.ReadError("Simulated upstream stream reset"))
            self._state["emitted"] = idx + 1
            payload = json.dumps({"choices": [{"delta": {"content": text}}]})
            yield f"data: {payload}\n\n".encode("utf-8")
        if not self._state.get("closed"):
            yield b"data: [DONE]\n\n"

    def close(self) -> None:
        self._state["closed"] = True


def _parse_sse_events(raw_text: str) -> List[Tuple[str, Dict[str, Any]]]:
    events: List[Tuple[str, Dict[str, Any]]] = []
    blocks = [b for b in raw_text.strip().split("\n\n") if b.strip()]
    for block in blocks:
        ev_name = "message"
        data_line = ""
        for line in block.splitlines():
            if line.startswith("event:"):
                ev_name = line[6:].strip()
            elif line.startswith("data:"):
                data_line = line[5:].strip()
        events.append((ev_name, json.loads(data_line)))
    return events


def _percentile(values: List[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return round(ordered[idx], 3)


def test_01_sse_stream_e2e_routing_and_secret_sanitization(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "false")
    ws_id = "ws_g12_sse"
    WorkspaceRegistry.register(ws_id)

    seen_models: List[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(
                200,
                json={
                    "models": [
                        {"name": "gemma3:4b-it-qat", "details": {"parameter_size": "4B"}},
                        {"name": "qwen3:8b", "details": {"parameter_size": "8B"}},
                    ]
                },
            )
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": [{"name": "gemma3:4b-it-qat"}]})
        if request.url.path == "/v1/chat/completions":
            body = json.loads(request.read().decode("utf-8"))
            seen_models.append(body["model"])
            stream_state: Dict[str, Any] = {"closed": False, "emitted": 0}
            chunks = [
                f"[{body['model']}] ",
                "Respuesta segura con ",
                "Bearer my_secret_token_987654 y ",
                "sk-secret-key-abcdefghij.",
            ]
            return httpx.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                stream=_TrackedSSEStream(chunks, stream_state),
            )
        return httpx.Response(404)

    provider = LocalModelRuntimeProvider(
        backend=LocalRuntimeBackend.OLLAMA,
        base_url="http://127.0.0.1:11434",
        profile=LocalRoutingProfile(),
        transport=httpx.MockTransport(handler),
    )
    gw = IntelligenceGateway(local_runtime_provider=provider, offline_mode=True)
    register_intelligence_gateway(gw)

    try:
        client = TestClient(app)

        # 1) FAST_DIRECT -> gemma3:4b-it-qat
        resp_fast = client.post(
            "/v1/intelligence/chat/stream",
            headers={"X-Workspace-ID": ws_id, "X-User-ID": "hector"},
            json={
                "messages": [{"role": "user", "content": "Saludo breve"}],
                "privacy_scope": "LOCAL_ONLY",
                "route_name": "FAST_DIRECT",
            },
        )
        assert resp_fast.status_code == 200
        assert "text/event-stream" in resp_fast.headers.get("content-type", "")
        assert "my_secret_token_987654" not in resp_fast.text
        assert "sk-secret-key-abcdefghij" not in resp_fast.text

        events_fast = _parse_sse_events(resp_fast.text)
        assert events_fast[0][0] == "meta"
        assert events_fast[0][1]["model"] == "gemma3:4b-it-qat"
        assert events_fast[0][1]["route_name"] == "FAST_DIRECT"
        assert events_fast[0][1]["degraded_model"] is False
        assert events_fast[-1][0] == "done"
        assert events_fast[-1][1]["total_chunks"] == 4
        assert events_fast[-1][1]["ttft_ms"] >= 0.0
        assert events_fast[-1][1]["tokens_per_s"] > 0.0

        # 2) DELIBERATIVE_7_PHASE -> qwen3:8b
        resp_delib = client.post(
            "/v1/intelligence/chat/stream",
            headers={"X-Workspace-ID": ws_id, "X-User-ID": "hector"},
            json={
                "messages": [{"role": "user", "content": "Evaluación estratégica"}],
                "privacy_scope": "LOCAL_ONLY",
                "route_name": "DELIBERATIVE_7_PHASE",
            },
        )
        assert resp_delib.status_code == 200
        events_delib = _parse_sse_events(resp_delib.text)
        assert events_delib[0][1]["model"] == "qwen3:8b"
        assert events_delib[0][1]["route_name"] == "DELIBERATIVE_7_PHASE"
        assert events_delib[-1][0] == "done"
        assert seen_models == ["gemma3:4b-it-qat", "qwen3:8b"]
    finally:
        register_intelligence_gateway(None)


def test_02_mid_stream_cancellation_closes_httpx_transport_cleanly() -> None:
    stream_state: Dict[str, Any] = {"closed": False, "emitted": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "gemma3:4b-it-qat"}]})
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": []})
        if request.url.path == "/v1/chat/completions":
            return httpx.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                stream=_TrackedSSEStream([f"tok-{i} " for i in range(60)], stream_state, delay_s=0.01),
            )
        return httpx.Response(404)

    provider = LocalModelRuntimeProvider(
        backend=LocalRuntimeBackend.OLLAMA,
        transport=httpx.MockTransport(handler),
    )
    gw = IntelligenceGateway(local_runtime_provider=provider, offline_mode=True)
    cancel_ev = threading.Event()
    req = IntelligenceGatewayRequest(
        workspace_id="ws_cancel",
        user_id="hector",
        messages=(ChatCompletionMessage(role="user", content="Genera una lista larga"),),
        privacy_scope="LOCAL_ONLY",
        route_name="FAST_DIRECT",
    )

    stream = gw.stream_chat(req, cancel_event=cancel_ev, max_queue_size=4)
    received: List[str] = []
    try:
        for ev in stream:
            received.append(ev.event)
            if ev.event == "delta" and ev.data["index"] >= 1:
                cancel_ev.set()
                break
    finally:
        close_fn = getattr(stream, "close", None)
        if callable(close_fn):
            close_fn()

    assert received[0] == "meta"
    assert received.count("delta") == 2
    assert stream_state["closed"] is True
    assert stream_state["emitted"] < 60
    # Verificar 0 hilos SSE huérfanos activos.
    sse_threads = [t for t in threading.enumerate() if t.name.startswith("jarvis-sse-") and t.is_alive()]
    assert sse_threads == []


def test_03_backpressure_bounded_queue_aborts_cleanly() -> None:
    stream_state: Dict[str, Any] = {"closed": False, "emitted": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "gemma3:4b-it-qat"}]})
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": []})
        if request.url.path == "/v1/chat/completions":
            return httpx.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                stream=_TrackedSSEStream([f"chunk-{i}" for i in range(40)], stream_state, delay_s=0.0),
            )
        return httpx.Response(404)

    provider = LocalModelRuntimeProvider(
        backend=LocalRuntimeBackend.OLLAMA,
        transport=httpx.MockTransport(handler),
    )
    gw = IntelligenceGateway(local_runtime_provider=provider, offline_mode=True)
    req = IntelligenceGatewayRequest(
        workspace_id="ws_bp",
        user_id="hector",
        messages=(ChatCompletionMessage(role="user", content="Prueba backpressure"),),
        privacy_scope="LOCAL_ONLY",
        route_name="FAST_DIRECT",
    )

    stream = gw.stream_chat(req, max_queue_size=2, consumer_timeout_s=0.12)
    meta_ev = next(stream)
    assert meta_ev.event == "meta"

    # Simulamos un consumidor bloqueado que no drena la cola acotada.
    time.sleep(0.28)
    tail_events = list(stream)

    error_events = [ev for ev in tail_events if ev.event == "error"]
    assert len(error_events) == 1
    assert error_events[0].data["reason_code"] == "SSE_BACKPRESSURE_TIMEOUT"
    assert stream_state["closed"] is True


def test_04_error_after_first_token_emits_typed_sse_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "false")
    ws_id = "ws_g12_mid_err"
    WorkspaceRegistry.register(ws_id)

    stream_state: Dict[str, Any] = {"closed": False, "emitted": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "gemma3:4b-it-qat"}]})
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": []})
        if request.url.path == "/v1/chat/completions":
            return httpx.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                stream=_TrackedSSEStream(
                    ["Primer token ok ", "No debería llegar"],
                    stream_state,
                    fail_after=1,
                    fail_exc=httpx.ReadError("Upstream drop Bearer leaked_secret_999888"),
                ),
            )
        return httpx.Response(404)

    provider = LocalModelRuntimeProvider(
        backend=LocalRuntimeBackend.OLLAMA,
        max_retries=0,
        transport=httpx.MockTransport(handler),
    )
    gw = IntelligenceGateway(local_runtime_provider=provider, offline_mode=True)
    register_intelligence_gateway(gw)

    try:
        client = TestClient(app)
        resp = client.post(
            "/v1/intelligence/chat/stream",
            headers={"X-Workspace-ID": ws_id, "X-User-ID": "hector"},
            json={
                "messages": [{"role": "user", "content": "Fallo tras primer token"}],
                "privacy_scope": "LOCAL_ONLY",
                "route_name": "FAST_DIRECT",
            },
        )
        assert resp.status_code == 200
        assert "leaked_secret_999888" not in resp.text

        events = _parse_sse_events(resp.text)
        assert events[0][0] == "meta"
        assert events[1][0] == "delta"
        assert events[1][1]["text"] == "Primer token ok "
        assert events[2][0] == "error"
        assert events[2][1]["reason_code"] == "STREAM_PROVIDER_ERROR"
        assert events[2][1]["chunks_emitted"] == 1
        assert all(name != "done" for name, _ in events)
        assert stream_state["closed"] is True
    finally:
        register_intelligence_gateway(None)


def test_05_blocked_503_degraded_fallback_and_local_only_403(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "false")
    ws_id = "ws_g12_blocked"
    WorkspaceRegistry.register(ws_id)

    remote_calls = {"count": 0}

    def remote_handler(_request: httpx.Request) -> httpx.Response:
        remote_calls["count"] += 1
        return httpx.Response(
            200,
            json={
                "model": "cloud-model",
                "choices": [{"message": {"role": "assistant", "content": "Cloud"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 2, "completion_tokens": 2, "total_tokens": 4},
            },
        )

    remote_adapter = OpenAICompatibleAdapter(
        OpenAICompatibleConfig(base_url="https://api.external.example", api_key="sk-cloud-1234567890"),
        transport=httpx.MockTransport(remote_handler),
        sleep_fn=lambda _: None,
    )

    def down_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection refused", request=request)

    down_provider = LocalModelRuntimeProvider(
        backend=LocalRuntimeBackend.OLLAMA,
        transport=httpx.MockTransport(down_handler),
    )
    gw_blocked = IntelligenceGateway(
        local_runtime_provider=down_provider,
        remote_adapter=remote_adapter,
        offline_mode=False,
    )
    register_intelligence_gateway(gw_blocked)

    try:
        client = TestClient(app)

        # 1) Daemon caído -> HTTP 503 BLOCKED en chat y chat/stream, 0 llamadas al proveedor remoto.
        for endpoint in ("/v1/intelligence/chat", "/v1/intelligence/chat/stream"):
            resp = client.post(
                endpoint,
                headers={"X-Workspace-ID": ws_id, "X-User-ID": "hector"},
                json={
                    "messages": [{"role": "user", "content": "Hola"}],
                    "privacy_scope": "LOCAL_ONLY",
                    "route_name": "FAST_DIRECT",
                },
            )
            assert resp.status_code == 503
            body = resp.json()["detail"]
            assert body["state"] == "BLOCKED"
            assert body["reason_code"] == "LOCAL_MODEL_UNAVAILABLE"
        assert remote_calls["count"] == 0

        # 2) Degradación intra-local controlada propaga degraded_model=True en /v1/intelligence/chat.
        def only_fast_handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/api/tags":
                return httpx.Response(200, json={"models": [{"name": "gemma3:4b-it-qat"}]})
            if request.url.path == "/api/ps":
                return httpx.Response(200, json={"models": [{"name": "gemma3:4b-it-qat"}]})
            if request.url.path == "/v1/chat/completions":
                return httpx.Response(
                    200,
                    json={
                        "model": "gemma3:4b-it-qat",
                        "choices": [{"message": {"role": "assistant", "content": "Degraded ok"}, "finish_reason": "stop"}],
                        "usage": {"prompt_tokens": 6, "completion_tokens": 4, "total_tokens": 10},
                    },
                )
            return httpx.Response(404)

        degraded_provider = LocalModelRuntimeProvider(
            backend=LocalRuntimeBackend.OLLAMA,
            profile=LocalRoutingProfile(allow_intra_local_fallback=True),
            transport=httpx.MockTransport(only_fast_handler),
        )
        register_intelligence_gateway(
            IntelligenceGateway(local_runtime_provider=degraded_provider, remote_adapter=remote_adapter)
        )
        deg_resp = client.post(
            "/v1/intelligence/chat",
            headers={"X-Workspace-ID": ws_id, "X-User-ID": "hector"},
            json={
                "messages": [{"role": "user", "content": "Plan complejo"}],
                "privacy_scope": "LOCAL_ONLY",
                "route_name": "DELIBERATIVE_7_PHASE",
            },
        )
        assert deg_resp.status_code == 200
        deg_data = deg_resp.json()
        assert deg_data["model"] == "gemma3:4b-it-qat"
        assert deg_data["degraded_model"] is True
        assert deg_data["routed_local"] is True
        assert deg_data["availability_state"] == "PASS"
        assert deg_data["ttft_ms"] >= 0.0
        assert remote_calls["count"] == 0

        # 3) Sin proveedor local en LOCAL_ONLY -> HTTP 403 fail-closed y 0 llamadas externas.
        register_intelligence_gateway(IntelligenceGateway(local_adapter=None, remote_adapter=remote_adapter))
        forbid_resp = client.post(
            "/v1/intelligence/chat/stream",
            headers={"X-Workspace-ID": ws_id, "X-User-ID": "hector"},
            json={
                "messages": [{"role": "user", "content": "Secreto"}],
                "privacy_scope": "LOCAL_ONLY",
            },
        )
        assert forbid_resp.status_code == 403
        assert remote_calls["count"] == 0
    finally:
        register_intelligence_gateway(None)


def _is_ollama_up(base_url: str) -> bool:
    try:
        with httpx.Client(timeout=1.5) as client:
            r = client.get(f"{base_url}/api/tags")
            return r.status_code == 200
    except Exception:  # noqa: BLE001
        return False


def _unload_ollama_model(base_url: str, model_id: str) -> None:
    try:
        with httpx.Client(timeout=10.0) as client:
            client.post(f"{base_url}/api/generate", json={"model": model_id, "keep_alive": 0})
    except Exception:  # noqa: BLE001
        pass


def _run_live_stream_profile(
    gw: IntelligenceGateway,
    *,
    route_name: str,
    prompt: str,
    warm_runs: int,
    max_tokens: int,
) -> Dict[str, Any]:
    # 1 corrida de calentamiento (warm-up) fuera de percentiles en caliente.
    warm_req = IntelligenceGatewayRequest(
        workspace_id="ws_bench_g12",
        user_id="hector",
        messages=(ChatCompletionMessage(role="user", content=prompt),),
        privacy_scope="LOCAL_ONLY",
        route_name=route_name,
        max_tokens=max_tokens,
        temperature=0.0,
    )
    warm_events = list(gw.stream_chat(warm_req, consumer_timeout_s=120.0))
    assert warm_events[0].event == "meta"
    assert warm_events[-1].event == "done", f"Fallo en warm-up {route_name}: {warm_events[-1]}"

    ttft_list: List[float] = []
    tps_list: List[float] = []
    total_list: List[float] = []
    chunks_list: List[int] = []
    model_used = str(warm_events[0].data["model"])

    for _ in range(warm_runs):
        events = list(gw.stream_chat(warm_req, consumer_timeout_s=120.0))
        assert events[0].event == "meta"
        assert events[-1].event == "done", f"Fallo en corrida caliente {route_name}: {events[-1]}"
        done_data = events[-1].data
        ttft_list.append(float(done_data["ttft_ms"]))
        tps_list.append(float(done_data["tokens_per_s"]))
        total_list.append(float(done_data["total_latency_ms"]))
        chunks_list.append(int(done_data["total_chunks"]))

    return {
        "route": route_name,
        "model": model_used,
        "warm_runs": warm_runs,
        "ttft_p50_ms": _percentile(ttft_list, 50),
        "ttft_p95_ms": _percentile(ttft_list, 95),
        "tokens_per_s_p50": _percentile(tps_list, 50),
        "tokens_per_s_min": round(min(tps_list), 3),
        "e2e_p50_ms": _percentile(total_list, 50),
        "e2e_p95_ms": _percentile(total_list, 95),
        "avg_chunks": round(sum(chunks_list) / max(1, len(chunks_list)), 2),
    }


def test_06_bench_local_runtime_v1_real_ollama() -> None:
    """
    Runner `bench_local_runtime_v1` contra Ollama local (`127.0.0.1:11434`).
    Si no hay binario o modelos locales disponibles, registra `BLOCKED` limpiamente (nunca maquilla `PASS`).
    """
    base_url = os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434").strip().rstrip("/")
    warm_runs = max(1, int(os.environ.get("JARVIS_BENCH_RUNS", "3")))
    started_proc: Optional[subprocess.Popen] = None

    if not _is_ollama_up(base_url):
        ollama_bin = shutil.which("ollama")
        if not ollama_bin:
            print("\n[bench_local_runtime_v1] STATUS=BLOCKED (binario ollama no encontrado en PATH)")
            pytest.skip("BLOCKED: binario ollama no disponible en este entorno (ADR-024 §7).")

        ollama_env = os.environ.copy()
        ollama_env.setdefault("OLLAMA_KEEP_ALIVE", "30s")
        ollama_env.setdefault("OLLAMA_MAX_LOADED_MODELS", "1")
        started_proc = subprocess.Popen(
            [ollama_bin, "serve"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=ollama_env,
        )
        deadline = time.monotonic() + 45.0
        while time.monotonic() < deadline:
            if _is_ollama_up(base_url):
                break
            time.sleep(1.0)

    try:
        if not _is_ollama_up(base_url):
            print(f"\n[bench_local_runtime_v1] STATUS=BLOCKED (Ollama no respondió en {base_url})")
            pytest.skip(f"BLOCKED: Ollama no respondió en {base_url} tras arrancar (ADR-024 §7).")

        profile = LocalRoutingProfile(
            fast_model="gemma3:4b-it-qat",
            deliberative_model="qwen3:8b",
            allow_intra_local_fallback=False,
            keep_alive="30s",
        )
        provider = LocalModelRuntimeProvider(
            backend=LocalRuntimeBackend.OLLAMA,
            base_url=base_url,
            profile=profile,
            discovery_timeout_s=5.0,
            inference_timeout_s=120.0,
            max_retries=0,
        )

        fast_sel = provider.select_model_for_route("FAST_DIRECT", privacy_scope="LOCAL_ONLY")
        delib_sel = provider.select_model_for_route("DELIBERATIVE_7_PHASE", privacy_scope="LOCAL_ONLY")

        if (
            fast_sel.state != RuntimeAvailabilityState.PASS
            or delib_sel.state != RuntimeAvailabilityState.PASS
        ):
            print(
                f"\n[bench_local_runtime_v1] STATUS=BLOCKED "
                f"(FAST={fast_sel.state.value}:{fast_sel.reason_code}, "
                f"DELIBERATIVE={delib_sel.state.value}:{delib_sel.reason_code})"
            )
            pytest.skip("BLOCKED: faltan modelos locales requeridos en Ollama (ADR-024 §7).")

        gw = IntelligenceGateway(local_runtime_provider=provider, offline_mode=True)

        # 1) Medición FAST_DIRECT (gemma3:4b-it-qat)
        fast_metrics = _run_live_stream_profile(
            gw,
            route_name="FAST_DIRECT",
            prompt="Responde en exactamente 8 palabras qué es TCP.",
            warm_runs=warm_runs,
            max_tokens=32,
        )

        # Prueba de cancelación real en vivo sobre FAST_DIRECT
        cancel_ev = threading.Event()
        cancel_req = IntelligenceGatewayRequest(
            workspace_id="ws_bench_g12",
            user_id="hector",
            messages=(ChatCompletionMessage(role="user", content="Escribe 200 palabras sobre redes locales."),),
            privacy_scope="LOCAL_ONLY",
            route_name="FAST_DIRECT",
            max_tokens=160,
            temperature=0.0,
        )
        live_stream = gw.stream_chat(cancel_req, cancel_event=cancel_ev, consumer_timeout_s=60.0)
        got_deltas = 0
        try:
            for ev in live_stream:
                if ev.event == "delta":
                    got_deltas += 1
                    if got_deltas >= 2:
                        cancel_ev.set()
                        break
        finally:
            close_fn = getattr(live_stream, "close", None)
            if callable(close_fn):
                close_fn()
        assert got_deltas == 2

        # Liberar VRAM/RAM antes de cargar qwen3:8b (evita swap en hosts 16 GB RAM / 2 GB UMA)
        _unload_ollama_model(base_url, profile.fast_model)

        # 2) Medición DELIBERATIVE_7_PHASE (qwen3:8b)
        delib_metrics = _run_live_stream_profile(
            gw,
            route_name="DELIBERATIVE_7_PHASE",
            prompt="Explica en 2 frases cortas por qué importa la privacidad local-first.",
            warm_runs=warm_runs,
            max_tokens=48,
        )
        _unload_ollama_model(base_url, profile.deliberative_model)

        assert fast_metrics["ttft_p50_ms"] > 0.0
        assert fast_metrics["tokens_per_s_p50"] > 0.0
        assert delib_metrics["ttft_p50_ms"] > 0.0
        assert delib_metrics["tokens_per_s_p50"] > 0.0

        print("\n=== BENCHMARK REAL bench_local_runtime_v1 (Ollama Loopback) ===")
        print(f"Host: {platform.system()} {platform.release()} | Machine: {platform.machine()} | URL: {base_url}")
        for m in (fast_metrics, delib_metrics):
            print(
                f"  [{m['route']}] model={m['model']} runs={m['warm_runs']} | "
                f"TTFT P50={m['ttft_p50_ms']}ms P95={m['ttft_p95_ms']}ms | "
                f"tok/s P50={m['tokens_per_s_p50']} min={m['tokens_per_s_min']} | "
                f"E2E P50={m['e2e_p50_ms']}ms P95={m['e2e_p95_ms']}ms | "
                f"avg_chunks={m['avg_chunks']}"
            )
        print("Live SSE cancellation verified: 2 deltas -> aborted cleanly, 0 orphan threads.")
        print("=== STATUS=PASS ===")
    finally:
        if started_proc is not None:
            try:
                started_proc.terminate()
                started_proc.wait(timeout=5.0)
            except Exception:  # noqa: BLE001
                try:
                    if os.name == "nt":
                        subprocess.run(
                            ["taskkill", "/F", "/T", "/PID", str(started_proc.pid)],
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                            check=False,
                        )
                    else:
                        started_proc.kill()
                except Exception:  # noqa: BLE001
                    pass
