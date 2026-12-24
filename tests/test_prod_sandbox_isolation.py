"""
Suite P0 de Producción (Fase 3): Sandbox Runner Real, Aislamiento _socket/Filesystem,
PluginSandbox Fail-Closed, Unificación DI / Runtime 24/7, Hosts Locales Confiables y
Streaming Seguro en ModelRouter.
"""

import json
import os
from pathlib import Path
import sys
import time
from typing import Iterator
import uuid

from fastapi.testclient import TestClient
import httpx
import pytest

from jarvis.adapters.base import BaseLLMAdapter
from jarvis.adapters.contracts import LLMRequest, LLMResponse
from jarvis.adapters.gemini_adapter import GeminiOpenAICompatibleBridge
from jarvis.adapters.local_runtime import LocalModelRuntimeProvider, LocalRuntimeBackend
from jarvis.adapters.model_router import ModelRouter
from jarvis.adapters.openai_compatible import (
    ChatCompletionMessage,
    OpenAICompatibleAdapter,
    OpenAICompatibleConfig,
    OpenAICompatibleRequest,
    PrivacyEgressViolationError,
    is_trusted_local_base_url,
)
from jarvis.agents.budget import SharedMissionBudget
from jarvis.agents.capabilities.llm import DummyLLMClient, LLMCapability
from jarvis.agents.contracts import (
    MissionBudgetSpec,
    SandboxExecutionRequest,
    SwarmAgentRole,
    ToolCallProposal,
)
from jarvis.agents.tool_sandbox import (
    LocalToolSandbox,
    SandboxIsolationBackend,
    SandboxViolationError,
)
from jarvis.agents.tools.exec_tools import ExecutePythonTool, ShellCommandTool
from jarvis.bootstrap.configuration import SystemConfiguration
from jarvis.bootstrap.container import DependencyContainer
from jarvis.bootstrap.providers import SystemProviders
from jarvis.core.contracts import CoreRequest
from jarvis.events.workspace_registry import WorkspaceRegistry
from jarvis.gateway import api as gateway_api
from jarvis.gateway.cockpit_service import CockpitTelemetryService
from jarvis.gateway.intelligence_gateway import (
    IntelligenceGateway,
    IntelligenceGatewayRequest,
)
from jarvis.memory.embedding import (
    DeterministicEmbeddingProvider,
    GeminiEmbeddingProvider,
    HybridSemanticEmbeddingProvider,
    OllamaEmbeddingProvider,
)
from jarvis.memory.sync_network import SQLiteSyncOutbox, SyncNodeEndpoint
from jarvis.plugins import (
    PluginLoader,
    PluginManifest,
    PluginMetadata,
    PluginRegistry,
    PluginSandbox,
    PluginSignature,
)
from jarvis.plugins.sandbox import PluginSandboxError
from jarvis.rag import LocalRAGStore
from jarvis.resilience.contracts import CircuitState
from jarvis.runtime import RuntimeEngine, create_runtime_api_app
from jarvis.runtime.autonomy_daemon import AutonomyDaemonRunner, DaemonLifecycleState
from jarvis.runtime.autonomy_engine import AutonomyCandidateAction
from jarvis.voice import LocalVoicePipeline


# ==============================================================================
# 1. Bloqueo de Flags Peligrosos de Python, Limpieza _no_net_dir y Backend SO
# ==============================================================================


def test_01_python_dangerous_flags_and_interactive_mode_blocked(tmp_path: Path) -> None:
    ws_root = tmp_path / "ws_flags"
    ws_root.mkdir()
    ok_script = ws_root / "ok.py"
    ok_script.write_text("print('sandbox_ok')\n", encoding="utf-8")

    with LocalToolSandbox() as sandbox:
        sandbox.register_workspace_root("ws_p3", "operator", str(ws_root))

        forbidden_argvs = [
            (sys.executable, "-S", "ok.py"),
            (sys.executable, "-I", "ok.py"),
            (sys.executable, "-E", "ok.py"),
            (sys.executable, "-c", "print(1)"),
            (sys.executable, "--command", "print(1)"),
            (sys.executable, "-m", "http.server"),
            (sys.executable, "-i", "ok.py"),
            (sys.executable, "-Sc", "print(1)"),
            (sys.executable, "-Ei", "ok.py"),
            (sys.executable,),
            (sys.executable, "ok.txt"),
        ]
        for argv in forbidden_argvs:
            req = SandboxExecutionRequest(
                request_id="req_flag",
                workspace_id="ws_p3",
                user_id="operator",
                tool_name="run_whitelisted_command",
                argv=argv,
                privacy_scope="LOCAL_ONLY",
            )
            with pytest.raises(SandboxViolationError) as exc:
                sandbox.run_whitelisted_command(req)
            assert exc.value.verdict in ("FORBIDDEN_PYTHON_FLAG", "SHELL_INJECTION_BLOCKED")

        # Script .py legítimo dentro del workspace SÍ se ejecuta
        res = sandbox.run_whitelisted_command(
            SandboxExecutionRequest(
                request_id="req_ok",
                workspace_id="ws_p3",
                user_id="operator",
                tool_name="run_whitelisted_command",
                argv=(sys.executable, "ok.py"),
                privacy_scope="LOCAL_ONLY",
            )
        )
        assert res.allowed is True
        assert res.exit_code == 0
        assert "sandbox_ok" in res.stdout

        hook_dir = sandbox._no_net_dir
        assert hook_dir is not None and os.path.isdir(hook_dir)

    # Al salir del context manager (close()), _no_net_dir queda eliminado del disco
    assert not os.path.exists(hook_dir)


def test_02_raw_underscore_socket_and_outside_workspace_reads_blocked(tmp_path: Path) -> None:
    ws_base = tmp_path / "workspaces"
    outside = tmp_path / "outside_secrets"
    ws_base.mkdir()
    outside.mkdir()
    secret_file = outside / "master.key"
    secret_file.write_text("TOP_SECRET_OUTSIDE_KEY", encoding="utf-8")

    sandbox = LocalToolSandbox()
    try:
        py_tool = ExecutePythonTool(workspace_root=str(ws_base), sandbox=sandbox)
        sh_tool = ShellCommandTool(workspace_root=str(ws_base), sandbox=sandbox)

        # 1. Evasión directa vía módulo C `_socket` bloqueada por sys.addaudithook
        res_raw_sock = py_tool.execute(
            "ws_iso",
            {
                "code": (
                    "import _socket\n"
                    "s = _socket.socket(_socket.AF_INET, _socket.SOCK_STREAM)\n"
                    "s.settimeout(1.0)\n"
                    "s.connect(('93.184.216.34', 80))\n"
                ),
                "privacy_scope": "LOCAL_ONLY",
            },
        )
        assert res_raw_sock.success is False
        assert res_raw_sock.data["sandbox_verdict"] == "NETWORK_EGRESS_BLOCKED"

        # 2. Lectura fuera del workspace desde Python bloqueada fail-closed
        res_read_outside = py_tool.execute(
            "ws_iso",
            {
                "code": f"print(open({str(secret_file)!r}, 'r', encoding='utf-8').read())\n",
                "privacy_scope": "LOCAL_ONLY",
            },
        )
        assert res_read_outside.success is False
        assert res_read_outside.data["sandbox_verdict"] == "PATH_TRAVERSAL_BLOCKED"
        assert "TOP_SECRET_OUTSIDE_KEY" not in (res_read_outside.output_text or "")

        # 3. Listado de directorio fuera del workspace bloqueado
        res_list_outside = py_tool.execute(
            "ws_iso",
            {
                "code": f"import os\nprint(os.listdir({str(outside)!r}))\n",
                "privacy_scope": "LOCAL_ONLY",
            },
        )
        assert res_list_outside.success is False
        assert res_list_outside.data["sandbox_verdict"] == "PATH_TRAVERSAL_BLOCKED"

        # 4. Lectura/escritura dentro del workspace permitida
        res_ok = py_tool.execute(
            "ws_iso",
            {
                "code": (
                    "with open('local_note.txt', 'w', encoding='utf-8') as f:\n"
                    "    f.write('hola_workspace')\n"
                    "print(open('local_note.txt', 'r', encoding='utf-8').read())\n"
                ),
                "privacy_scope": "LOCAL_ONLY",
            },
        )
        assert res_ok.success is True
        assert "hola_workspace" in res_ok.output_text

        # 5. ShellCommandTool enruta python por LocalToolSandbox y bloquea flags -I/-S/-c/-m
        for bad_cmd in ("python -S script.py", "python -I script.py", "python -c print(1)", "python -m http.server"):
            sh_res = sh_tool.execute("ws_iso", {"command": bad_cmd})
            assert sh_res.success is False
            assert sh_res.data["sandbox_verdict"] in ("FORBIDDEN_PYTHON_FLAG", "SHELL_INJECTION_BLOCKED")

        # 6. SandboxIsolationBackend reporta descripción coherente de plataforma/límites
        backend_info = SandboxIsolationBackend().describe()
        assert backend_info["backend"]
        assert backend_info["default_memory_mb"] >= 64
    finally:
        sandbox.close()


# ==============================================================================
# 2. PluginSandbox Fail-Closed en Producción (Firmado + Fuera de Proceso)
# ==============================================================================


def test_03_plugin_sandbox_fail_closed_in_production_and_out_of_process_rpc(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("JARVIS_ENV", "production")
    signing_key = "prod-plugin-hmac-signing-key-32bytes!"
    monkeypatch.setenv("JARVIS_PLUGIN_SIGNING_KEY", signing_key)

    plugin_dir = tmp_path / "plugins_ws"
    plugin_dir.mkdir()
    good_plugin = plugin_dir / "echo_plugin.py"
    good_plugin.write_text(
        "import json, sys\n"
        "req = json.loads(sys.stdin.read() or '{}')\n"
        "print(json.dumps({'ok': True, 'echo': req.get('msg', '')}))\n",
        encoding="utf-8",
    )
    evil_plugin = plugin_dir / "evil_plugin.py"
    evil_plugin.write_text(
        "import _socket\n"
        "s = _socket.socket(_socket.AF_INET, _socket.SOCK_STREAM)\n"
        "s.connect(('93.184.216.34', 80))\n",
        encoding="utf-8",
    )

    meta = PluginMetadata(plugin_id="plg_echo", name="Echo", version="1.0.0", author="JARVIS")
    unsigned_manifest = PluginManifest(
        metadata=meta,
        signature=PluginSignature(plugin_id="plg_echo", version="1.0.0", hash_signature="forged", author="JARVIS"),
        permissions=["read"],
    )
    valid_sig = PluginLoader.sign_manifest(unsigned_manifest, signing_key)
    signed_manifest = PluginManifest(
        metadata=meta,
        signature=PluginSignature(plugin_id="plg_echo", version="1.0.0", hash_signature=valid_sig, author="JARVIS"),
        permissions=["read"],
    )

    with LocalToolSandbox() as tsb:
        tsb.register_workspace_root("ws_plg", "admin", str(plugin_dir))
        psb = PluginSandbox(allowed_permissions=["read", "execute"], tool_sandbox=tsb, signing_key=signing_key)
        loader = PluginLoader(PluginRegistry(), sandbox=psb, signing_key=signing_key)

        # 1. En producción rechaza plugin sin firma válida
        assert loader.load_plugin(unsigned_manifest, entrypoint_script="echo_plugin.py", workspace_id="ws_plg", user_id="admin") is False
        # 2. En producción rechaza plugin firmado SIN entrypoint .py aislado fuera de proceso
        assert loader.load_plugin(signed_manifest) is False
        # 3. En producción acepta plugin firmado CON entrypoint .py verificado
        assert loader.load_plugin(signed_manifest, entrypoint_script="echo_plugin.py", workspace_id="ws_plg", user_id="admin") is True

        # 4. Ejecución JSON-RPC fuera de proceso vía LocalToolSandbox funciona
        rpc_out = psb.execute_out_of_process(
            signed_manifest,
            workspace_id="ws_plg",
            user_id="admin",
            plugin_root=str(plugin_dir),
            entrypoint_script="echo_plugin.py",
            rpc_payload={"msg": "hola_rpc"},
            privacy_scope="LOCAL_ONLY",
        )
        assert rpc_out == {"ok": True, "echo": "hola_rpc"}

        # 5. Incluso un plugin firmado NO puede abrir sockets externos bajo LOCAL_ONLY
        with pytest.raises(PluginSandboxError) as exc_evil:
            psb.execute_out_of_process(
                signed_manifest,
                workspace_id="ws_plg",
                user_id="admin",
                plugin_root=str(plugin_dir),
                entrypoint_script="evil_plugin.py",
                rpc_payload={},
                privacy_scope="LOCAL_ONLY",
            )
        assert "NETWORK_EGRESS_BLOCKED" in str(exc_evil.value)


# ==============================================================================
# 3. Hosts Locales Confiables (http://ollama:11434) y Cero Fallbacks Mock
# ==============================================================================


def test_04_trusted_local_llm_hosts_allows_docker_ollama_and_blocks_public_hosts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("JARVIS_TRUSTED_LOCAL_LLM_HOSTS", raising=False)
    # Sin variable, http://ollama:11434 se rechaza por defecto (solo loopback)
    assert is_trusted_local_base_url("http://127.0.0.1:11434") is True
    assert is_trusted_local_base_url("http://ollama:11434") is False

    # Con JARVIS_TRUSTED_LOCAL_LLM_HOSTS explícito, ollama y host.docker.internal son aceptados,
    # pero IPs/dominios públicos siguen rechazados incluso si alguien intenta inyectarlos.
    monkeypatch.setenv(
        "JARVIS_TRUSTED_LOCAL_LLM_HOSTS",
        "127.0.0.1,localhost,::1,ollama,host.docker.internal,api.openai.com,8.8.8.8",
    )
    assert is_trusted_local_base_url("http://ollama:11434") is True
    assert is_trusted_local_base_url("http://host.docker.internal:11434") is True
    assert is_trusted_local_base_url("https://api.openai.com") is False
    assert is_trusted_local_base_url("http://8.8.8.8:11434") is False

    # LocalModelRuntimeProvider y OpenAICompatibleAdapter aceptan http://ollama:11434 bajo LOCAL_ONLY
    captured_urls = []

    def _mock_ollama(request: httpx.Request) -> httpx.Response:
        captured_urls.append(str(request.url))
        return httpx.Response(
            200,
            json={
                "model": "llama3",
                "choices": [{"message": {"content": "ok desde docker ollama"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 4, "total_tokens": 9},
            },
        )

    runtime_prov = LocalModelRuntimeProvider(
        backend=LocalRuntimeBackend.OLLAMA,
        base_url="http://ollama:11434",
        transport=httpx.MockTransport(_mock_ollama),
    )
    assert runtime_prov.base_url == "http://ollama:11434"

    local_adp = OpenAICompatibleAdapter(
        OpenAICompatibleConfig(base_url="http://ollama:11434", model="llama3", offline_mode=True),
        transport=httpx.MockTransport(_mock_ollama),
    )
    igw = IntelligenceGateway(local_adapter=local_adp, offline_mode=True)
    assert igw.health().local_provider_loopback_valid is True
    resp = igw.chat(
        IntelligenceGatewayRequest(
            workspace_id="ws_docker",
            user_id="hector",
            messages=(ChatCompletionMessage(role="user", content="ping"),),
            privacy_scope="LOCAL_ONLY",
        )
    )
    assert resp.routed_local is True
    assert resp.content == "ok desde docker ollama"
    assert captured_urls[0].startswith("http://ollama:11434/")

    # Dominio público siempre bloqueado bajo LOCAL_ONLY
    with pytest.raises(PrivacyEgressViolationError):
        OpenAICompatibleAdapter(
            OpenAICompatibleConfig(base_url="https://api.openai.com", model="gpt-4o"),
            transport=httpx.MockTransport(_mock_ollama),
        ).chat_complete(
            OpenAICompatibleRequest(
                messages=(ChatCompletionMessage(role="user", content="leak"),),
                privacy_scope="LOCAL_ONLY",
            )
        )


def test_05_real_mode_forbids_dummy_llm_and_deterministic_embeddings(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("JARVIS_INFRA_MODE", "real")
    monkeypatch.setenv("JARVIS_LLM_PROVIDER", "router")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("JARVIS_EMBEDDING_PROVIDER", raising=False)
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://ollama:11434")

    # 1. DummyLLMClient prohibido en modo real
    with pytest.raises(ValueError, match="DummyLLMClient prohibido"):
        LLMCapability()
    with pytest.raises(ValueError, match="DummyLLMClient prohibido"):
        LLMCapability(client=DummyLLMClient(), allow_dummy=False)

    # 2. En modo real sin GEMINI_API_KEY, provide_embedding_provider selecciona OllamaEmbeddingProvider
    cfg = SystemConfiguration(
        environment="development",
        infrastructure_mode="real",
        llm_provider="router",
        ollama_host="http://ollama:11434",
        db_path=str(tmp_path / "ev.db"),
        vector_db_path=str(tmp_path / "vec.db"),
        telemetry_db_path=str(tmp_path / "tel.db"),
    )
    emb = SystemProviders.provide_embedding_provider(cfg)
    assert isinstance(emb, (OllamaEmbeddingProvider, HybridSemanticEmbeddingProvider))
    assert not isinstance(emb, DeterministicEmbeddingProvider)
    ollama_emb = emb._ollama if isinstance(emb, HybridSemanticEmbeddingProvider) else emb
    assert isinstance(ollama_emb, OllamaEmbeddingProvider)
    assert ollama_emb.host_url == "http://ollama:11434"

    # 3. Forzar JARVIS_EMBEDDING_PROVIDER=deterministic en modo real falla fail-closed
    monkeypatch.setenv("JARVIS_EMBEDDING_PROVIDER", "deterministic")
    with pytest.raises(ValueError, match="DeterministicEmbeddingProvider prohibido"):
        SystemProviders.provide_embedding_provider(cfg)

    # 4. Con GEMINI_API_KEY selecciona GeminiEmbeddingProvider (directo o dentro de HybridSemanticEmbeddingProvider)
    monkeypatch.delenv("JARVIS_EMBEDDING_PROVIDER", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "AIza-fake-test-key-123456")
    emb_gem = SystemProviders.provide_embedding_provider(cfg)
    assert isinstance(emb_gem, (GeminiEmbeddingProvider, HybridSemanticEmbeddingProvider))
    assert not isinstance(emb_gem, DeterministicEmbeddingProvider)
    gem_inner = emb_gem._gemini if isinstance(emb_gem, HybridSemanticEmbeddingProvider) else emb_gem
    assert isinstance(gem_inner, GeminiEmbeddingProvider)


# ==============================================================================
# 4. Unificación DI + RuntimeEngine + Lifespan + Telemetría Real Cockpit
# ==============================================================================


def test_06_unified_di_container_runtime_lifespan_and_cockpit_traces(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws_id = f"ws_di_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_id)
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "false")
    monkeypatch.setenv("JARVIS_TRUSTED_LOCAL_LLM_HOSTS", "127.0.0.1,localhost,::1,ollama,host.docker.internal")
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://ollama:11434")
    monkeypatch.setenv("JARVIS_OLLAMA_MODEL", "qwen3:8b")
    monkeypatch.setenv("GEMINI_API_KEY", "AIza-test-remote-bridge-key")
    monkeypatch.setenv("JARVIS_AUTONOMY_DAEMON_ENABLED", "true")
    monkeypatch.setenv("JARVIS_MCP_ENABLED", "false")

    cfg = SystemConfiguration(
        environment="test",
        infrastructure_mode="real",
        llm_provider="ollama",
        ollama_host="http://ollama:11434",
        ollama_model="qwen3:8b",
        default_workspace_id=ws_id,
        db_path=str(tmp_path / "jarvis.db"),
        vector_db_path=str(tmp_path / "vector.db"),
        telemetry_db_path=str(tmp_path / "telemetry.db"),
    )

    # Limpiar overrides previos
    gateway_api.register_intelligence_gateway(None)
    gateway_api.register_rag_store(None)
    gateway_api.register_cockpit_service(None)
    gateway_api.register_voice_pipeline(None)
    gateway_api.register_sync_endpoint(ws_id, None)

    api_app = create_runtime_api_app(config=cfg)
    try:
        with TestClient(api_app) as client:
            rt: RuntimeEngine = api_app.state.runtime
            c: DependencyContainer = rt.container

            igw = c.resolve("IntelligenceGateway")
            rag = c.resolve("LocalRAGStore")
            cockpit = c.resolve("CockpitTelemetryService")
            sync_ep = c.resolve("SyncNodeEndpoint")
            voice = c.resolve("LocalVoicePipeline")
            daemon = c.resolve("AutonomyDaemonRunner")
            swarm_factory = c.resolve("SwarmDirectorFactory")

            # Instancias únicas compartidas entre DI y FastAPI
            assert isinstance(igw, IntelligenceGateway)
            assert isinstance(rag, LocalRAGStore)
            assert isinstance(cockpit, CockpitTelemetryService)
            assert isinstance(sync_ep, SyncNodeEndpoint)
            assert isinstance(sync_ep.outbox, SQLiteSyncOutbox)
            assert isinstance(voice, LocalVoicePipeline)
            assert isinstance(daemon, AutonomyDaemonRunner)
            assert daemon.state == DaemonLifecycleState.RUNNING

            assert gateway_api.get_intelligence_gateway() is igw
            assert gateway_api.get_rag_store() is rag
            assert gateway_api.get_cockpit_service() is cockpit
            assert gateway_api.get_voice_pipeline() is voice
            assert gateway_api.get_sync_endpoint(ws_id) is sync_ep

            # IntelligenceGateway cableado a http://ollama:11434 local + Gemini remoto + RAG compartido
            assert igw._local_adapter is not None
            assert igw._local_adapter.config.base_url == "http://ollama:11434"
            assert igw._local_adapter.config.model == "qwen3:8b"
            assert isinstance(igw._remote_adapter, GeminiOpenAICompatibleBridge)
            assert igw.rag_store is rag
            assert isinstance(
                rag._embedding_provider,
                (OllamaEmbeddingProvider, HybridSemanticEmbeddingProvider),
            )
            assert not isinstance(rag._embedding_provider, DeterministicEmbeddingProvider)
            rag_ollama = (
                rag._embedding_provider._ollama
                if isinstance(rag._embedding_provider, HybridSemanticEmbeddingProvider)
                else rag._embedding_provider
            )
            assert isinstance(rag_ollama, OllamaEmbeddingProvider)
            assert rag_ollama.host_url == "http://ollama:11434"

            # Endpoints HTTP vivos responden con los singletons unificados
            res_health = client.get("/v1/intelligence/health", headers={"X-Workspace-ID": ws_id})
            assert res_health.status_code == 200
            assert res_health.json()["local_provider_loopback_valid"] is True
            assert res_health.json()["remote_provider_configured"] is True

            # Trazas reales hacia el único CockpitTelemetryService desde:
            # 1) CoreEngine + AgentExecutor
            core = c.resolve("CoreEngine")
            core.process(
                CoreRequest(
                    request_id="req_trace_core",
                    channel_id="api",
                    user_id="hector",
                    workspace_id=ws_id,
                    message="ping",
                    metadata={"user_id": "hector"},
                    timestamp=time.time(),
                )
            )
            from jarvis.agents.contracts import AgentTaskRequest, ExecutionContext

            agent_engine = c.resolve("AgentEngine")
            agent_engine.execute_task(
                AgentTaskRequest(
                    task_id="task_hc_1",
                    mission_id="req_trace_core",
                    agent_type="MISSION_HEALTH_CHECK",
                    objective="Verificar salud del agente",
                    execution_context=ExecutionContext(
                        workspace_id=ws_id,
                        user_id="hector",
                        security_policies={"user_id": "hector"},
                    ),
                    parameters={"user_id": "hector"},
                )
            )
            # 2) SwarmDirector
            budget = SharedMissionBudget(
                "m_swarm_trace",
                MissionBudgetSpec(
                    max_tokens=1000,
                    max_cost_usd=1.0,
                    max_steps=5,
                    max_wall_time_s=10.0,
                    max_tool_calls=5,
                ),
            )
            director = swarm_factory(mission_id="m_swarm_trace", budget=budget)
            ws_dir = tmp_path / "swarm_ws"
            ws_dir.mkdir()
            c.resolve("LocalToolSandbox").register_workspace_root(ws_id, "hector", str(ws_dir))
            (ws_dir / "hello.txt").write_text("hola", encoding="utf-8")
            director.execute_governed_tool(
                ToolCallProposal(
                    proposal_id="prop_1",
                    mission_id="m_swarm_trace",
                    branch_id="b1",
                    worker_id="w1",
                    agent_role=SwarmAgentRole.RESEARCHER,
                    workspace_id=ws_id,
                    user_id="hector",
                    tool_name="read_file",
                    arguments={"path": "hello.txt"},
                ),
                caller_role=SwarmAgentRole.DIRECTOR,
            )
            # 3) AutonomyDaemonRunner
            daemon.user_id = "hector"
            daemon.run_once(
                [
                    AutonomyCandidateAction(
                        action_id="act_1",
                        workspace_id=ws_id,
                        action_name="health_probe",
                        window_bucket="2026-12-13T23",
                        description="Chequeo rutinario",
                        is_mutating=False,
                    )
                ],
                executor=lambda _cand: "ok",
            )

            traces = cockpit.list_tool_traces(workspace_id=ws_id, user_id="hector", limit=50)
            worker_ids = {t.worker_id for t in traces}
            assert "CoreEngine" in worker_ids
            assert any(w == "w1" for w in worker_ids)
            assert any(w.startswith("AutonomyDaemon:") for w in worker_ids)
            assert "MISSION_HEALTH_CHECK" in {t.tool_name for t in traces}

            # Verificar que /v1/intelligence/tools/traces devuelve esas trazas reales
            res_traces = client.get(
                "/v1/intelligence/tools/traces",
                headers={"X-Workspace-ID": ws_id, "X-User-ID": "hector"},
            )
            assert res_traces.status_code == 200
            assert len(res_traces.json()["traces"]) >= 3

        # Tras salir del lifespan, AutonomyDaemonRunner quedó apagado limpiamente (STOPPED)
        assert daemon.state == DaemonLifecycleState.STOPPED
    finally:
        WorkspaceRegistry.unregister(ws_id)


# ==============================================================================
# 5. ModelRouter.generate_stream(): CircuitBreaker, Tokens y No-Concatenación
# ==============================================================================


class _StubStreamAdapter(BaseLLMAdapter):
    def __init__(
        self,
        provider_name: str,
        *,
        chunks_before_error=(),
        raise_error: bool = False,
        error_msg: str = "stream broken",
    ) -> None:
        super().__init__(provider_name=provider_name, default_model=f"{provider_name}-model")
        self._chunks = list(chunks_before_error)
        self._raise_error = raise_error
        self._error_msg = error_msg
        self.stream_calls = 0

    def generate(self, request: LLMRequest) -> LLMResponse:
        return LLMResponse(
            text_output="ok",
            model_name=self.default_model,
            provider_name=self.provider_name,
            success=True,
        )

    def generate_stream(self, request: LLMRequest) -> Iterator[str]:
        self.stream_calls += 1
        for ch in self._chunks:
            yield ch
        if self._raise_error:
            raise RuntimeError(self._error_msg)


def test_07_model_router_generate_stream_no_concatenation_circuit_breaker_and_tokens() -> None:
    # Caso A: Primario falla DESPUÉS de emitir chunks -> NO concatena secundario, emite evento SSE error/truncado y contabiliza tokens
    primary_mid_fail = _StubStreamAdapter(
        "primary_stream",
        chunks_before_error=["Hola ", "mundo "],
        raise_error=True,
        error_msg="upstream reset",
    )
    secondary_should_not_run = _StubStreamAdapter(
        "secondary_stream",
        chunks_before_error=["CONCATENADO_PROHIBIDO"],
        raise_error=False,
    )
    router = ModelRouter(
        adapters=[primary_mid_fail, secondary_should_not_run],
        failure_threshold=2,
        reset_timeout_seconds=60.0,
    )

    out = list(router.generate_stream(LLMRequest(prompt="Saluda en streaming", workspace_id="ws_stream")))
    assert out[:2] == ["Hola ", "mundo "]
    assert len(out) == 3
    assert out[2].startswith("event: error\ndata: ")
    err_payload = json.loads(out[2].split("data: ", 1)[1].strip())
    assert err_payload["error"] == "stream_truncated"
    assert err_payload["truncated"] is True
    assert err_payload["provider"] == "primary_stream"
    assert "CONCATENADO_PROHIBIDO" not in "".join(out)
    assert secondary_should_not_run.stream_calls == 0

    usage = router.get_workspace_usage("ws_stream")
    assert usage["calls"] == 1
    assert usage["prompt_tokens"] > 0
    assert usage["completion_tokens"] > 0

    # Segundo fallo abre el CircuitBreaker del primario
    _ = list(router.generate_stream(LLMRequest(prompt="Segundo intento", workspace_id="ws_stream")))
    assert router._breakers[router._breaker_key(primary_mid_fail)].state == CircuitState.OPEN

    # Tercer intento salta el primario (OPEN sin llamarlo) y hace failover limpio al secundario
    calls_before = primary_mid_fail.stream_calls
    out3 = list(router.generate_stream(LLMRequest(prompt="Tercer intento", workspace_id="ws_stream")))
    assert primary_mid_fail.stream_calls == calls_before
    assert secondary_should_not_run.stream_calls == 1
    assert out3 == ["CONCATENADO_PROHIBIDO"]
    assert router.get_workspace_usage("ws_stream")["failovers"] == 1

    # Caso B: Primario falla ANTES de emitir cualquier chunk (emitted == False) -> failover limpio al secundario
    pre_fail = _StubStreamAdapter("pre_fail", chunks_before_error=[], raise_error=True, error_msg="503")
    backup_ok = _StubStreamAdapter("backup_ok", chunks_before_error=["Respuesta ", "limpia"], raise_error=False)
    router_b = ModelRouter(adapters=[pre_fail, backup_ok])
    out_b = list(router_b.generate_stream(LLMRequest(prompt="Hola", workspace_id="ws_b")))
    assert out_b == ["Respuesta ", "limpia"]
    assert router_b.get_workspace_usage("ws_b")["failovers"] == 1


def test_08_docker_compose_configures_trusted_local_hosts_and_persistent_paths() -> None:
    compose_path = Path(__file__).resolve().parents[1] / "docker-compose.yml"
    text = compose_path.read_text(encoding="utf-8")
    assert "JARVIS_TRUSTED_LOCAL_LLM_HOSTS" in text
    assert "ollama" in text
    assert "JARVIS_RAG_DB_PATH" in text
    assert "JARVIS_AUTONOMY_DB_PATH" in text
    assert "JARVIS_SYNC_OUTBOX_DB_PATH" in text
