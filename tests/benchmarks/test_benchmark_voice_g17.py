"""
Suite de Certificación y Benchmark de Compuerta G17: Pipeline Local de Voz Continua Offline (ADR-028 / GATE-014).

Valida:
1. 10 ciclos consecutivos de *barge-in* propagados al stream SSE con `0` hilos `jarvis-sse-*`,
   `0` streams y `0` sockets huérfanos, más limpieza total del búfer PCM en RAM.
2. Endpoints protegidos bajo `ADR-012` (`JARVIS_AUTH_ENABLED=true`):
   `GET /v1/intelligence/voice/status`, `POST /v1/intelligence/voice/turn` y `POST /v1/intelligence/voice/barge-in`,
   verificando `401` sin token, `503 BLOCKED` real cuando faltan binarios/pesos, `403` ante fuga `LOCAL_ONLY`
   y `200 PASS` con loopback PCM local.
3. Benchmark `bench_voice_pipeline_v1`: `wake_to_listen_ms`, `stt_latency_ms`, `tts_first_audio_ms`,
   `voice_e2e_first_audio_ms`, `barge_in_stop_ms`, tasa de falsas activaciones wake-word y huella RAM.
"""

import base64
import math
import threading
import time
import tracemalloc
from typing import Any, Dict, List, Optional

from fastapi.testclient import TestClient
import httpx
import pytest

from jarvis.adapters.openai_compatible import OpenAICompatibleAdapter, OpenAICompatibleConfig
from jarvis.events.workspace_registry import WorkspaceRegistry
from jarvis.gateway.api import (
    app,
    get_container,
    register_intelligence_gateway,
    register_voice_pipeline,
)
from jarvis.gateway.intelligence_gateway import IntelligenceGateway
from jarvis.resilience.rate_limiter import RateLimiter
from jarvis.security.contracts import Role, UserIdentity
from jarvis.security.rbac import RBACManager
from jarvis.voice import (
    LocalVoicePipeline,
    LoopbackPCMTestingVoiceProvider,
    PiperTTSProvider,
    VoicePipelineState,
    WhisperCppSTTProvider,
    generate_pcm_tone_frame,
)


class _FakeSessionManager:
    def __init__(self, tokens: Dict[str, UserIdentity]) -> None:
        self._tokens = dict(tokens)

    def validate_session(self, token: str) -> Optional[UserIdentity]:
        return self._tokens.get(token)


class _FakeContainer:
    def __init__(self, session_mgr: _FakeSessionManager, rbac: RBACManager) -> None:
        self._services: Dict[str, Any] = {
            "SessionManager": session_mgr,
            "RBACManager": rbac,
        }

    def resolve(self, token: str) -> Any:
        if token not in self._services:
            raise KeyError(token)
        return self._services[token]


def _percentile(values: List[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    k = (len(ordered) - 1) * (p / 100.0)
    lo = math.floor(k)
    hi = math.ceil(k)
    if lo == hi:
        return ordered[int(k)]
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (k - lo)


def test_01_g17_ten_consecutive_barge_in_cycles_zero_orphan_threads_or_sockets() -> None:
    closed_streams = 0
    closed_lock = threading.Lock()

    class _InterruptibleSSEStream(httpx.SyncByteStream):
        def __init__(self) -> None:
            self._closed = threading.Event()

        def __iter__(self):
            clauses = [
                "Primera clausula de respuesta local. ",
                "Segunda clausula extensa que sera interrumpida por barge in. ",
                "Tercera clausula que nunca deberia reproducirse. ",
                "Cuarta clausula descartada tras cancelacion. ",
            ]
            for cl in clauses:
                if self._closed.is_set():
                    break
                payload = f'data: {{"choices":[{{"delta":{{"content":"{cl}"}}}}]}}\n\n'.encode("utf-8")
                yield payload
                time.sleep(0.015)
            if not self._closed.is_set():
                yield b"data: [DONE]\n\n"

        def close(self) -> None:
            nonlocal closed_streams
            if not self._closed.is_set():
                self._closed.set()
                with closed_lock:
                    closed_streams += 1

    def _stream_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            stream=_InterruptibleSSEStream(),
            headers={"Content-Type": "text/event-stream"},
        )

    adapter = OpenAICompatibleAdapter(
        OpenAICompatibleConfig(base_url="http://127.0.0.1:11434", model="gemma3:4b-it-qat"),
        transport=httpx.MockTransport(_stream_handler),
    )
    gw = IntelligenceGateway(local_adapter=adapter, offline_mode=True)
    loopback = LoopbackPCMTestingVoiceProvider(synth_chunk_delay_s=0.02)
    pipeline = LocalVoicePipeline(stt_provider=loopback, tts_provider=loopback)

    sse_threads_before = {t.name for t in threading.enumerate() if t.name.startswith("jarvis-sse-")}
    barge_stop_latencies: List[float] = []

    for i in range(10):
        frame = generate_pcm_tone_frame(
            duration_ms=30.0,
            amplitude=0.45,
            wake_hint="jarvis",
            transcript_hint=f"Explicame la arquitectura ciclo {i}",
        )
        triggered_once = threading.Event()

        def _on_chunk(_chunk) -> None:
            if not triggered_once.is_set():
                triggered_once.set()
                _, stop_ms = pipeline.trigger_barge_in()
                barge_stop_latencies.append(stop_ms)

        tel = pipeline.run_turn(
            workspace_id="ws_voice_g17",
            user_id="hector",
            pcm_frames=(frame,),
            gateway=gw,
            privacy_scope="LOCAL_ONLY",
            route_name="FAST_DIRECT",
            on_audio_chunk=_on_chunk,
        )
        assert tel.interrupted_by_barge_in is True
        assert tel.final_state == VoicePipelineState.INTERRUPTED
        assert pipeline.active_turns_count == 0
        assert pipeline.status().volatile_ram_buffer_bytes == 0

    # Esperar breve margen para confirmar 0 hilos jarvis-sse-* huérfanos
    time.sleep(0.05)
    sse_threads_after = {t.name for t in threading.enumerate() if t.name.startswith("jarvis-sse-")}
    assert sse_threads_after - sse_threads_before == set()
    assert closed_streams == 10
    assert len(barge_stop_latencies) == 10


def test_02_g17_voice_endpoints_adr012_blocked_503_and_local_only_403(monkeypatch: pytest.MonkeyPatch) -> None:
    ws = "ws_voice_api_g17"
    WorkspaceRegistry.register(ws)

    tokens = {
        "tok_voice_admin": UserIdentity(
            user_id="hector",
            username="hector_voice",
            role=Role.ADMIN,
            permissions=["read", "execute", "approve", "audit"],
            metadata={"workspaces": [ws]},
        )
    }
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "true")
    monkeypatch.setattr(
        "jarvis.gateway.api.get_rate_limiter",
        lambda: RateLimiter(max_calls_per_window=500, window_seconds=60.0),
    )
    app.dependency_overrides[get_container] = lambda: _FakeContainer(_FakeSessionManager(tokens), RBACManager())

    headers = {
        "Authorization": "Bearer tok_voice_admin",
        "X-Workspace-ID": ws,
        "X-User-ID": "hector",
    }
    sample_pcm_b64 = base64.b64encode(generate_pcm_tone_frame(amplitude=0.45).samples_bytes).decode("ascii")

    try:
        client = TestClient(app)

        # 1. Sin Bearer -> 401
        assert client.get("/v1/intelligence/voice/status", headers={"X-Workspace-ID": ws}).status_code == 401

        # 2. Adaptadores reales sin binarios/pesos -> status=BLOCKED y turn=HTTP 503
        real_blocked_pipe = LocalVoicePipeline(
            stt_provider=WhisperCppSTTProvider(binary_path="/missing/whisper", model_path="/missing/model.bin"),
            tts_provider=PiperTTSProvider(binary_path="/missing/piper", voice_model_path="/missing/voice.onnx"),
        )
        register_voice_pipeline(real_blocked_pipe)

        r_st_blk = client.get("/v1/intelligence/voice/status", headers=headers)
        assert r_st_blk.status_code == 200
        assert r_st_blk.json()["availability"] == "BLOCKED"

        local_adapter = OpenAICompatibleAdapter(
            OpenAICompatibleConfig(base_url="http://127.0.0.1:11434", model="gemma3:4b-it-qat"),
            transport=httpx.MockTransport(
                lambda _req: httpx.Response(
                    200,
                    content=b'data: {"choices":[{"delta":{"content":"Listo en local."}}]}\n\ndata: [DONE]\n\n',
                    headers={"Content-Type": "text/event-stream"},
                )
            ),
        )
        register_intelligence_gateway(IntelligenceGateway(local_adapter=local_adapter, offline_mode=True))

        r_turn_blk = client.post(
            "/v1/intelligence/voice/turn",
            headers=headers,
            json={"pcm_base64": sample_pcm_b64, "wake_hint": "jarvis", "transcript_hint": "Hola"},
        )
        assert r_turn_blk.status_code == 503
        assert r_turn_blk.json()["detail"]["state"] == "BLOCKED"
        assert r_turn_blk.json()["detail"]["reason_code"] == "LOCAL_VOICE_MODEL_UNAVAILABLE"

        # 3. Con loopback PCM local pero Gateway solo remoto -> HTTP 403 LOCAL_ONLY
        loopback = LoopbackPCMTestingVoiceProvider()
        register_voice_pipeline(LocalVoicePipeline(stt_provider=loopback, tts_provider=loopback))
        remote_adapter = OpenAICompatibleAdapter(
            OpenAICompatibleConfig(base_url="https://api.external.invalid", api_key="sk-ext-123456", model="ext"),
            transport=httpx.MockTransport(lambda _req: httpx.Response(200, json={})),
        )
        register_intelligence_gateway(IntelligenceGateway(local_adapter=None, remote_adapter=remote_adapter))

        r_turn_403 = client.post(
            "/v1/intelligence/voice/turn",
            headers=headers,
            json={"pcm_base64": sample_pcm_b64, "wake_hint": "jarvis", "privacy_scope": "LOCAL_ONLY"},
        )
        assert r_turn_403.status_code == 403

        # 4. Con loopback PCM + Gateway loopback local -> 200 PASS + barge-in endpoint 200
        register_intelligence_gateway(IntelligenceGateway(local_adapter=local_adapter, offline_mode=True))
        r_st_ok = client.get("/v1/intelligence/voice/status", headers=headers)
        assert r_st_ok.status_code == 200 and r_st_ok.json()["availability"] == "PASS"

        r_turn_ok = client.post(
            "/v1/intelligence/voice/turn",
            headers=headers,
            json={
                "pcm_base64": sample_pcm_b64,
                "wake_hint": "jarvis",
                "transcript_hint": "Confirmacion de voz local",
                "privacy_scope": "LOCAL_ONLY",
            },
        )
        assert r_turn_ok.status_code == 200, r_turn_ok.text
        body = r_turn_ok.json()
        assert body["availability_status"] == "PASS"
        assert body["routed_local"] is True
        assert body["clauses_synthesized"] >= 1

        r_bi = client.post("/v1/intelligence/voice/barge-in", headers=headers, json={})
        assert r_bi.status_code == 200
        assert "barge_in_stop_ms" in r_bi.json()
    finally:
        app.dependency_overrides.pop(get_container, None)
        register_voice_pipeline(None)
        register_intelligence_gateway(None)


def test_03_bench_voice_pipeline_v1_metrics() -> None:
    def _sse_handler(_request: httpx.Request) -> httpx.Response:
        sse = (
            'data: {"choices":[{"delta":{"content":"Sistema verificado localmente. "}}]}\n\n'
            'data: {"choices":[{"delta":{"content":"Cero datos enviados fuera del dispositivo."}}]}\n\n'
            "data: [DONE]\n\n"
        ).encode("utf-8")
        return httpx.Response(200, content=sse, headers={"Content-Type": "text/event-stream"})

    adapter = OpenAICompatibleAdapter(
        OpenAICompatibleConfig(base_url="http://127.0.0.1:11434", model="gemma3:4b-it-qat"),
        transport=httpx.MockTransport(_sse_handler),
    )
    gw = IntelligenceGateway(local_adapter=adapter, offline_mode=True)
    loopback = LoopbackPCMTestingVoiceProvider()
    pipeline = LocalVoicePipeline(stt_provider=loopback, tts_provider=loopback)

    wake_ms: List[float] = []
    stt_ms: List[float] = []
    tts_first_ms: List[float] = []
    e2e_first_ms: List[float] = []
    barge_ms: List[float] = []

    tracemalloc.start()
    for i in range(20):
        frame = generate_pcm_tone_frame(
            duration_ms=30.0,
            amplitude=0.45,
            wake_hint="jarvis",
            transcript_hint=f"Consulta local de voz numero {i}",
        )
        tel = pipeline.run_turn(
            workspace_id="ws_bench_voice",
            user_id="hector",
            pcm_frames=(frame,),
            gateway=gw,
            privacy_scope="LOCAL_ONLY",
            route_name="FAST_DIRECT",
        )
        assert tel.availability_status.value == "PASS"
        wake_ms.append(tel.wake_to_listen_ms)
        stt_ms.append(tel.stt_latency_ms)
        tts_first_ms.append(tel.tts_first_audio_ms)
        e2e_first_ms.append(tel.voice_e2e_first_audio_ms)

    # Falsas activaciones sobre 20 frames de silencio/palabras no-wake
    false_triggers = 0
    for i in range(20):
        neg = generate_pcm_tone_frame(
            duration_ms=30.0,
            amplitude=0.0 if i % 2 == 0 else 0.35,
            wake_hint=None if i % 2 == 0 else "ruido_ambiente",
        )
        detected, _ = pipeline.wake_detector.detect((neg,))
        if detected:
            false_triggers += 1
    false_trigger_rate = (false_triggers / 20.0) * 100.0

    # 10 mediciones de barge_in_stop_ms
    loopback_slow = LoopbackPCMTestingVoiceProvider(synth_chunk_delay_s=0.015)
    pipe_bi = LocalVoicePipeline(stt_provider=loopback_slow, tts_provider=loopback_slow)
    for i in range(10):
        frame = generate_pcm_tone_frame(amplitude=0.45, wake_hint="jarvis", transcript_hint=f"Barge {i}")
        done_bi = threading.Event()

        def _trigger(_chunk) -> None:
            if not done_bi.is_set():
                done_bi.set()
                _, ms = pipe_bi.trigger_barge_in()
                barge_ms.append(ms)

        pipe_bi.run_turn(
            workspace_id="ws_bench_voice",
            user_id="hector",
            pcm_frames=(frame,),
            gateway=gw,
            privacy_scope="LOCAL_ONLY",
            on_audio_chunk=_trigger,
        )

    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    peak_ram_mb = peak_bytes / (1024.0 * 1024.0)

    print("\n=== BENCHMARK bench_voice_pipeline_v1 (G17 / ADR-028 — Loopback PCM Local) ===")
    print(f"wake_to_listen_ms (n=20):       P50={_percentile(wake_ms, 50):.4f} ms | P95={_percentile(wake_ms, 95):.4f} ms")
    print(f"stt_latency_ms (n=20):          P50={_percentile(stt_ms, 50):.4f} ms | P95={_percentile(stt_ms, 95):.4f} ms")
    print(f"tts_first_audio_ms (n=20):      P50={_percentile(tts_first_ms, 50):.3f} ms | P95={_percentile(tts_first_ms, 95):.3f} ms")
    print(f"voice_e2e_first_audio_ms (n=20):P50={_percentile(e2e_first_ms, 50):.3f} ms | P95={_percentile(e2e_first_ms, 95):.3f} ms")
    print(f"barge_in_stop_ms (n=10):        P50={_percentile(barge_ms, 50):.4f} ms | P95={_percentile(barge_ms, 95):.4f} ms")
    print(f"Wake-word false trigger rate:   {false_trigger_rate:.2f}% | RAM peak (tracemalloc): {peak_ram_mb:.3f} MB")

    assert false_trigger_rate == 0.0
    assert _percentile(barge_ms, 95) <= 50.0
    assert _percentile(e2e_first_ms, 95) <= 150.0
