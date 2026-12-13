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
from typing import List, Optional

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
            model = config.llm_model or getattr(config, "gemini_model", "gemini-3.5-flash-lite")
            return GeminiAdapter(api_key=os.environ.get("GEMINI_API_KEY", ""), default_model=model)
        if pname == "ollama":
            from jarvis.adapters.ollama_adapter import OllamaAdapter
            host_url = (
                os.environ.get("OLLAMA_BASE_URL")
                or os.environ.get("OLLAMA_HOST")
                or getattr(config, "ollama_host", "http://localhost:11434")
            )
            model = config.llm_model or getattr(config, "ollama_model", "llama3")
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
    def provide_memory_engine(config: SystemConfiguration, event_bus: Optional[SystemEventBus] = None) -> MemoryEngine:
        if config.infrastructure_mode == "real":
            from jarvis.memory.persistent_vector_provider import PersistentVectorProvider
            from jarvis.memory.embedding import (
                DeterministicEmbeddingProvider,
                GeminiEmbeddingProvider,
                OllamaEmbeddingProvider,
            )

            emb_pref = os.environ.get("JARVIS_EMBEDDING_PROVIDER", "").strip().lower()
            prov_name = emb_pref or (config.llm_provider or "mock").strip().lower()
            if prov_name == "router":
                prov_name = os.environ.get("JARVIS_PRIMARY_PROVIDER", "gemini").strip().lower()

            if prov_name == "gemini" and os.environ.get("GEMINI_API_KEY"):
                embedder = GeminiEmbeddingProvider(api_key=os.environ.get("GEMINI_API_KEY", ""))
            elif prov_name == "ollama":
                host_url = (
                    os.environ.get("OLLAMA_BASE_URL")
                    or os.environ.get("OLLAMA_HOST")
                    or getattr(config, "ollama_host", "http://localhost:11434")
                )
                embedder = OllamaEmbeddingProvider(host_url=host_url)
            else:
                embedder = DeterministicEmbeddingProvider()
            provider = PersistentVectorProvider(db_path=config.vector_db_path, embedding_provider=embedder)
        else:
            provider = InMemoryStorageProvider()
        return MemoryEngine(provider=provider, event_bus=event_bus)

    @staticmethod
    def provide_agent_engine(
        config: SystemConfiguration,
        event_bus: Optional[SystemEventBus] = None,
        cognitive_engine=None,
        memory_engine=None,
        tool_cache=None,
        secret_vault=None,
    ) -> AgentEngine:
        engine = AgentEngine(event_bus=event_bus, tool_cache=tool_cache)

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
        if is_real_llm and adapter is not None:
            llm_capability = LLMCapability(adapter=adapter)
        else:
            llm_capability = LLMCapability()

        engine.register_capability(MissionHealthCheckCapability())
        engine.register_capability(llm_capability)
        engine.register_capability(ObsidianCapability())
        engine.register_capability(OSToolCapability())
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
        for tool in (
            JsonTool(),
            MarkdownTool(),
            ReadFileTool(),
            WriteFileTool(),
            SearchFilesTool(),
            ExecutePythonTool(),
            ShellCommandTool(),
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
    ) -> CoreEngine:
        services = CoreServices.create_default(
            event_bus=event_bus,
            snapshot_engine=snapshot_engine,
            conversation_store=conversation_store,
            confirmation_store=confirmation_store,
        )
        engine = CoreEngine(services=services)
        engine._logger_ext = logger
        engine._metrics_ext = metrics_engine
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
