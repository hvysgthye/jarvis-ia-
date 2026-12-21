"""
Pruebas de regresión — Oleada 5 (RBAC Global, Contratos Streaming/Router y Anti-Replay TOCTOU):
- P1-5: RBAC admin/audit en endpoints globales (/metrics, backups*, monitor/*, bridge/*, qr_data_url),
        validación peer.user_id == uid en /v1/sync/pull, aislamiento (workspace_id, user_id) en
        LocalVoicePipeline (status/barge-in) y protección ADR-002 en POST /api/v1/memory.
- P1-6: Igualdad exacta y fail-closed en RBACManager.can_access_workspace (sin bypass por substring).
- P1-7 & P1-8: CoreEngine sin congelación CoreState.FAILED + trazas en ramas except + trace_context
        en recover_state(); CircuitBreaker thread-safe con ignored_exceptions; ModelRouter preservando
        response_format y consumiendo primer chunk antes de cerrar HALF_OPEN; StepEngine usando
        correlation_id=mission_id; GovernedToolRegistry con trazas EXECUTION_ERROR y topes duros.
- P1-9 & P1-10: IntelligenceGateway.stream_chat con rag_source_ids/rag_injection_alerts y failover
        pre-primer-chunk; OLLAMA_HOST/JARVIS_OLLAMA_HOST + LocalModelRuntimeProvider en
        get_intelligence_gateway; prohibición de DeterministicEmbeddingProvider en JARVIS_INFRA_MODE=real;
        event_id con workspace_id en CoreEngine; cierre de ventana TOCTOU en EncryptedSyncTransport.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import threading
import time
from typing import Any, Dict, Iterator, List, Optional
import uuid

from fastapi.testclient import TestClient
import httpx
import pytest

from jarvis.adapters.contracts import ChatMessage, LLMRequest, LLMResponse
from jarvis.adapters.local_runtime import LocalModelRuntimeProvider
from jarvis.adapters.model_router import ModelRouter
from jarvis.adapters.openai_compatible import (
    ChatCompletionMessage,
    OpenAICompatibleAdapter,
    OpenAICompatibleConfig,
)
from jarvis.adapters.base import BaseLLMAdapter
from jarvis.agents.contracts import AgentTaskRequest, ExecutionContext, ToolResult
from jarvis.agents.state import ExecutionState
from jarvis.agents.governed_tools import (
    GovernedToolDescriptor,
    SwarmAgentRole,
    ToolCallProposal,
    ToolEffectClass,
    create_default_governed_registry,
)
from jarvis.agents.step_engine import StepEngine
from jarvis.agents.tool_registry import BaseTool, ToolRegistry
from jarvis.agents.tool_sandbox import LocalToolSandbox
from jarvis.bootstrap.configuration import SystemConfiguration
from jarvis.bootstrap.container import DependencyContainer
from jarvis.core.contracts import CoreRequest, CoreStatus
from jarvis.core.lifecycle import CoreState
from jarvis.events.contracts import SystemEvent
from jarvis.events.exceptions import EventStorageException, InvalidEventPayloadException
from jarvis.events.workspace_registry import WorkspaceRegistry
from jarvis.gateway import api as gateway_api
from jarvis.gateway.intelligence_gateway import (
    IntelligenceGateway,
    IntelligenceGatewayRequest,
)
from jarvis.memory.contracts import MemoryType, PrivacyClassification
from jarvis.memory.device_keys import DeviceIdentity, DeviceKeyManager
from jarvis.memory.embedding import DeterministicEmbeddingProvider, OllamaEmbeddingProvider
from jarvis.memory.encrypted_sync import (
    EncryptedSyncTransport,
    SyncDeltaRecord,
    SyncSecurityError,
)
from jarvis.memory.sync_network import (
    SQLiteSyncOutbox,
    SyncNodeEndpoint,
)
from jarvis.rag import DocumentFormat, LocalRAGStore
from jarvis.resilience.circuit_breaker import CircuitBreaker
from jarvis.resilience.contracts import CircuitState
from jarvis.security.contracts import Role, UserIdentity
from jarvis.security.rbac import RBACManager
from jarvis.voice import (
    LocalVoicePipeline,
    LoopbackPCMTestingVoiceProvider,
)


# ==============================================================================
# P1-6: RBACManager.can_access_workspace fail-closed y sin bypass por substring
# ==============================================================================


def test_p1_6_rbac_can_access_workspace_blocks_substring_and_invalid_types() -> None:
    rbac = RBACManager()

    # Caso 1: metadata["workspaces"] es str -> exige igualdad exacta, jamás substring
    id_str = UserIdentity(
        user_id="u_str",
        username="u_str",
        role=Role.OPERATOR,
        permissions=["read"],
        metadata={"workspaces": "ws_enterprise_alpha"},
    )
    assert rbac.can_access_workspace(id_str, "ws_enterprise_alpha", external_api=True) is True
    assert rbac.can_access_workspace(id_str, "ws", external_api=True) is False
    assert rbac.can_access_workspace(id_str, "alpha", external_api=True) is False
    assert rbac.can_access_workspace(id_str, "enterprise", external_api=True) is False

    # Caso 2: tipos no permitidos (dict, int, object) -> fail-closed False
    for bad_allowed in ({"ws_a": True}, 12345, True):
        id_bad = UserIdentity(
            user_id="u_bad",
            username="u_bad",
            role=Role.OPERATOR,
            permissions=["read"],
            metadata={"workspaces": bad_allowed},
        )
        assert rbac.can_access_workspace(id_bad, "ws_a", external_api=True) is False

    # Caso 3: colecciones válidas (list, tuple, set, frozenset)
    for valid_allowed in (["ws_ok"], ("ws_ok",), {"ws_ok"}, frozenset({"ws_ok"})):
        id_ok = UserIdentity(
            user_id="u_ok",
            username="u_ok",
            role=Role.OPERATOR,
            permissions=["read"],
            metadata={"workspaces": valid_allowed},
        )
        assert rbac.can_access_workspace(id_ok, "ws_ok", external_api=True) is True
        assert rbac.can_access_workspace(id_ok, "ws_o", external_api=True) is False


# ==============================================================================
# P1-5: RBAC global, /v1/sync/pull ownership, voice isolation y POST /api/v1/memory
# ==============================================================================


def test_p1_5_global_endpoints_require_admin_or_audit_and_mask_wa_qr(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "true")
    monkeypatch.setenv("JARVIS_METRICS_PUBLIC", "false")
    monkeypatch.setenv("JARVIS_WA_BRIDGE_SECRET", "wave5-bridge-secret-32bytes-ok!!")

    ws_id = f"ws_p15_rbac_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_id)

    cfg = SystemConfiguration(
        infrastructure_mode="real",
        db_path=str(tmp_path / "events.db"),
        vector_db_path=str(tmp_path / "vector.db"),
        telemetry_db_path=str(tmp_path / "telemetry.db"),
    )
    container = DependencyContainer.build_default(cfg)
    sess_mgr = container.resolve("SessionManager")

    op_tok = sess_mgr.create_session(
        UserIdentity(
            user_id="usr_dev_only",
            username="dev_only",
            role=Role.DEVELOPER,
            permissions=["read", "write", "execute"],
            metadata={"workspaces": [ws_id]},
        )
    )
    auditor_tok = sess_mgr.create_session(
        UserIdentity(
            user_id="usr_auditor",
            username="auditor",
            role=Role.AUDITOR,
            permissions=["read", "audit"],
            metadata={"workspaces": [ws_id]},
        )
    )
    admin_tok = sess_mgr.create_session(
        UserIdentity(
            user_id="usr_admin",
            username="admin",
            role=Role.ADMIN,
            permissions=["read", "write", "execute", "approve", "audit", "admin"],
            metadata={"workspaces": [ws_id]},
        )
    )

    op_h = {"Authorization": f"Bearer {op_tok}", "X-Workspace-ID": ws_id}
    aud_h = {"Authorization": f"Bearer {auditor_tok}", "X-Workspace-ID": ws_id}
    adm_h = {"Authorization": f"Bearer {admin_tok}", "X-Workspace-ID": ws_id}

    def fake_wa_get(url: str, headers=None, timeout: float = 1.2):
        return httpx.Response(
            200,
            json={
                "status": "ok",
                "bridge_status": "awaiting_qr",
                "connected": False,
                "qr_data_url": "data:image/png;base64,SENSITIVE_QR_SECRET",
                "user": {"id": "5215512345678@s.whatsapp.net"},
                "lastError": None,
            },
        )

    def fake_wa_post(url: str, json=None, headers=None, timeout: float = 5.0):
        return httpx.Response(200, json={"restarted": True})

    monkeypatch.setattr("jarvis.gateway.api.httpx.get", fake_wa_get)
    monkeypatch.setattr("jarvis.gateway.api.httpx.post", fake_wa_post)

    orig_overrides = dict(gateway_api.app.dependency_overrides)
    gateway_api.app.dependency_overrides[gateway_api.get_container] = lambda: container
    try:
        with TestClient(gateway_api.app) as client:
            # 1. /metrics: DEVELOPER -> 403, AUDITOR -> 200, ADMIN -> 200
            assert client.get("/metrics", headers={"Authorization": f"Bearer {op_tok}"}).status_code == 403
            assert client.get("/metrics", headers=aud_h).status_code == 200
            assert client.get("/metrics", headers=adm_h).status_code == 200

            # 2. Backups globales, monitor omnicanal y bridge control: DEVELOPER -> 403, ADMIN -> 200
            assert client.get("/api/v1/system/backups", headers=op_h).status_code == 403
            assert client.post("/api/v1/system/backups", headers=op_h).status_code == 403
            assert client.post("/api/v1/system/backups/bundle", headers=op_h).status_code == 403
            assert client.post("/api/v1/integrations/omnicanal/monitor/start", headers=op_h).status_code == 403
            assert client.post("/api/v1/channels/whatsapp/bridge/reconnect", headers=op_h).status_code == 403

            assert client.get("/api/v1/system/backups", headers=adm_h).status_code == 200
            assert client.post("/api/v1/integrations/omnicanal/monitor/start", headers=adm_h).status_code == 200
            assert client.post("/api/v1/integrations/omnicanal/monitor/stop", headers=adm_h).status_code == 200
            assert client.post("/api/v1/channels/whatsapp/bridge/reconnect", headers=adm_h).status_code == 200

            # 3. WhatsApp status?probe_bridge=true: qr_data_url y user ocultos para no-admin, visibles para admin
            r_wa_op = client.get("/api/v1/channels/whatsapp/status?probe_bridge=true", headers=op_h)
            assert r_wa_op.status_code == 200
            bh_op = r_wa_op.json()["bridge_health"]
            assert bh_op["qr_data_url"] is None
            assert bh_op["user"] is None

            r_wa_adm = client.get("/api/v1/channels/whatsapp/status?probe_bridge=true", headers=adm_h)
            assert r_wa_adm.status_code == 200
            bh_adm = r_wa_adm.json()["bridge_health"]
            assert bh_adm["qr_data_url"] == "data:image/png;base64,SENSITIVE_QR_SECRET"
            assert bh_adm["user"] == {"id": "5215512345678@s.whatsapp.net"}

            # 4. POST /api/v1/memory: memoria PERMANENT (requires_user_confirmation=True)
            # bloqueada para usuario con solo permiso write (403, sin persistir) y permitida para admin/approve (201)
            r_mem_deny = client.post(
                "/api/v1/memory",
                json={"content": "Recordar siempre que el puerto seguro es 8443", "memory_type": "PERMANENT"},
                headers=op_h,
            )
            assert r_mem_deny.status_code == 403

            r_mem_search_after_deny = client.get("/api/v1/memory/search?q=8443", headers=op_h)
            assert r_mem_search_after_deny.status_code == 200
            assert not any("8443" in it["content"] for it in r_mem_search_after_deny.json()["items"])

            # Memoria temporal (no requiere confirmación) sí se permite con write
            r_mem_temp = client.post(
                "/api/v1/memory",
                json={"content": "Nota operativa temporal ciclo beta", "memory_type": "TEMPORAL"},
                headers=op_h,
            )
            assert r_mem_temp.status_code == 201

            # Memoria permanente con permiso approve (ADMIN) -> 201
            r_mem_ok = client.post(
                "/api/v1/memory",
                json={"content": "Recordar siempre que el puerto seguro es 8443", "memory_type": "PERMANENT"},
                headers=adm_h,
            )
            assert r_mem_ok.status_code == 201
    finally:
        gateway_api.app.dependency_overrides.clear()
        gateway_api.app.dependency_overrides.update(orig_overrides)
        container.shutdown_resources()
        WorkspaceRegistry.unregister(ws_id)


def test_p1_5_sync_pull_validates_peer_user_ownership(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "true")
    ws_id = f"ws_sync_own_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_id)

    cfg = SystemConfiguration(
        infrastructure_mode="mock",
        db_path=str(tmp_path / "events.db"),
        vector_db_path=str(tmp_path / "vector.db"),
        telemetry_db_path=str(tmp_path / "tel.db"),
    )
    container = DependencyContainer.build_default(cfg)
    sess_mgr = container.resolve("SessionManager")

    tok_alice = sess_mgr.create_session(
        UserIdentity(
            user_id="alice",
            username="alice",
            role=Role.OPERATOR,
            permissions=["read", "execute"],
            metadata={"workspaces": [ws_id]},
        )
    )
    tok_bob = sess_mgr.create_session(
        UserIdentity(
            user_id="bob",
            username="bob",
            role=Role.OPERATOR,
            permissions=["read", "execute"],
            metadata={"workspaces": [ws_id]},
        )
    )

    coord_id = DeviceIdentity(device_id="coord_node")
    km = DeviceKeyManager(workspace_id=ws_id, user_id="alice", identity=coord_id)
    outbox = SQLiteSyncOutbox(db_path=str(tmp_path / "outbox.db"))
    endpoint = SyncNodeEndpoint(key_manager=km, outbox=outbox)

    peer_alice = DeviceIdentity(device_id="dev_alice_1")
    km.register_verified_peer(
        device_id=peer_alice.device_id,
        user_id="alice",
        ed25519_public_key=peer_alice.ed25519_public_bytes,
        x25519_public_key=peer_alice.x25519_public_bytes,
        sas_code="SAS-ALICE-01",
    )

    orig_overrides = dict(gateway_api.app.dependency_overrides)
    gateway_api.app.dependency_overrides[gateway_api.get_container] = lambda: container
    gateway_api.register_sync_endpoint(ws_id, endpoint)
    try:
        with TestClient(gateway_api.app) as client:
            # Bob intenta hacer pull usando el device_id inscrito de Alice -> 403
            r_bob = client.get(
                "/v1/sync/pull",
                params={"peer_device_id": "dev_alice_1", "after_seq": 0},
                headers={"Authorization": f"Bearer {tok_bob}", "X-Workspace-ID": ws_id},
            )
            assert r_bob.status_code == 403

            # Alice hace pull de su propio device_id -> 200
            r_alice = client.get(
                "/v1/sync/pull",
                params={"peer_device_id": "dev_alice_1", "after_seq": 0},
                headers={"Authorization": f"Bearer {tok_alice}", "X-Workspace-ID": ws_id},
            )
            assert r_alice.status_code == 200
            assert r_alice.json()["workspace_id"] == ws_id
    finally:
        gateway_api.register_sync_endpoint(ws_id, None)
        gateway_api.app.dependency_overrides.clear()
        gateway_api.app.dependency_overrides.update(orig_overrides)
        container.shutdown_resources()
        WorkspaceRegistry.unregister(ws_id)


def test_p1_5_voice_pipeline_status_and_barge_in_scoped_by_workspace_and_user(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "true")
    ws_a = f"ws_voice_a_{uuid.uuid4().hex[:6]}"
    ws_b = f"ws_voice_b_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_a)
    WorkspaceRegistry.register(ws_b)

    cfg = SystemConfiguration(
        infrastructure_mode="mock",
        db_path=str(tmp_path / "events.db"),
        vector_db_path=str(tmp_path / "vector.db"),
        telemetry_db_path=str(tmp_path / "tel.db"),
    )
    container = DependencyContainer.build_default(cfg)
    sess_mgr = container.resolve("SessionManager")

    tok_a = sess_mgr.create_session(
        UserIdentity(
            user_id="user_a",
            username="user_a",
            role=Role.OPERATOR,
            permissions=["read", "execute"],
            metadata={"workspaces": [ws_a]},
        )
    )
    tok_b = sess_mgr.create_session(
        UserIdentity(
            user_id="user_b",
            username="user_b",
            role=Role.OPERATOR,
            permissions=["read", "execute"],
            metadata={"workspaces": [ws_b]},
        )
    )

    loop_prov = LoopbackPCMTestingVoiceProvider()
    pipeline = LocalVoicePipeline(stt_provider=loop_prov, tts_provider=loop_prov)
    evt_a = threading.Event()
    with pipeline._lock:
        pipeline._active_turn_id = "vturn_user_a_001"
        pipeline._active_cancels["vturn_user_a_001"] = (ws_a, "user_a", evt_a, [])

    orig_overrides = dict(gateway_api.app.dependency_overrides)
    gateway_api.app.dependency_overrides[gateway_api.get_container] = lambda: container
    gateway_api.register_voice_pipeline(pipeline)
    try:
        with TestClient(gateway_api.app) as client:
            # User B en ws_b NO ve el turno activo de User A
            st_b = client.get(
                "/v1/intelligence/voice/status",
                headers={"Authorization": f"Bearer {tok_b}", "X-Workspace-ID": ws_b},
            )
            assert st_b.status_code == 200
            assert st_b.json()["active_turn_id"] is None
            assert st_b.json()["active_turns_count"] == 0

            # User B intenta barge-in (global y apuntando por turn_id) -> 0 cancelados y evt_a intacto
            bi_b1 = client.post(
                "/v1/intelligence/voice/barge-in",
                json={},
                headers={"Authorization": f"Bearer {tok_b}", "X-Workspace-ID": ws_b},
            )
            assert bi_b1.status_code == 200
            assert bi_b1.json()["cancelled_turns"] == 0
            assert not evt_a.is_set()

            bi_b2 = client.post(
                "/v1/intelligence/voice/barge-in",
                json={"turn_id": "vturn_user_a_001"},
                headers={"Authorization": f"Bearer {tok_b}", "X-Workspace-ID": ws_b},
            )
            assert bi_b2.status_code == 200
            assert bi_b2.json()["cancelled_turns"] == 0
            assert not evt_a.is_set()

            # User A en ws_a sí ve su propio turno y puede cancelarlo
            st_a = client.get(
                "/v1/intelligence/voice/status",
                headers={"Authorization": f"Bearer {tok_a}", "X-Workspace-ID": ws_a},
            )
            assert st_a.status_code == 200
            assert st_a.json()["active_turn_id"] == "vturn_user_a_001"
            assert st_a.json()["active_turns_count"] == 1

            bi_a = client.post(
                "/v1/intelligence/voice/barge-in",
                json={"turn_id": "vturn_user_a_001"},
                headers={"Authorization": f"Bearer {tok_a}", "X-Workspace-ID": ws_a},
            )
            assert bi_a.status_code == 200
            assert bi_a.json()["cancelled_turns"] == 1
            assert evt_a.is_set()
    finally:
        gateway_api.register_voice_pipeline(None)
        gateway_api.app.dependency_overrides.clear()
        gateway_api.app.dependency_overrides.update(orig_overrides)
        container.shutdown_resources()
        WorkspaceRegistry.unregister(ws_a)
        WorkspaceRegistry.unregister(ws_b)


# ==============================================================================
# P1-7 & P1-8: CoreEngine, CircuitBreaker, ModelRouter, StepEngine y GovernedTools
# ==============================================================================


def test_p1_7_core_engine_never_freezes_failed_emits_traces_and_attaches_recovery_trace_context(
    tmp_path: Path,
) -> None:
    ws_id = f"ws_p17_core_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_id)

    cfg = SystemConfiguration(
        infrastructure_mode="mock",
        db_path=str(tmp_path / "events.db"),
        vector_db_path=str(tmp_path / "vector.db"),
        telemetry_db_path=str(tmp_path / "tel.db"),
    )
    container = DependencyContainer.build_default(cfg)
    core = container.resolve("CoreEngine")
    bus = container.resolve("SystemEventBus")
    store = container.resolve("EventStore")
    cockpit = container.resolve("CockpitTelemetryService")
    bus.start()
    core.start()

    try:
        # 1. InvalidEventPayloadException no debe ensuciar el _storage_breaker (ignored_exceptions)
        orig_publish = bus.publish

        def _raise_invalid(_evt):
            raise InvalidEventPayloadException("payload invalido simulado")

        bus.publish = _raise_invalid
        resp_inv = core.process(
            CoreRequest(
                request_id="req_invalid_p17",
                channel_id="api",
                user_id="usr_p17",
                workspace_id=ws_id,
                message="hola",
                timestamp=time.time(),
            )
        )
        assert resp_inv.status == CoreStatus.ERROR
        assert resp_inv.error is not None and resp_inv.error.code == "INVALID_EVENT_PAYLOAD"
        assert core._storage_breaker._failure_count == 0
        assert core.state == CoreState.READY
        bus.publish = orig_publish

        # 2. Excepción no controlada + fallo al publicar MissionFailed -> NO entra a CoreState.FAILED y emite traza
        orig_analyze = core._intent_analyzer.analyze

        def _boom_analyze(_req):
            raise RuntimeError("boom_interno_simulado")

        def _storage_down(evt):
            if evt.event_type == "MissionFailed":
                raise EventStorageException("sqlite locked simulated")
            return orig_publish(evt)

        core._intent_analyzer.analyze = _boom_analyze
        bus.publish = _storage_down
        resp_unhandled = core.process(
            CoreRequest(
                request_id="req_unhandled_p17",
                channel_id="api",
                user_id="usr_p17",
                workspace_id=ws_id,
                message="explotar",
                timestamp=time.time(),
            )
        )
        assert resp_unhandled.status == CoreStatus.ERROR
        assert resp_unhandled.error is not None and resp_unhandled.error.code == "UNHANDLED_INTERNAL_ERROR"
        assert core.state == CoreState.READY  # JAMÁS congelado en CoreState.FAILED

        traces = cockpit.list_tool_traces(workspace_id=ws_id, user_id="usr_p17", mission_id="req_unhandled_p17")
        assert any(t.sandbox_verdict == "UNHANDLED_INTERNAL_ERROR" for t in traces)

        core._intent_analyzer.analyze = orig_analyze
        bus.publish = orig_publish

        # 3. recover_state() adjunta trace_context al contexto de ejecución
        captured_contexts: List[Any] = []
        orig_exec = core._orchestrator.execute_plan

        def _capture_exec(plan, ctx):
            captured_contexts.append(ctx)
            return orig_exec(plan, ctx)

        core._orchestrator.execute_plan = _capture_exec
        store.append(
            SystemEvent(
                event_id=f"MA_{ws_id}_m_rec_trace",
                timestamp=time.time(),
                correlation_id="m_rec_trace",
                causation_id="m_rec_trace",
                aggregate_id="core",
                aggregate_type="CoreEngine",
                event_type="MissionAccepted",
                payload={"intent": "saluda brevemente", "user_id": "usr_p17"},
                metadata={},
                workspace_id=ws_id,
            )
        )
        rec = core.recover_state(workspace_id=ws_id)
        recovered_ids = [r["mission_id"] for r in rec["recovered"]]
        assert "m_rec_trace" in recovered_ids
        matching_ctxs = [c for c in captured_contexts if c.session_metadata.get("correlation_id") == "m_rec_trace"]
        assert len(matching_ctxs) == 1
        assert matching_ctxs[0].session_metadata.get("trace_context") is not None
        assert matching_ctxs[0].session_metadata["trace_context"].correlation_id == "m_rec_trace"
    finally:
        core.shutdown()
        bus.stop()
        container.shutdown_resources()
        WorkspaceRegistry.unregister(ws_id)


def test_p1_7_circuit_breaker_thread_safe_and_model_router_half_open_and_response_format() -> None:
    # 1. CircuitBreaker concurrente + ignored_exceptions
    cb = CircuitBreaker(failure_threshold=5, reset_timeout_seconds=0.05)

    def _ignored_call(_i: int) -> None:
        try:
            cb.execute(lambda: (_ for _ in ()).throw(ValueError("validation")), ignored_exceptions=(ValueError,))
        except ValueError:
            pass

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(_ignored_call, range(20)))
    assert cb.state == CircuitState.CLOSED
    assert cb._failure_count == 0

    # 2. ModelRouter: _trim_request_context preserva response_format en messages y prompt
    class _StubAdapter(BaseLLMAdapter):
        def __init__(
            self,
            name: str,
            chunks: List[str],
            fail_before_first: bool = False,
        ) -> None:
            super().__init__(provider_name=name, default_model=f"{name}-m")
            self._chunks = chunks
            self._fail_before_first = fail_before_first
            self.last_request: Optional[LLMRequest] = None

        def generate(self, request: LLMRequest) -> LLMResponse:
            self.last_request = request
            return LLMResponse(text_output="ok", model_name=self.default_model, provider_name=self.provider_name, success=True)

        def generate_stream(self, request: LLMRequest) -> Iterator[str]:
            self.last_request = request
            if self._fail_before_first:
                raise RuntimeError("network fail before first chunk")
            for ch in self._chunks:
                yield ch

    primary = _StubAdapter("primary", chunks=[], fail_before_first=True)
    backup = _StubAdapter("backup", chunks=["ok_chunk"])
    router = ModelRouter(
        adapters=[primary, backup],
        max_context_tokens=100,
        failure_threshold=1,
        reset_timeout_seconds=0.02,
    )

    # Trimming de messages conserva response_format
    long_msgs = tuple(ChatMessage(role="user", content="x" * 300) for _ in range(5))
    req_msgs = LLMRequest(prompt="", messages=long_msgs, response_format="json_object", workspace_id="ws_rf")
    trimmed_msgs = router._trim_request_context(req_msgs)
    assert trimmed_msgs.response_format == "json_object"

    # Trimming de prompt conserva response_format
    req_prompt = LLMRequest(prompt="y" * 2000, response_format="json_object", workspace_id="ws_rf")
    trimmed_prompt = router._trim_request_context(req_prompt)
    assert trimmed_prompt.response_format == "json_object"

    # 3. HALF_OPEN en generate_stream: fallo pre-primer-chunk NO cierra el breaker (lo reabre OPEN)
    primary_key = router._breaker_key(primary)
    out1 = list(router.generate_stream(LLMRequest(prompt="ping", workspace_id="ws_ho")))
    assert out1 == ["ok_chunk"]
    assert router._breakers[primary_key].state == CircuitState.OPEN

    time.sleep(0.04)
    assert router._breakers[primary_key].state == CircuitState.HALF_OPEN

    # Primary sigue fallando antes del primer chunk -> breaker vuelve a OPEN (NO CLOSED!) y failover a backup
    out2 = list(router.generate_stream(LLMRequest(prompt="ping2", workspace_id="ws_ho")))
    assert out2 == ["ok_chunk"]
    assert router._breakers[primary_key].state == CircuitState.OPEN

    # Ahora primary se recupera y entrega chunk real -> HALF_OPEN transiciona a CLOSED
    time.sleep(0.04)
    assert router._breakers[primary_key].state == CircuitState.HALF_OPEN
    primary._fail_before_first = False
    primary._chunks = ["recovered_chunk"]
    out3 = list(router.generate_stream(LLMRequest(prompt="ping3", workspace_id="ws_ho")))
    assert out3 == ["recovered_chunk"]
    assert router._breakers[primary_key].state == CircuitState.CLOSED


def test_p1_8_step_engine_correlation_id_and_governed_tools_traces_and_caps(
    tmp_path: Path,
) -> None:
    # 1. StepEngine emite correlation_id=request.mission_id y causation_id=request.task_id
    ws_id = f"ws_step_p18_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_id)
    try:
        published_events: List[SystemEvent] = []

        class _CaptureBus:
            def publish(self, event: SystemEvent) -> None:
                published_events.append(event)

        class _EchoTool(BaseTool):
            def __init__(self) -> None:
                super().__init__(
                    tool_id="echo_tool",
                    name="echo_tool",
                    description="echo",
                    requires_confirmation=False,
                )

            def execute(self, workspace_id: str, parameters: Dict[str, Any]) -> ToolResult:
                return ToolResult(call_id="c1", tool_name="echo_tool", success=True, output_text="echo_ok")

        treg = ToolRegistry()
        treg.register(_EchoTool())
        step_engine = StepEngine(tool_registry=treg, event_bus=_CaptureBus())
        req = AgentTaskRequest(
            task_id="task_sub_77",
            mission_id="mission_root_99",
            agent_type="test",
            objective="echo",
            execution_context=ExecutionContext(
                workspace_id=ws_id,
                user_id="usr_step",
                permitted_tools=("echo_tool",),
                max_steps=5,
            ),
        )
        res, _new_state = step_engine.execute_step(req, ExecutionState(task_id="task_sub_77"), "echo_tool", {})
        assert res.success is True
        assert len(published_events) >= 4
        for ev in published_events:
            assert ev.correlation_id == "mission_root_99"
            assert ev.causation_id == "task_sub_77"
    finally:
        WorkspaceRegistry.unregister(ws_id)

    # 2. GovernedToolRegistry: traza EXECUTION_ERROR en except Exception y topes duros max_bytes/timeout_s
    ws_root = tmp_path / "ws_gov"
    ws_root.mkdir()
    big_file = ws_root / "big.txt"
    big_file.write_bytes(b"A" * (1_048_576 + 512))
    (ws_root / "hello.py").write_text("print('ok')\n", encoding="utf-8")

    sandbox = LocalToolSandbox()
    sandbox.register_workspace_root("ws_gov", "u_gov", str(ws_root))
    registry = create_default_governed_registry(sandbox)

    def _boom_handler(_proposal: ToolCallProposal):
        raise RuntimeError("crash_handler_interno")

    registry.register_tool(
        GovernedToolDescriptor(
            tool_name="boom_tool",
            family="test",
            effect_class=ToolEffectClass.READ_ONLY,
            description="boom",
            allowed_roles=(SwarmAgentRole.DIRECTOR,),
            parameter_keys=(),
        ),
        _boom_handler,
    )

    with pytest.raises(RuntimeError, match="crash_handler_interno"):
        registry.execute_proposal(
            ToolCallProposal(
                proposal_id="prop_boom",
                mission_id="m_gov",
                branch_id="b_1",
                worker_id="w_1",
                agent_role=SwarmAgentRole.DIRECTOR,
                tool_name="boom_tool",
                arguments={},
                workspace_id="ws_gov",
                user_id="u_gov",
            )
        )
    recorded_traces = registry.list_traces(workspace_id="ws_gov")
    assert any(t.sandbox_verdict == "EXECUTION_ERROR" and t.tool_name == "boom_tool" for t in recorded_traces)

    # Tope duro max_bytes <= 1 MiB en read_file
    payload_read, _trace = registry.execute_proposal(
        ToolCallProposal(
            proposal_id="prop_read_cap",
            mission_id="m_gov",
            branch_id="b_1",
            worker_id="w_1",
            agent_role=SwarmAgentRole.DIRECTOR,
            tool_name="read_file",
            arguments={"path": "big.txt", "max_bytes": 50_000_000},
            workspace_id="ws_gov",
            user_id="u_gov",
        )
    )
    assert len(payload_read["content"].encode("utf-8")) == 1_048_576
    assert payload_read["truncated"] is True

    # Rechazo de max_bytes <= 0 (y registra traza EXECUTION_ERROR)
    with pytest.raises(ValueError, match="max_bytes"):
        registry.execute_proposal(
            ToolCallProposal(
                proposal_id="prop_read_neg",
                mission_id="m_gov",
                branch_id="b_1",
                worker_id="w_1",
                agent_role=SwarmAgentRole.DIRECTOR,
                tool_name="read_file",
                arguments={"path": "big.txt", "max_bytes": -5},
                workspace_id="ws_gov",
                user_id="u_gov",
            )
        )

    # Tope duro timeout_s <= 30.0 y max_output_bytes <= 1 MiB en run_whitelisted_command
    captured_sbx_req: List[Any] = []
    orig_run = sandbox.run_whitelisted_command

    def _spy_run(sbx_req):
        captured_sbx_req.append(sbx_req)
        return orig_run(sbx_req)

    sandbox.run_whitelisted_command = _spy_run
    registry.execute_proposal(
        ToolCallProposal(
            proposal_id="prop_cmd_cap",
            mission_id="m_gov",
            branch_id="b_1",
            worker_id="w_1",
            agent_role=SwarmAgentRole.DIRECTOR,
            tool_name="run_whitelisted_command",
            arguments={
                "argv": ["python", "hello.py"],
                "timeout_s": 9999.0,
                "max_output_bytes": 99_000_000,
            },
            workspace_id="ws_gov",
            user_id="u_gov",
        )
    )
    assert len(captured_sbx_req) == 1
    assert captured_sbx_req[0].timeout_s == 30.0
    assert captured_sbx_req[0].max_output_bytes == 1_048_576


# ==============================================================================
# P1-9 & P1-10: stream_chat RAG/failover, Ollama/RAG real-mode, MA_ws_req, TOCTOU
# ==============================================================================


def test_p1_9_stream_chat_emits_rag_metadata_and_pre_first_chunk_failover(
    tmp_path: Path,
) -> None:
    rag = LocalRAGStore(
        str(tmp_path / "rag_stream.db"),
        embedding_provider=DeterministicEmbeddingProvider(dimensions=128),
    )
    doc_priv = rag.ingest_document(
        workspace_id="ws_stream_rag",
        user_id="alice",
        relative_path="public_guide.md",
        content="# Guia Operativa\nCodigo de despliegue ORION_9921 para servidores remotos.\n",
        doc_format=DocumentFormat.MARKDOWN,
        privacy_classification=PrivacyClassification.PRIVATE,
    )
    rag.ingest_document(
        workspace_id="ws_stream_rag",
        user_id="alice",
        relative_path="local_secret.md",
        content="# Secreto Local\nClave interna LOCAL_ONLY_ORION_9921 nunca sale a remoto.\n",
        doc_format=DocumentFormat.MARKDOWN,
        privacy_classification=PrivacyClassification.LOCAL_ONLY,
    )

    remote_received_bodies: List[str] = []

    def local_fail_handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("local ollama offline")

    def remote_ok_handler(request: httpx.Request) -> httpx.Response:
        remote_received_bodies.append(request.content.decode("utf-8", errors="replace"))
        sse_body = (
            'data: {"choices":[{"delta":{"content":"Hola "}}]}\n\n'
            'data: {"choices":[{"delta":{"content":"desde remoto"}}]}\n\n'
            "data: [DONE]\n\n"
        )
        return httpx.Response(200, content=sse_body.encode("utf-8"), headers={"content-type": "text/event-stream"})

    local_adapter = OpenAICompatibleAdapter(
        OpenAICompatibleConfig(base_url="http://127.0.0.1:11434", model="local-m"),
        transport=httpx.MockTransport(local_fail_handler),
    )
    remote_adapter = OpenAICompatibleAdapter(
        OpenAICompatibleConfig(base_url="https://api.example.test", model="remote-m", api_key="sk-test"),
        transport=httpx.MockTransport(remote_ok_handler),
    )
    gw = IntelligenceGateway(
        local_adapter=local_adapter,
        remote_adapter=remote_adapter,
        rag_store=rag,
        offline_mode=False,
    )

    events = list(
        gw.stream_chat(
            IntelligenceGatewayRequest(
                workspace_id="ws_stream_rag",
                user_id="alice",
                messages=(ChatCompletionMessage(role="user", content="Indica ORION_9921"),),
                privacy_scope="PRIVATE",
                prefer_local=True,
                use_rag=True,
            )
        )
    )
    meta_ev = next(e for e in events if e.event == "meta")
    done_ev = next(e for e in events if e.event == "done")
    deltas = "".join(e.data["text"] for e in events if e.event == "delta")

    assert meta_ev.data["provider_used"] == "remote"
    assert meta_ev.data["routed_local"] is False
    assert doc_priv.source_ids[0] in meta_ev.data["rag_source_ids"]
    assert "rag_injection_alerts" in meta_ev.data
    assert doc_priv.source_ids[0] in done_ev.data["rag_source_ids"]
    assert deltas == "Hola desde remoto"
    # El chunk LOCAL_ONLY jamás debe viajar al proveedor remoto tras failover
    assert remote_received_bodies
    assert "LOCAL_ONLY_ORION_9921" not in remote_received_bodies[0]


def test_p1_9_gateway_ollama_host_unification_rag_real_mode_and_workspace_scoped_event_id(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. LocalRAGStore prohíbe fallback silencioso a DeterministicEmbeddingProvider en JARVIS_INFRA_MODE=real
    monkeypatch.setenv("JARVIS_INFRA_MODE", "real")
    with pytest.raises(RuntimeError, match="DeterministicEmbeddingProvider"):
        LocalRAGStore(str(tmp_path / "rag_real_fail.db"))

    # Con proveedor real explícito funciona y deriva embedding_model_id automáticamente
    ollama_emb = OllamaEmbeddingProvider(host_url="http://127.0.0.1:11434", model="nomic-embed-text")
    rag_real = LocalRAGStore(str(tmp_path / "rag_real_ok.db"), embedding_provider=ollama_emb)
    assert rag_real._embedding_model_id == "nomic-embed-text"

    # 2. get_intelligence_gateway unifica OLLAMA_HOST/JARVIS_OLLAMA_HOST y conecta LocalModelRuntimeProvider
    monkeypatch.delenv("OLLAMA_BASE_URL", raising=False)
    monkeypatch.delenv("OLLAMA_HOST", raising=False)
    monkeypatch.setenv("JARVIS_OLLAMA_HOST", "http://127.0.0.1:11439")
    monkeypatch.setenv("JARVIS_RAG_DB_PATH", str(tmp_path / "gw_real_rag.db"))
    monkeypatch.delenv("JARVIS_EMBEDDING_PROVIDER", raising=False)
    monkeypatch.setattr(gateway_api, "_intelligence_gateway_override", None)
    monkeypatch.setattr(gateway_api, "_rag_store_override", None)
    monkeypatch.setattr(gateway_api, "_default_rag_store", None)

    monkeypatch.setattr(gateway_api, "_resolve_from_active_container", lambda _name: None)
    try:
        gw = gateway_api.get_intelligence_gateway()
        assert gw._local_adapter is not None
        assert gw._local_adapter.config.base_url == "http://127.0.0.1:11439"
        assert isinstance(gw._local_runtime_provider, LocalModelRuntimeProvider)
        assert gw._local_runtime_provider.base_url == "http://127.0.0.1:11439"
        assert gw.rag_store is not None
        assert isinstance(gw.rag_store._embedding_provider, OllamaEmbeddingProvider)
    finally:
        gateway_api._default_rag_store = None

    # 3. CoreEngine.process() usa event_id=f"MA_{workspace_id}_{req_id}" (sin colisión cross-tenant)
    ws_1 = f"ws_idem_1_{uuid.uuid4().hex[:6]}"
    ws_2 = f"ws_idem_2_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_1)
    WorkspaceRegistry.register(ws_2)
    cfg = SystemConfiguration(
        infrastructure_mode="mock",
        db_path=str(tmp_path / "events_ma.db"),
        vector_db_path=str(tmp_path / "vec_ma.db"),
        telemetry_db_path=str(tmp_path / "tel_ma.db"),
    )
    container = DependencyContainer.build_default(cfg)
    bus = container.resolve("SystemEventBus")
    core = container.resolve("CoreEngine")
    store = container.resolve("EventStore")
    bus.start()
    core.start()
    try:
        shared_req_id = f"req_shared_{uuid.uuid4().hex[:8]}"
        r1 = core.process(
            CoreRequest(
                request_id=shared_req_id,
                channel_id="api",
                user_id="u1",
                workspace_id=ws_1,
                message="hola desde ws1",
                timestamp=time.time(),
            )
        )
        r2 = core.process(
            CoreRequest(
                request_id=shared_req_id,
                channel_id="api",
                user_id="u2",
                workspace_id=ws_2,
                message="hola desde ws2",
                timestamp=time.time(),
            )
        )
        assert r1.execution_id != "idempotent_cached"
        assert r2.execution_id != "idempotent_cached"
        ev1 = store.get_events_by_correlation(shared_req_id, ws_1)
        ev2 = store.get_events_by_correlation(shared_req_id, ws_2)
        assert any(e.event_id == f"MA_{ws_1}_{shared_req_id}" for e in ev1)
        assert any(e.event_id == f"MA_{ws_2}_{shared_req_id}" for e in ev2)
    finally:
        core.shutdown()
        bus.stop()
        container.shutdown_resources()
        WorkspaceRegistry.unregister(ws_1)
        WorkspaceRegistry.unregister(ws_2)


def test_p1_10_encrypted_sync_closes_toctou_replay_and_outbound_seq_atomicity(
    tmp_path: Path,
) -> None:
    ws_id = "ws_toctou_sync"
    dev_a = DeviceIdentity(device_id="dev_a")
    dev_b = DeviceIdentity(device_id="dev_b")

    km_a = DeviceKeyManager(workspace_id=ws_id, user_id="alice", identity=dev_a)
    km_b = DeviceKeyManager(workspace_id=ws_id, user_id="alice", identity=dev_b)

    # Inscribir mutuamente con SAS verificado y misma WEK epoch 1
    km_a.register_verified_peer(
        device_id=dev_b.device_id,
        user_id="alice",
        ed25519_public_key=dev_b.ed25519_public_bytes,
        x25519_public_key=dev_b.x25519_public_bytes,
        sas_code="SAS-PAIR-01",
    )
    km_b.register_verified_peer(
        device_id=dev_a.device_id,
        user_id="alice",
        ed25519_public_key=dev_a.ed25519_public_bytes,
        x25519_public_key=dev_a.x25519_public_bytes,
        sas_code="SAS-PAIR-01",
    )
    km_b.install_epoch_key(1, km_a.get_wek(1))

    tx_a = EncryptedSyncTransport(km_a, cursor_db_path=str(tmp_path / "cur_a.db"))
    tx_b = EncryptedSyncTransport(km_b, cursor_db_path=str(tmp_path / "cur_b.db"))

    rec = SyncDeltaRecord(
        memory_id="mem_sync_1",
        workspace_id=ws_id,
        memory_type=MemoryType.SEMANTIC,
        content="Dato sincronizado seguro",
        privacy_classification=PrivacyClassification.PRIVATE,
    )

    # 1. Si falla el firmado en pack_delta_batch, _outbound_seq NO avanza
    orig_sign = dev_a.sign

    def _fail_sign(_data: bytes) -> bytes:
        raise RuntimeError("hsm signing error")

    dev_a.sign = _fail_sign  # type: ignore[method-assign]
    with pytest.raises(RuntimeError, match="hsm signing error"):
        tx_a.pack_delta_batch(records=(rec,))
    assert tx_a._outbound_seq == 0
    dev_a.sign = orig_sign  # type: ignore[method-assign]

    env = tx_a.pack_delta_batch(records=(rec,))
    assert env.seq_start == 1 and env.seq_end == 1

    # 2. Carrera TOCTOU concurrente: 8 hilos envían el MISMO sobre simultáneamente a receive_delta_batch
    barrier = threading.Barrier(8)

    def _race_receive(_i: int) -> str:
        barrier.wait()
        try:
            tx_b.receive_delta_batch(env)
            return "ACCEPTED"
        except SyncSecurityError:
            return "REJECTED_REPLAY"

    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(_race_receive, range(8)))

    assert outcomes.count("ACCEPTED") == 1
    assert outcomes.count("REJECTED_REPLAY") == 7


# ==============================================================================
# P2 (SEC-03): Rate limit dedicado por (client_ip, username) en POST /api/v1/auth/login
# ==============================================================================


def test_p2_sec03_login_rate_limit_blocks_after_5_failures_with_retry_after_and_resets_on_success(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "true")
    ws_id = f"ws_p2_sec03_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_id)

    cfg = SystemConfiguration(
        infrastructure_mode="mock",
        db_path=str(tmp_path / "events.db"),
        vector_db_path=str(tmp_path / "vector.db"),
        telemetry_db_path=str(tmp_path / "tel.db"),
    )
    container = DependencyContainer.build_default(cfg)
    cred_store = container.resolve("CredentialStore")
    id_provider = container.resolve("IdentityProvider")

    for uname, pwd in (("alice_sec03", "ValidPass!2026A"), ("bob_sec03", "ValidPass!2026B")):
        cred_store.register_user(uname, pwd)
        id_provider.register_identity(
            UserIdentity(
                user_id=f"usr_{uname}",
                username=uname,
                role=Role.OPERATOR,
                permissions=["read"],
                metadata={"workspaces": [ws_id]},
            )
        )

    orig_overrides = dict(gateway_api.app.dependency_overrides)
    gateway_api.app.dependency_overrides[gateway_api.get_container] = lambda: container
    gateway_api.reset_login_rate_limiter()
    try:
        with TestClient(gateway_api.app) as client:
            # (a) 5 intentos fallidos en POST /api/v1/auth/login -> 401 (normalizando username en minúsculas)
            for idx in range(5):
                variant_user = "Alice_Sec03" if idx % 2 == 0 else "alice_sec03"
                resp = client.post(
                    "/api/v1/auth/login",
                    json={"username": variant_user, "password": "wrong-password"},
                )
                assert resp.status_code == 401, f"Intento fallido #{idx + 1} debía devolver 401"

            # (b) 6.º intento dentro de los 60 s -> 429 con cabecera Retry-After numérica (> 0)
            blocked = client.post(
                "/api/v1/auth/login",
                json={"username": "ALICE_SEC03", "password": "wrong-password"},
            )
            assert blocked.status_code == 429
            retry_after_hdr = blocked.headers.get("retry-after")
            assert retry_after_hdr is not None and retry_after_hdr.isdigit()
            assert 0 < int(retry_after_hdr) <= 60

            # (c) Otra clave (client_ip, bob_sec03) no queda bloqueada por alice_sec03;
            # además, tras fallos previos (<5), un login exitoso resetea el contador y
            # permite fallar 5 veces nuevas antes de volver a recibir 429.
            for idx in range(4):
                r_bob_fail = client.post(
                    "/api/v1/auth/login",
                    json={"username": "bob_sec03", "password": "bad-password"},
                )
                assert r_bob_fail.status_code == 401, f"Fallo previo bob #{idx + 1} debía devolver 401"

            r_bob_ok = client.post(
                "/api/v1/auth/login",
                json={"username": "bob_sec03", "password": "ValidPass!2026B"},
            )
            assert r_bob_ok.status_code == 200
            assert r_bob_ok.json()["username"] == "bob_sec03"

            # Tras el login exitoso de bob_sec03, el contador debe estar en 0 (5 fallos -> 401, 6.º -> 429)
            for idx in range(5):
                r_bob_after = client.post(
                    "/api/v1/auth/login",
                    json={"username": "bob_sec03", "password": "bad-password-again"},
                )
                assert r_bob_after.status_code == 401, f"Post-reset fallo bob #{idx + 1} debía devolver 401"

            r_bob_blocked = client.post(
                "/api/v1/auth/login",
                json={"username": "bob_sec03", "password": "bad-password-again"},
            )
            assert r_bob_blocked.status_code == 429
            bob_retry = r_bob_blocked.headers.get("retry-after")
            assert bob_retry is not None and bob_retry.isdigit() and int(bob_retry) > 0

            # Tras limpiar/expirar el bloqueo de alice_sec03, un login válido vuelve a funcionar
            gateway_api.reset_login_rate_limiter()
            r_alice_ok = client.post(
                "/api/v1/auth/login",
                json={"username": "alice_sec03", "password": "ValidPass!2026A"},
            )
            assert r_alice_ok.status_code == 200
    finally:
        gateway_api.reset_login_rate_limiter()
        gateway_api.app.dependency_overrides.clear()
        gateway_api.app.dependency_overrides.update(orig_overrides)
        container.shutdown_resources()
        WorkspaceRegistry.unregister(ws_id)
