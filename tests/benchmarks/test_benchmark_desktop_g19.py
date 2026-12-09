"""
Suite E2E y Benchmark de Compuerta G19: Cliente Desacoplado JARVIS Desktop (ADR-030 / GATE-014).

Valida contra el Gateway real de JARVIS Modular (`JARVIS_AUTH_ENABLED=true`):
1. Flujo E2E completo desde `JarvisDesktopApp` (keystore DPAPI sin texto plano, `/v1/intelligence/chat/stream`
   SSE `FAST_DIRECT` y `DELIBERATIVE_7_PHASE`, cita `source_id` ADR-029, aprobación humana ADR-002 con
   `X-Idempotency-Key` y transición de bandeja `APPROVAL_PENDING_ADR002 -> CONNECTED`, emparejamiento SAS
   `/v1/sync/pair/*` ADR-025 y purga fail-closed de credencial ante HTTP 401).
2. Resiliencia ante caída del Gateway (`GATEWAY_UNAVAILABLE`) y cancelación inmediata de streams SSE
   al cerrar la aplicación o disparar *barge-in* (`0` streams SSE huérfanos).
3. Benchmark `bench_desktop_client_v1`: cold start, huella RAM en tray/activa, latencia de hotkey global
   y overhead de cliente sobre SSE.
"""

import base64
import json
import math
from pathlib import Path
import sys
import threading
import time
import tracemalloc
from typing import Any, Dict, List, Optional

from fastapi.testclient import TestClient
import httpx
import pytest

_DESKTOP_ROOT = Path(__file__).resolve().parent.parent.parent / "desktop"
if str(_DESKTOP_ROOT) not in sys.path:
    sys.path.insert(0, str(_DESKTOP_ROOT))

from jarvis.adapters.openai_compatible import OpenAICompatibleAdapter, OpenAICompatibleConfig  # noqa: E402
from jarvis.events.workspace_registry import WorkspaceRegistry  # noqa: E402
from jarvis.gateway.api import (  # noqa: E402
    app,
    get_container,
    register_cockpit_service,
    register_intelligence_gateway,
    register_rag_store,
    register_sync_endpoint,
)
from jarvis.gateway.cockpit_service import CockpitTelemetryService  # noqa: E402
from jarvis.gateway.intelligence_gateway import IntelligenceGateway  # noqa: E402
from jarvis.memory.device_keys import DeviceKeyManager, compute_sas_code  # noqa: E402
from jarvis.memory.sync_network import SyncNodeEndpoint  # noqa: E402
from jarvis.rag import DocumentFormat, LocalRAGStore  # noqa: E402
from jarvis.resilience.rate_limiter import RateLimiter  # noqa: E402
from jarvis.security.contracts import Role, UserIdentity  # noqa: E402
from jarvis.security.rbac import RBACManager  # noqa: E402
from jarvis_desktop import (  # noqa: E402
    DesktopAuthError,
    DesktopClientConfig,
    GatewayUnavailableError,
    JarvisDesktopApp,
    TrayState,
    VoiceOverlayState,
)


class _FakeSessionManager:
    def __init__(self, tokens: Dict[str, UserIdentity]) -> None:
        self._tokens = dict(tokens)

    def validate_session(self, token: str) -> Optional[UserIdentity]:
        return self._tokens.get(token)

    def revoke(self, token: str) -> None:
        self._tokens.pop(token, None)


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


@pytest.fixture
def g19_gateway_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    ws = "ws_desktop_g19"
    WorkspaceRegistry.register(ws)

    def _sse_mock_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        if body.get("stream"):
            sse_chunks = (
                'data: {"choices":[{"delta":{"content":"Hola "}}]}\n\n'
                'data: {"choices":[{"delta":{"content":"desde "}}]}\n\n'
                'data: {"choices":[{"delta":{"content":"JARVIS Modular"}}]}\n\n'
                "data: [DONE]\n\n"
            ).encode("utf-8")
            return httpx.Response(200, content=sse_chunks, headers={"Content-Type": "text/event-stream"})
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-g19",
                "model": "gemma3:4b-it-qat",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "OK G19"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 4, "total_tokens": 14},
            },
        )

    local_adapter = OpenAICompatibleAdapter(
        OpenAICompatibleConfig(base_url="http://127.0.0.1:11434", model="gemma3:4b-it-qat"),
        transport=httpx.MockTransport(_sse_mock_handler),
    )
    rag_store = LocalRAGStore(str(tmp_path / "rag_g19.db"))
    doc = rag_store.ingest_document(
        workspace_id=ws,
        user_id="hector",
        relative_path="docs/desktop_spec.md",
        content="# JARVIS Desktop\nConsume unicamente /v1/intelligence/* y /v1/sync/* sin SQLite.\n",
        doc_format=DocumentFormat.MARKDOWN,
    )

    cockpit = CockpitTelemetryService()
    cockpit.register_pending_approval(
        action_id="act_g19_write",
        workspace_id=ws,
        user_id="hector",
        action_type="write_file",
        description="Escribir reporte aprobado desde JARVIS Desktop",
        step_idempotency_key="step_g19_01",
    )

    gateway = IntelligenceGateway(local_adapter=local_adapter, rag_store=rag_store)
    coord_km = DeviceKeyManager(workspace_id=ws, user_id="hector")
    sync_ep = SyncNodeEndpoint(key_manager=coord_km)

    session_mgr = _FakeSessionManager(
        {
            "tok_g19_hector": UserIdentity(
                user_id="hector",
                username="hector_desktop",
                role=Role.ADMIN,
                permissions=["read", "execute", "approve", "audit"],
                metadata={"workspaces": [ws]},
            )
        }
    )
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "true")
    monkeypatch.setattr(
        "jarvis.gateway.api.get_rate_limiter",
        lambda: RateLimiter(max_calls_per_window=1000, window_seconds=60.0),
    )
    app.dependency_overrides[get_container] = lambda: _FakeContainer(session_mgr, RBACManager())
    register_cockpit_service(cockpit)
    register_intelligence_gateway(gateway)
    register_rag_store(rag_store)
    register_sync_endpoint(ws, sync_ep)

    test_client = TestClient(app)
    try:
        yield {
            "ws": ws,
            "transport": test_client._transport,
            "doc_source_id": doc.source_ids[0],
            "session_mgr": session_mgr,
            "coord_km": coord_km,
            "tmp_path": tmp_path,
        }
    finally:
        test_client.close()
        app.dependency_overrides.pop(get_container, None)
        register_cockpit_service(None)
        register_intelligence_gateway(None)
        register_rag_store(None)
        register_sync_endpoint(ws, None)


def test_01_g19_e2e_authenticated_flow_sse_rag_adr002_and_sync_sas(g19_gateway_env) -> None:
    ws = g19_gateway_env["ws"]
    tmp_path: Path = g19_gateway_env["tmp_path"]
    source_id = g19_gateway_env["doc_source_id"]

    cfg = DesktopClientConfig(
        gateway_base_url="http://127.0.0.1:8000",
        workspace_id=ws,
        user_id="hector",
        keystore_dir=str(tmp_path / "ks_e2e"),
        single_instance_lock_path=str(tmp_path / "desktop_e2e.lock"),
    )
    desktop = JarvisDesktopApp(cfg, transport=g19_gateway_env["transport"])
    try:
        # 1. Login + keystore DPAPI + detección de aprobación ADR-002 pendiente en tray
        desktop.authenticate("tok_g19_hector")
        snap1 = desktop.start()
        assert snap1.gateway_available is True
        assert snap1.authenticated is True
        assert snap1.pending_approvals_count == 1
        assert snap1.tray_state == TrayState.APPROVAL_PENDING_ADR002

        # 2. Streaming SSE (FAST_DIRECT y DELIBERATIVE_7_PHASE)
        for route in ("FAST_DIRECT", "DELIBERATIVE_7_PHASE"):
            events = list(
                desktop.client.stream_chat(
                    [{"role": "user", "content": "Saluda"}],
                    privacy_scope="LOCAL_ONLY",
                    route_name=route,
                )
            )
            types = [e.event for e in events]
            assert types[0] == "meta" and types[-1] == "done"
            text_out = "".join(str(e.data.get("text", "")) for e in events if e.event == "delta")
            assert text_out == "Hola desde JARVIS Modular"
        assert desktop.client.active_streams_count == 0

        # 3. Inspección de cita source_id (ADR-029)
        src_info = desktop.client.resolve_source(source_id)
        assert src_info["valid"] is True
        assert src_info["relative_path"] == "docs/desktop_spec.md"

        # 4. Resolución humana ADR-002 con X-Idempotency-Key -> bandeja pasa a CONNECTED
        apr_res = desktop.client.resolve_approval("act_g19_write", approved=True, reason="Verificado en Desktop")
        assert apr_res["decision"] == "APPROVED"
        snap2 = desktop.refresh_status()
        assert snap2.pending_approvals_count == 0
        assert snap2.tray_state == TrayState.CONNECTED

        # 5. Emparejamiento SAS (/v1/sync/pair/challenge -> confirm)
        peer_km = DeviceKeyManager(workspace_id=ws, user_id="hector")
        ch = desktop.client.create_sync_pair_challenge(ttl_seconds=300.0)
        tok_dict = ch["token"]
        expected_sas = compute_sas_code(
            ws,
            g19_gateway_env["coord_km"].identity.ed25519_public_bytes,
            g19_gateway_env["coord_km"].identity.x25519_public_bytes,
            peer_km.identity.ed25519_public_bytes,
            peer_km.identity.x25519_public_bytes,
        )
        confirmed = desktop.client.confirm_sync_pairing(
            token_id=tok_dict["token_id"],
            peer_device_id=peer_km.identity.device_id,
            peer_ed25519_public_key_b64=base64.b64encode(peer_km.identity.ed25519_public_bytes).decode("ascii"),
            peer_x25519_public_key_b64=base64.b64encode(peer_km.identity.x25519_public_bytes).decode("ascii"),
            human_confirmed_sas=expected_sas,
        )
        assert confirmed["sas_verified"] is True

        # 6. Revocación de sesión (HTTP 401) -> purga automática fail-closed del keystore
        g19_gateway_env["session_mgr"].revoke("tok_g19_hector")
        with pytest.raises(DesktopAuthError):
            desktop.client.list_budgets()
        assert desktop.is_authenticated() is False
    finally:
        desktop.shutdown()


def test_02_g19_gateway_unavailable_and_zero_orphan_sse_streams_on_shutdown(tmp_path: Path) -> None:
    # 1. Gateway caído -> GATEWAY_UNAVAILABLE explícito sin inventar respuestas
    def _down_handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection refused 127.0.0.1:8000")

    cfg_down = DesktopClientConfig(
        gateway_base_url="http://127.0.0.1:8000",
        workspace_id="ws_down",
        user_id="hector",
        keystore_dir=str(tmp_path / "ks_down"),
        single_instance_lock_path=str(tmp_path / "down.lock"),
    )
    app_down = JarvisDesktopApp(cfg_down, transport=httpx.MockTransport(_down_handler))
    try:
        app_down.authenticate("tok_down")
        snap = app_down.start()
        assert snap.gateway_available is False
        assert snap.tray_state == TrayState.GATEWAY_UNAVAILABLE
        with pytest.raises(GatewayUnavailableError) as exc_down:
            app_down.client.chat([{"role": "user", "content": "hola"}])
        assert exc_down.value.reason_code == "GATEWAY_UNAVAILABLE"
    finally:
        app_down.shutdown()

    # 2. Cierre limpio de stream SSE abierto al disparar shutdown() / barge-in -> 0 huérfanos
    stream_closed_event = threading.Event()

    class _SlowSSEByteStream(httpx.SyncByteStream):
        def __iter__(self):
            yield b'event: meta\ndata: {"request_id":"r1"}\n\n'
            yield b'event: delta\ndata: {"text":"chunk1"}\n\n'
            # Espera indefinida simulando stream largo hasta que el cliente cierre la conexión
            for _ in range(50):
                if stream_closed_event.is_set():
                    break
                time.sleep(0.01)
                yield b'event: delta\ndata: {"text":"chunk_more"}\n\n'

        def close(self) -> None:
            stream_closed_event.set()

    def _slow_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/intelligence/health":
            return httpx.Response(200, json={"status": "healthy", "offline_mode": False})
        if request.url.path == "/v1/intelligence/approvals":
            return httpx.Response(200, json={"approvals": [], "audit_log": []})
        return httpx.Response(200, stream=_SlowSSEByteStream(), headers={"Content-Type": "text/event-stream"})

    cfg_sse = DesktopClientConfig(
        gateway_base_url="http://127.0.0.1:8000",
        workspace_id="ws_sse",
        user_id="hector",
        keystore_dir=str(tmp_path / "ks_sse"),
        single_instance_lock_path=str(tmp_path / "sse.lock"),
    )
    app_sse = JarvisDesktopApp(cfg_sse, transport=httpx.MockTransport(_slow_handler))
    app_sse.authenticate("tok_sse")
    app_sse.start()
    app_sse.voice_overlay.set_state(VoiceOverlayState.SPEAKING)

    stream_iter = app_sse.client.stream_chat([{"role": "user", "content": "cuenta una historia"}])
    first_meta = next(stream_iter)
    assert first_meta.event == "meta"
    assert app_sse.client.active_streams_count == 1

    # Disparo de shutdown (o barge-in) cancela inmediatamente y cierra el transporte subyacente
    cancelled = app_sse.shutdown()
    assert cancelled == 1
    assert app_sse.client.active_streams_count == 0
    assert stream_closed_event.is_set() is True
    assert app_sse.voice_overlay.state == VoiceOverlayState.IDLE


def test_03_bench_desktop_client_v1_metrics(g19_gateway_env, tmp_path: Path) -> None:
    ws = g19_gateway_env["ws"]
    transport = g19_gateway_env["transport"]

    # 1. Cold start (10 arranques completos a UI/tray listo) + huella RAM en tray
    cold_start_ms: List[float] = []
    tracemalloc.start()
    _, peak_before = tracemalloc.get_traced_memory()
    for i in range(10):
        cfg = DesktopClientConfig(
            gateway_base_url="http://127.0.0.1:8000",
            workspace_id=ws,
            user_id="hector",
            keystore_dir=str(tmp_path / f"ks_bench_{i}"),
            single_instance_lock_path=str(tmp_path / f"lock_bench_{i}.lock"),
        )
        t0 = time.perf_counter()
        d_app = JarvisDesktopApp(cfg, transport=transport)
        d_app.authenticate("tok_g19_hector")
        snap = d_app.start()
        cold_start_ms.append((time.perf_counter() - t0) * 1000.0)
        assert snap.gateway_available is True
        if i < 9:
            d_app.shutdown()
        else:
            last_app = d_app

    tray_curr_b, _ = tracemalloc.get_traced_memory()
    tray_ram_mb = max(0.01, tray_curr_b / (1024.0 * 1024.0))

    # 2. Latencia de activación de hotkey global (n=100)
    hotkey_lat_ms: List[float] = []
    for _ in range(100):
        hotkey_lat_ms.append(last_app.hotkeys.trigger("toggle_cockpit"))

    # 3. Overhead de cliente Desktop sobre streaming SSE (n=10)
    sse_lat_ms: List[float] = []
    for _ in range(10):
        t0 = time.perf_counter()
        evts = list(
            last_app.client.stream_chat(
                [{"role": "user", "content": "ping sse"}],
                privacy_scope="LOCAL_ONLY",
                route_name="FAST_DIRECT",
            )
        )
        sse_lat_ms.append((time.perf_counter() - t0) * 1000.0)
        assert evts[-1].event == "done"

    _, active_peak_b = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    active_ram_mb = max(tray_ram_mb, (active_peak_b - peak_before) / (1024.0 * 1024.0))
    last_app.shutdown()

    cs_p50 = _percentile(cold_start_ms, 50)
    cs_p95 = _percentile(cold_start_ms, 95)
    hk_p50 = _percentile(hotkey_lat_ms, 50)
    hk_p95 = _percentile(hotkey_lat_ms, 95)
    hk_p99 = _percentile(hotkey_lat_ms, 99)
    sse_p50 = _percentile(sse_lat_ms, 50)
    sse_p95 = _percentile(sse_lat_ms, 95)

    print("\n=== BENCHMARK bench_desktop_client_v1 (G19 / ADR-030) ===")
    print(f"Cold Start to Tray Ready (n=10): P50={cs_p50:.2f} ms | P95={cs_p95:.2f} ms")
    print(f"Python Client Footprint (tracemalloc): Tray={tray_ram_mb:.3f} MB | ActivePeak={active_ram_mb:.3f} MB")
    print(f"Global Hotkey Activation (n=100): P50={hk_p50:.4f} ms | P95={hk_p95:.4f} ms | P99={hk_p99:.4f} ms")
    print(f"SSE Client Round-Trip Overhead (n=10): P50={sse_p50:.2f} ms | P95={sse_p95:.2f} ms")

    assert cs_p95 <= 500.0
    assert hk_p99 <= 5.0
    assert sse_p95 <= 150.0
