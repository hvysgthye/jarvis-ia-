"""
Fábricas (Providers) de Instanciación para el DependencyContainer.

Responsabilidades:
- Proveer fábricas desacopladas para construir MemoryEngine, AgentEngine, CoreEngine,
  GatewayEngine, ModelRouter y CognitiveEngine (ecosistema exclusivo Gemini + Ollama).
"""

import inspect
import os
from pathlib import Path
import sys
import tempfile
from typing import Any, Callable, List, Optional

from jarvis.agents import AgentEngine
from jarvis.core import CoreEngine
from jarvis.core.services import CoreServices
from jarvis.events import SystemEventBus
from jarvis.gateway import GatewayEngine
from jarvis.memory import InMemoryStorageProvider, MemoryEngine
from .configuration import SystemConfiguration


class _CognitiveAdapterLLMClient:
    """Wrapper síncrono que adapta BaseLLMAdapter / ModelRouter al contrato de LLMCapability."""

    def __init__(self, adapter):
        self._adapter = adapter

    def generate(self, prompt: str) -> str:
        from jarvis.adapters.contracts import LLMRequest
        from jarvis.agents.capabilities.llm import LLMClientException

        res = self._adapter.generate(LLMRequest(prompt=prompt))
        if not res.success:
            raise LLMClientException(res.error_message or "Fallo en proveedor LLM.")
        return res.text_output


def _build_specialized_agent(agent_cls, cognitive_engine=None, tool_registry=None, memory_engine=None):
    """Instancia un agente especializado inyectando dependencias de forma retrocompatible."""
    sig = inspect.signature(agent_cls.__init__)
    params = sig.parameters
    accepts_kwargs = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    kwargs = {}
    if accepts_kwargs or "cognitive_engine" in params:
        kwargs["cognitive_engine"] = cognitive_engine
    if accepts_kwargs or "tool_registry" in params:
        kwargs["tool_registry"] = tool_registry
    if accepts_kwargs or "memory_engine" in params:
        kwargs["memory_engine"] = memory_engine
    return agent_cls(**kwargs)


class SystemProviders:
    """Fábricas oficiales para la construcción de subsistemas."""

    @staticmethod
    def _build_single_adapter(provider_name: str, config: SystemConfiguration):
        pname = (provider_name or "mock").strip().lower()
        if pname == "gemini":
            from jarvis.adapters.gemini_adapter import GeminiAdapter
            model = config.llm_model or getattr(config, "gemini_model", "gemini-2.5-flash")
            return GeminiAdapter(api_key=os.environ.get("GEMINI_API_KEY", ""), default_model=model)
        if pname == "ollama":
            from jarvis.adapters.ollama_adapter import OllamaAdapter
            host_url = (
                os.environ.get("OLLAMA_BASE_URL")
                or os.environ.get("OLLAMA_HOST")
                or getattr(config, "ollama_host", "http://localhost:11434")
            )
            model = config.llm_model or getattr(config, "ollama_model", "qwen3.5:9b")
            return OllamaAdapter(host_url=host_url, default_model=model)
        if pname == "mock":
            if config.environment == "production" and config.infrastructure_mode == "real":
                raise ValueError(
                    "Proveedor 'mock' prohibido en ambiente 'production' con infrastructure_mode='real'."
                )
            from jarvis.adapters.mock_adapter import MockLLMAdapter
            return MockLLMAdapter()
        raise ValueError(f"Proveedor LLM no soportado: '{provider_name}'. Activos: gemini, ollama, router.")

    @staticmethod
    def provide_model_router(config: SystemConfiguration):
        """Construye un BaseLLMAdapter o ModelRouter (Gemini <-> Ollama) según la configuración."""
        from jarvis.adapters.model_router import ModelRouter

        if config.infrastructure_mode != "real":
            from jarvis.adapters.mock_adapter import MockLLMAdapter
            return MockLLMAdapter()

        if config.llm_provider in ("openai", "anthropic"):
            raise ValueError(
                f"Proveedor '{config.llm_provider}' retirado de JARVIS IA; utilice 'gemini', 'ollama' o 'router'."
            )

        if config.llm_provider == "router":
            primary_name = os.environ.get("JARVIS_PRIMARY_PROVIDER", "gemini").strip().lower()
            fallback_name = (
                config.llm_fallback_provider
                or (config.llm_fallback_providers[0] if config.llm_fallback_providers else "ollama")
            ).strip().lower()
            adapters: List = []
            if primary_name == "gemini" and os.environ.get("GEMINI_API_KEY"):
                adapters.append(SystemProviders._build_single_adapter("gemini", config))
            elif primary_name == "ollama":
                adapters.append(SystemProviders._build_single_adapter("ollama", config))

            if fallback_name and fallback_name != primary_name:
                if fallback_name == "ollama" or (fallback_name == "gemini" and os.environ.get("GEMINI_API_KEY")):
                    adapters.append(SystemProviders._build_single_adapter(fallback_name, config))
            elif primary_name != "ollama":
                adapters.append(SystemProviders._build_single_adapter("ollama", config))

            if not adapters:
                raise ValueError("ModelRouter en modo real requiere GEMINI_API_KEY o Ollama válido.")
            return ModelRouter(adapters=adapters, max_context_tokens=getattr(config, "max_context_tokens", 16000))

        primary_adapter = SystemProviders._build_single_adapter(config.llm_provider, config)
        fallbacks = [p for p in (config.llm_fallback_providers or ()) if p and p != config.llm_provider]
        if not fallbacks:
            return primary_adapter

        chain = [primary_adapter]
        for fb in fallbacks:
            chain.append(SystemProviders._build_single_adapter(fb, config))
        return ModelRouter(adapters=chain, max_context_tokens=getattr(config, "max_context_tokens", 16000))

    @staticmethod
    def _resolve_sqlite_sibling(config: SystemConfiguration, env_var: str, filename: str) -> str:
        explicit = os.environ.get(env_var, "").strip()
        if explicit:
            return explicit
        if config.infrastructure_mode == "real":
            reg_map = config.database_registry.as_dict()
            for candidate in reg_map.values():
                if os.path.basename(candidate) == filename:
                    return candidate
            if (
                config.db_path
                and config.db_path != ":memory:"
                and not str(config.db_path).startswith("file:")
                and os.path.dirname(config.db_path)
            ):
                return str(Path(config.db_path).parent / filename)
            return str(Path(config.data_dir or "data") / filename)
        # Modo mock/test: evitar escribir artefactos en ./data del repositorio
        return str(Path(tempfile.gettempdir()) / "jarvis_runtime_ephemeral" / filename)

    @staticmethod
    def provide_embedding_provider(config: SystemConfiguration):
        """
        Resuelve el proveedor de embeddings real según configuración:
        - En `JARVIS_INFRA_MODE=real` con proveedor real (`gemini`, `ollama`, `router`) o
          en `JARVIS_ENV=production`: prohíbe `DeterministicEmbeddingProvider`, seleccionando
          `GeminiEmbeddingProvider` si hay `GEMINI_API_KEY` y `OllamaEmbeddingProvider` como
          respaldo real automático cuando falte `GEMINI_API_KEY`.
        - En modo `mock` (o tests SQLite con `llm_provider="mock"` fuera de producción):
          utiliza `DeterministicEmbeddingProvider`.
        """
        from jarvis.memory.embedding import (
            DeterministicEmbeddingProvider,
            GeminiEmbeddingProvider,
            HybridSemanticEmbeddingProvider,
            OllamaEmbeddingProvider,
        )

        is_prod = (config.environment or "").strip().lower() == "production"
        llm_prov = (config.llm_provider or "mock").strip().lower()
        emb_pref = os.environ.get("JARVIS_EMBEDDING_PROVIDER", "").strip().lower()

        if config.infrastructure_mode != "real":
            return DeterministicEmbeddingProvider()

        if emb_pref in ("deterministic", "mock"):
            if is_prod or llm_prov != "mock":
                raise ValueError(
                    "DeterministicEmbeddingProvider prohibido en JARVIS_INFRA_MODE=real; "
                    "configure 'gemini' o 'ollama'."
                )
            return DeterministicEmbeddingProvider()

        if llm_prov == "mock" and not is_prod and not emb_pref:
            return DeterministicEmbeddingProvider()

        host_url = (
            os.environ.get("OLLAMA_BASE_URL")
            or os.environ.get("OLLAMA_HOST")
            or os.environ.get("JARVIS_OLLAMA_HOST")
            or getattr(config, "ollama_host", "http://127.0.0.1:11434")
        )
        ollama_embedder = OllamaEmbeddingProvider(host_url=host_url)
        gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()

        if emb_pref == "ollama":
            return ollama_embedder
        if emb_pref == "gemini" and gemini_key:
            return GeminiEmbeddingProvider(api_key=gemini_key)

        gemini_embedder = GeminiEmbeddingProvider(api_key=gemini_key) if gemini_key else None
        return HybridSemanticEmbeddingProvider(
            gemini_provider=gemini_embedder,
            ollama_provider=ollama_embedder,
        )

    @staticmethod
    def provide_memory_engine(config: SystemConfiguration, event_bus: Optional[SystemEventBus] = None) -> MemoryEngine:
        if config.infrastructure_mode == "real":
            from jarvis.memory.persistent_vector_provider import PersistentVectorProvider

            embedder = SystemProviders.provide_embedding_provider(config)
            provider = PersistentVectorProvider(db_path=config.vector_db_path, embedding_provider=embedder)
        else:
            provider = InMemoryStorageProvider()
        return MemoryEngine(provider=provider, event_bus=event_bus)

    @staticmethod
    def provide_local_tool_sandbox(config: SystemConfiguration):
        from jarvis.agents.tool_sandbox import LocalToolSandbox

        return LocalToolSandbox()

    @staticmethod
    def provide_cockpit_service():
        from jarvis.gateway.cockpit_service import CockpitTelemetryService

        return CockpitTelemetryService()

    @staticmethod
    def provide_rag_store(
        config: SystemConfiguration,
        secret_vault: Optional[Any] = None,
    ):
        from jarvis.rag import LocalRAGStore

        rag_db = SystemProviders._resolve_sqlite_sibling(config, "JARVIS_RAG_DB_PATH", "rag_local.db")
        embedder = SystemProviders.provide_embedding_provider(config)
        model_id = str(getattr(embedder, "model", None) or type(embedder).__name__)
        return LocalRAGStore(
            rag_db,
            embedding_provider=embedder,
            embedding_model_id=model_id,
            secret_vault=secret_vault,
        )

    @staticmethod
    def provide_intelligence_gateway(
        config: SystemConfiguration,
        rag_store: Optional[Any] = None,
    ):
        from jarvis.adapters.gemini_adapter import GeminiAdapter, GeminiOpenAICompatibleBridge
        from jarvis.adapters.local_runtime import (
            LocalModelRuntimeProvider,
            LocalRoutingProfile,
            LocalRuntimeBackend,
        )
        from jarvis.adapters.openai_compatible import (
            OpenAICompatibleAdapter,
            OpenAICompatibleConfig,
            is_trusted_local_base_url,
        )
        from jarvis.gateway.intelligence_gateway import IntelligenceGateway

        offline_raw = os.environ.get("JARVIS_OFFLINE_MODE", "false").strip().lower()
        offline_mode = offline_raw in ("true", "1", "yes", "on")

        local_url = (
            os.environ.get("OLLAMA_BASE_URL")
            or os.environ.get("OLLAMA_HOST")
            or os.environ.get("JARVIS_OLLAMA_HOST")
            or getattr(config, "ollama_host", "http://127.0.0.1:11434")
            or "http://127.0.0.1:11434"
        ).strip()
        local_model = (
            os.environ.get("JARVIS_OLLAMA_MODEL")
            or os.environ.get("OLLAMA_MODEL")
            or getattr(config, "ollama_model", "qwen3.5:9b")
            or "qwen3.5:9b"
        ).strip()

        trusted_local = is_trusted_local_base_url(local_url)
        local_adapter = (
            OpenAICompatibleAdapter(
                OpenAICompatibleConfig(
                    base_url=local_url,
                    model=local_model,
                    offline_mode=offline_mode,
                )
            )
            if trusted_local
            else None
        )
        local_runtime_provider = None
        if trusted_local:
            fast_model = (os.environ.get("JARVIS_LOCAL_FAST_MODEL") or local_model).strip() or local_model
            delib_model = (os.environ.get("JARVIS_LOCAL_DELIBERATIVE_MODEL") or local_model).strip() or local_model
            local_runtime_provider = LocalModelRuntimeProvider(
                backend=LocalRuntimeBackend.OLLAMA,
                base_url=local_url,
                profile=LocalRoutingProfile(
                    fast_model=fast_model,
                    deliberative_model=delib_model,
                ),
            )

        remote_adapter = None
        gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
        if gemini_key and not offline_mode:
            gem_model = (
                os.environ.get("JARVIS_GEMINI_MODEL")
                or getattr(config, "gemini_model", "gemini-2.5-flash")
                or "gemini-2.5-flash"
            ).strip()
            remote_adapter = GeminiOpenAICompatibleBridge(
                GeminiAdapter(api_key=gemini_key, default_model=gem_model),
                offline_mode=offline_mode,
            )

        return IntelligenceGateway(
            local_adapter=local_adapter,
            remote_adapter=remote_adapter,
            local_runtime_provider=local_runtime_provider,
            rag_store=rag_store,
            offline_mode=offline_mode,
        )

    @staticmethod
    def provide_sync_outbox(config: SystemConfiguration):
        from jarvis.memory.sync_network import SQLiteSyncOutbox

        outbox_db = SystemProviders._resolve_sqlite_sibling(
            config,
            "JARVIS_SYNC_OUTBOX_DB_PATH",
            "sync_outbox.db",
        )
        return SQLiteSyncOutbox(db_path=outbox_db)

    @staticmethod
    def provide_sync_endpoint(config: SystemConfiguration, outbox: Optional[Any] = None):
        from jarvis.memory.device_keys import DeviceIdentity, DeviceKeyManager
        from jarvis.memory.sync_network import SyncNodeEndpoint

        ws_id = (getattr(config, "default_workspace_id", "default_workspace") or "default_workspace").strip()
        user_id = os.environ.get("JARVIS_SYNC_USER_ID", "system").strip() or "system"
        device_id = os.environ.get("JARVIS_DEVICE_ID", "").strip() or f"jarvis_node_{ws_id}"
        km = DeviceKeyManager(
            workspace_id=ws_id,
            user_id=user_id,
            identity=DeviceIdentity(device_id=device_id),
        )
        resolved_outbox = outbox if outbox is not None else SystemProviders.provide_sync_outbox(config)
        return SyncNodeEndpoint(key_manager=km, outbox=resolved_outbox)

    @staticmethod
    def provide_voice_pipeline(config: SystemConfiguration):
        from jarvis.voice import (
            FasterWhisperSTTProvider,
            LocalVoicePipeline,
            PiperTTSProvider,
            WhisperCppSTTProvider,
        )

        stt_backend = os.environ.get("JARVIS_STT_BACKEND", "auto").strip().lower()
        if stt_backend == "whisper_cpp":
            stt_provider = WhisperCppSTTProvider()
        elif stt_backend == "faster_whisper":
            stt_provider = FasterWhisperSTTProvider()
        else:
            fw = FasterWhisperSTTProvider()
            wc = WhisperCppSTTProvider()
            if getattr(fw.check_availability().status, "value", "") == "ready":
                stt_provider = fw
            elif getattr(wc.check_availability().status, "value", "") == "ready":
                stt_provider = wc
            else:
                stt_provider = fw
        return LocalVoicePipeline(
            stt_provider=stt_provider,
            tts_provider=PiperTTSProvider(),
        )

    @staticmethod
    def provide_swarm_director_factory(
        cockpit_service: Optional[Any] = None,
        tool_sandbox: Optional[Any] = None,
        rag_store: Optional[Any] = None,
    ) -> Callable[..., Any]:
        from jarvis.agents.director import SwarmDirector
        from jarvis.agents.governed_tools import create_default_governed_registry

        trace_sink = cockpit_service.record_tool_trace if cockpit_service is not None else None

        def _create_director(
            mission_id: str,
            budget: Any,
            *,
            permitted_tools=None,
            max_consecutive_failures: int = 2,
            tool_registry=None,
            approval_store=None,
        ) -> SwarmDirector:
            reg = tool_registry
            if reg is None and tool_sandbox is not None:
                reg = create_default_governed_registry(tool_sandbox, rag_store=rag_store)
            return SwarmDirector(
                mission_id=mission_id,
                budget=budget,
                permitted_tools=permitted_tools,
                max_consecutive_failures=max_consecutive_failures,
                tool_registry=reg,
                approval_store=approval_store,
                trace_sink=trace_sink,
            )

        return _create_director

    @staticmethod
    def provide_desktop_tool_registry(config: SystemConfiguration):
        if getattr(config, "infrastructure_mode", "mock") != "real":
            return None
        from jarvis.agents.desktop_tools import AllowedRootsPolicy, DesktopToolRegistry

        policy = AllowedRootsPolicy.default_windows_policy(
            extra_roots=getattr(config, "allowed_folders", ()) or (),
        )
        return DesktopToolRegistry(
            policy=policy,
            chrome_cdp_url=getattr(config, "chrome_cdp_url", "") or None,
        )

    @staticmethod
    def provide_agent_engine(
        config: SystemConfiguration,
        event_bus: Optional[SystemEventBus] = None,
        cognitive_engine=None,
        memory_engine=None,
        tool_cache=None,
        secret_vault=None,
        tool_sandbox=None,
        trace_sink=None,
        desktop_registry=None,
    ) -> AgentEngine:
        engine = AgentEngine(event_bus=event_bus, tool_cache=tool_cache, trace_sink=trace_sink)

        from jarvis.agents.capabilities.health_check import MissionHealthCheckCapability
        from jarvis.agents.capabilities.llm import LLMCapability
        from jarvis.agents.capabilities.obsidian import ObsidianCapability
        from jarvis.agents.capabilities.ostool import OSToolCapability
        from jarvis.agents.capabilities.file_read import WorkspaceScopedFileReadCapability
        from jarvis.agents.capabilities.gmail_capability import GmailCapability
        from jarvis.agents.capabilities.gdrive_capability import GoogleDriveCapability
        from jarvis.agents.capabilities.whatsapp_capability import WhatsAppSendCapability

        is_real_llm = bool(
            config is not None
            and config.infrastructure_mode == "real"
            and config.llm_provider != "mock"
        )
        adapter = getattr(getattr(cognitive_engine, "reasoning", None), "_adapter", None)
        if is_real_llm:
            if adapter is None:
                adapter = SystemProviders.provide_model_router(config)
            llm_capability = LLMCapability(adapter=adapter, allow_dummy=False)
        else:
            llm_capability = LLMCapability()

        obsidian_root = getattr(config, "obsidian_vault_path", "") or None if config is not None else None
        engine.register_capability(MissionHealthCheckCapability())
        engine.register_capability(llm_capability)
        engine.register_capability(ObsidianCapability(storage_root=obsidian_root))
        engine.register_capability(
            OSToolCapability(
                desktop_registry=desktop_registry,
                infra_mode=getattr(config, "infrastructure_mode", "mock"),
            )
        )
        engine.register_capability(WorkspaceScopedFileReadCapability())
        engine.register_capability(
            GmailCapability(secret_vault=secret_vault, llm_adapter=adapter if is_real_llm else None)
        )
        engine.register_capability(
            GoogleDriveCapability(secret_vault=secret_vault, memory_engine=memory_engine)
        )
        engine.register_capability(WhatsAppSendCapability())

        from jarvis.agents.tools import (
            ExecutePythonTool,
            JsonTool,
            MarkdownTool,
            ReadFileTool,
            SearchFilesTool,
            ShellCommandTool,
            WriteFileTool,
        )
        shared_sandbox = tool_sandbox or SystemProviders.provide_local_tool_sandbox(config)
        for tool in (
            JsonTool(),
            MarkdownTool(),
            ReadFileTool(),
            WriteFileTool(),
            SearchFilesTool(),
            ExecutePythonTool(sandbox=shared_sandbox),
            ShellCommandTool(sandbox=shared_sandbox),
        ):
            engine.register_tool(tool)

        from jarvis.agents.specialized.specialized_agents import (
            AnalysisAgent,
            CodingAgent,
            MemoryAgent,
            PlanningAgent,
            ResearchAgent,
            ValidationAgent,
        )
        for agent_cls in (
            ResearchAgent,
            CodingAgent,
            PlanningAgent,
            AnalysisAgent,
            MemoryAgent,
            ValidationAgent,
        ):
            engine.register_agent(
                _build_specialized_agent(
                    agent_cls,
                    cognitive_engine=cognitive_engine,
                    tool_registry=engine.tool_registry,
                    memory_engine=memory_engine,
                )
            )

        return engine

    @staticmethod
    def provide_identity_context_store(config: SystemConfiguration):
        from jarvis.workspaces import IdentityContextStore

        return IdentityContextStore()

    @staticmethod
    def provide_unified_approval_service(config: SystemConfiguration):
        from jarvis.core.unified_approvals import UnifiedApprovalService

        if config.infrastructure_mode == "real":
            approvals_db = SystemProviders._resolve_sqlite_sibling(
                config,
                "JARVIS_APPROVALS_DB_PATH",
                "jarvis_approvals.db",
            )
            return UnifiedApprovalService(db_path=approvals_db)
        return UnifiedApprovalService(db_path=None)

    @staticmethod
    def provide_notification_store(config: SystemConfiguration):
        from jarvis.gateway.proactive_monitor import NotificationStore

        if config.infrastructure_mode == "real":
            notify_db = SystemProviders._resolve_sqlite_sibling(
                config,
                "JARVIS_NOTIFICATIONS_DB_PATH",
                "jarvis_notifications.db",
            )
            return NotificationStore(db_path=notify_db)
        return NotificationStore(db_path=None)

    @staticmethod
    def provide_integration_tool_registry(
        config: SystemConfiguration,
        *,
        agent_engine: Optional[AgentEngine] = None,
        whatsapp_adapter: Optional[Any] = None,
        notification_store: Optional[Any] = None,
    ):
        from jarvis.agents.integration_tools import IntegrationToolRegistry

        def _cap(cap_id: str) -> Optional[Any]:
            reg = getattr(agent_engine, "capability_registry", None)
            if reg is None:
                return None
            try:
                return reg.resolve(cap_id)
            except Exception:
                return None

        return IntegrationToolRegistry(
            whatsapp_capability=_cap("WHATSAPP_CAPABILITY"),
            whatsapp_adapter=whatsapp_adapter,
            gmail_capability=_cap("GMAIL_CAPABILITY"),
            gdrive_capability=_cap("GDRIVE_CAPABILITY"),
            obsidian_capability=_cap("OBSIDIAN_CAPABILITY"),
            notification_store=notification_store,
            owner_phone=os.environ.get("JARVIS_WA_OWNER_PHONE", ""),
            bridge_url=os.environ.get("JARVIS_WA_BRIDGE_URL", "http://127.0.0.1:8095"),
        )

    @staticmethod
    def provide_hub_agent_service(
        config: SystemConfiguration,
        *,
        llm_adapter: Any,
        conversation_store: Any,
        approval_service: Any,
        memory_engine: Optional[Any] = None,
        rag_store: Optional[Any] = None,
        agent_engine: Optional[AgentEngine] = None,
        desktop_registry: Optional[Any] = None,
        integration_registry: Optional[Any] = None,
    ):
        from jarvis.core.hub_agent import (
            HubAgentService,
            HubToolExecutionResult,
            HubToolSpec,
        )
        from jarvis.memory.contracts import MemoryItem, MemoryQuery, MemoryType
        from types import MappingProxyType
        import time
        import uuid

        class _MemoryBridge:
            def __init__(self, eng: Any) -> None:
                self._eng = eng

            def query_memories(self, workspace_id: str, query_text: str, limit: int = 5) -> List[str]:
                res = self._eng.query_context(MemoryQuery(workspace_id=workspace_id, query_text=query_text, limit=limit))
                return [str(it.content) for it in (getattr(res, "items", ()) or ()) if getattr(it, "content", None)]

            def remember_fact(
                self,
                workspace_id: str,
                content: str,
                tags: tuple = ("hub", "fact"),
            ) -> None:
                item = MemoryItem(
                    memory_id=f"mem_hub_{uuid.uuid4().hex[:12]}",
                    workspace_id=workspace_id,
                    memory_type=MemoryType.SEMANTIC,
                    content=content,
                    tags=tuple(tags),
                    metadata=MappingProxyType({"source": "hub_agent"}),
                    timestamp=time.time(),
                )
                self._eng.save_confirmed_item(item)

        class _RAGBridge:
            def __init__(self, store: Any) -> None:
                self._store = store

            def query_documents(
                self,
                workspace_id: str,
                user_id: str,
                query_text: str,
                top_k: int = 4,
            ) -> List[dict]:
                hits = self._store.query_hybrid(
                    workspace_id=workspace_id,
                    user_id=user_id,
                    query_text=query_text,
                    limit=top_k,
                )
                return [
                    {
                        "source_id": getattr(h, "source_id", ""),
                        "relative_path": getattr(h, "relative_path", ""),
                        "content": getattr(h, "content", getattr(h, "text", "")),
                    }
                    for h in (hits or ())
                ]

        class _ToolCatalogBridge:
            def __init__(
                self,
                eng: Optional[AgentEngine],
                desk: Optional[Any],
                integ: Optional[Any],
                default_ws: str,
            ) -> None:
                self._eng = eng
                self._desk = desk
                self._integ = integ
                self._default_ws = default_ws

            def _get_tools_map(self) -> dict:
                reg = getattr(self._eng, "tool_registry", None)
                raw = getattr(reg, "_tools", None)
                return dict(raw) if isinstance(raw, dict) else {}

            def _append_registry_specs(self, registry: Any, specs: List[HubToolSpec], seen: set[str]) -> None:
                if registry is None:
                    return
                for r_spec in registry.list_specs():
                    if r_spec.name in seen:
                        continue
                    risk_str = str(getattr(r_spec.risk_level, "value", r_spec.risk_level)).upper()
                    specs.append(
                        HubToolSpec(
                            name=r_spec.name,
                            description=r_spec.description,
                            parameters_schema=dict(r_spec.parameters_schema),
                            risk_level=risk_str,
                            summary_template=r_spec.summary_template,
                        )
                    )
                    seen.add(r_spec.name)

            def list_tool_specs(self) -> List[HubToolSpec]:
                specs: List[HubToolSpec] = []
                seen_names: set[str] = set()
                self._append_registry_specs(self._desk, specs, seen_names)
                self._append_registry_specs(self._integ, specs, seen_names)
                for tid, tool in self._get_tools_map().items():
                    if tid in seen_names:
                        continue
                    risk = "CONFIRM" if getattr(tool, "requires_confirmation", False) else "SAFE"
                    specs.append(
                        HubToolSpec(
                            name=str(tid),
                            description=str(getattr(tool, "description", tid)),
                            parameters_schema={"type": "object", "properties": {}, "additionalProperties": True},
                            risk_level=risk,
                        )
                    )
                return specs

            def get_tool_spec(self, name: str) -> Optional[HubToolSpec]:
                for registry in (self._desk, self._integ):
                    if registry is not None:
                        r_spec = registry.get_spec(name)
                        if r_spec is not None:
                            risk_str = str(getattr(r_spec.risk_level, "value", r_spec.risk_level)).upper()
                            return HubToolSpec(
                                name=r_spec.name,
                                description=r_spec.description,
                                parameters_schema=dict(r_spec.parameters_schema),
                                risk_level=risk_str,
                                summary_template=r_spec.summary_template,
                            )
                tool = self._get_tools_map().get(name)
                if tool is None:
                    return None
                risk = "CONFIRM" if getattr(tool, "requires_confirmation", False) else "SAFE"
                return HubToolSpec(
                    name=str(name),
                    description=str(getattr(tool, "description", name)),
                    parameters_schema={"type": "object", "properties": {}, "additionalProperties": True},
                    risk_level=risk,
                )

            def evaluate_risk(
                self,
                name: str,
                arguments: dict,
                workspace_id: Optional[str] = None,
            ) -> Optional[str]:
                ws = (workspace_id or "").strip() or self._default_ws
                if self._desk is not None and self._desk.get_spec(name) is not None:
                    r = self._desk.evaluate_risk(name, arguments or {})
                    return str(getattr(r, "value", r)).upper()
                if self._integ is not None and self._integ.get_spec(name) is not None:
                    r = self._integ.evaluate_risk(name, arguments or {}, workspace_id=ws)
                    return str(getattr(r, "value", r)).upper()
                spec = self.get_tool_spec(name)
                return spec.risk_level if spec is not None else None

            def execute_tool(
                self,
                name: str,
                arguments: dict,
                workspace_id: str,
                user_id: str,
                session_id: str,
                *,
                confirmed: bool = False,
            ) -> HubToolExecutionResult:
                if self._desk is not None and self._desk.get_spec(name) is not None:
                    d_res = self._desk.execute(name, dict(arguments or {}), confirmed=bool(confirmed))
                    return HubToolExecutionResult(
                        success=bool(d_res.ok),
                        output=str(d_res.output_text or ""),
                        data=dict(d_res.data or {}),
                        error=d_res.error,
                        image_base64=d_res.image_base64,
                        image_mime_type=d_res.image_mime_type,
                    )
                if self._integ is not None and self._integ.get_spec(name) is not None:
                    i_res = self._integ.execute(
                        name,
                        dict(arguments or {}),
                        workspace_id=workspace_id,
                        user_id=user_id,
                        confirmed=True,
                    )
                    return HubToolExecutionResult(
                        success=bool(i_res.ok),
                        output=str(i_res.output_text or ""),
                        data=dict(i_res.data or {}),
                        error=i_res.error,
                        image_base64=i_res.image_base64,
                        image_mime_type=i_res.image_mime_type,
                    )
                reg = getattr(self._eng, "tool_registry", None)
                tool = reg.get_tool(name) if reg is not None else None
                if tool is None:
                    return HubToolExecutionResult(success=False, output="", error=f"Herramienta '{name}' no encontrada.")
                res = tool.execute(workspace_id=workspace_id, parameters=dict(arguments or {}))
                return HubToolExecutionResult(
                    success=bool(getattr(res, "success", False)),
                    output=str(getattr(res, "output", "") or ""),
                    data=dict(getattr(res, "data", {}) or {}),
                    error=getattr(res, "error", None),
                )

        titles_db = config.db_path if (config.infrastructure_mode == "real" and config.db_path) else None
        default_ws = getattr(config, "default_workspace_id", "default_workspace") or "default_workspace"
        has_any_tools = agent_engine is not None or desktop_registry is not None or integration_registry is not None
        return HubAgentService(
            llm_adapter=llm_adapter,
            history_store=conversation_store,
            approval_service=approval_service,
            memory_bridge=_MemoryBridge(memory_engine) if memory_engine is not None else None,
            rag_bridge=_RAGBridge(rag_store) if rag_store is not None else None,
            tool_catalog=_ToolCatalogBridge(agent_engine, desktop_registry, integration_registry, default_ws)
            if has_any_tools
            else None,
            titles_db_path=titles_db,
        )

    @staticmethod
    def provide_core_engine(
        config: SystemConfiguration,
        agent_engine: AgentEngine,
        event_bus: Optional[SystemEventBus] = None,
        memory_engine=None,
        cognitive_engine=None,
        logger=None,
        metrics_engine=None,
        snapshot_engine=None,
        conversation_store=None,
        confirmation_store=None,
        trace_sink=None,
        identity_store=None,
    ) -> CoreEngine:
        from jarvis.core.context_manager import ContextManager

        ctx_manager = ContextManager(identity_store=identity_store, memory_engine=memory_engine)
        services = CoreServices.create_default(
            event_bus=event_bus,
            snapshot_engine=snapshot_engine,
            conversation_store=conversation_store,
            confirmation_store=confirmation_store,
            agent_engine=agent_engine,
            context_manager=ctx_manager,
        )
        engine = CoreEngine(services=services)
        engine._logger_ext = logger
        engine._metrics_ext = metrics_engine
        if trace_sink is not None:
            engine.set_trace_sink(trace_sink)
        engine._orchestrator.configure_dependencies(
            agent_engine,
            memory_engine,
            logger=logger,
            metrics_engine=metrics_engine,
            cognitive_engine=cognitive_engine,
        )
        return engine

    @staticmethod
    def provide_skill_loader(
        config: SystemConfiguration,
        agent_engine: AgentEngine,
        cognitive_engine=None,
    ):
        from jarvis.skills import SkillExecutionCapability, SkillLoader

        loader = SkillLoader()
        skills_dir = os.environ.get("JARVIS_SKILLS_DIR", "").strip()
        if not skills_dir:
            default_skills = Path(__file__).resolve().parents[3] / "skills"
            if default_skills.is_dir():
                skills_dir = str(default_skills)
        if skills_dir and os.path.isdir(skills_dir):
            for spec in loader.load_directory(skills_dir):
                cap = SkillExecutionCapability(
                    spec=spec,
                    cognitive_engine=cognitive_engine,
                    tool_registry=agent_engine.tool_registry,
                )
                if not agent_engine.capability_registry.has_capability(cap.capability_name):
                    agent_engine.register_capability(cap)
        return loader

    @staticmethod
    def provide_mcp_registry(
        config: Optional[SystemConfiguration] = None,
        agent_engine: Optional[AgentEngine] = None,
    ):
        from jarvis.mcp import MCPRegistry

        registry = MCPRegistry()
        mcp_enabled = os.environ.get("JARVIS_MCP_ENABLED", "true").strip().lower() not in ("0", "false", "no")
        explicit_cfg = os.environ.get("JARVIS_MCP_CONFIG", "").strip()
        in_pytest = ("PYTEST_CURRENT_TEST" in os.environ) or ("pytest" in sys.modules)

        cfg_path = ""
        if mcp_enabled and explicit_cfg:
            cfg_path = explicit_cfg
        elif mcp_enabled and not in_pytest and config is not None and config.infrastructure_mode == "real":
            default_cfg = Path(__file__).resolve().parents[3] / "config" / "mcp_servers.json"
            if default_cfg.is_file():
                cfg_path = str(default_cfg)

        if cfg_path and os.path.isfile(cfg_path):
            repo_root = Path(__file__).resolve().parents[3]
            extra_env = {
                "PYTHONPATH": os.environ.get("PYTHONPATH", "").strip() or str(repo_root / "codigo"),
                "JARVIS_WORKSPACE_ID": os.environ.get(
                    "JARVIS_WORKSPACE_ID",
                    getattr(config, "default_workspace_id", "default_workspace"),
                ),
                "JARVIS_WORKSPACE_ROOT": str(repo_root),
                "JARVIS_SKILLS_DIR": os.environ.get("JARVIS_SKILLS_DIR", "").strip() or str(repo_root / "skills"),
            }
            if config is not None and getattr(config, "vector_db_path", None):
                extra_env["JARVIS_VECTOR_DB_PATH"] = str(config.vector_db_path)

            def _reg_cap(cap):
                if agent_engine is not None and not agent_engine.capability_registry.has_capability(cap.capability_name):
                    agent_engine.register_capability(cap)

            registry.load_from_config_file(
                cfg_path,
                register_capability=_reg_cap if agent_engine is not None else None,
                extra_env=extra_env,
            )
        return registry

    @staticmethod
    def provide_gateway_engine(config: SystemConfiguration, core_engine: CoreEngine) -> GatewayEngine:
        return GatewayEngine(core_engine=core_engine)

    @staticmethod
    def provide_cognitive_engine(config: SystemConfiguration, adapter=None):
        from jarvis.cognition.engine import CognitiveEngine
        from jarvis.cognition.reasoning import ReasoningEngine
        from jarvis.cognition.reflection import InternalCritic, ReflectionEngine

        resolved_adapter = adapter if adapter is not None else SystemProviders.provide_model_router(config)
        reasoning = ReasoningEngine(adapter=resolved_adapter)
        reflection = ReflectionEngine(adapter=resolved_adapter)
        critic = InternalCritic(adapter=resolved_adapter)
        return CognitiveEngine(
            reasoning_engine=reasoning,
            reflection_engine=reflection,
            internal_critic=critic,
        )
