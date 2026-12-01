"""
Fábricas (Providers) de Instanciación para el DependencyContainer.

Responsabilidades:
- Proveer fábricas desacopladas para construir MemoryEngine, AgentEngine, CoreEngine, GatewayEngine.

Dependencias Permitidas:
- typing.
- memory, agents, core, gateway.
"""

import inspect
import os
from typing import Optional

from jarvis.memory import MemoryEngine, InMemoryStorageProvider
from jarvis.agents import AgentEngine
from jarvis.core import CoreEngine
from jarvis.gateway import GatewayEngine
from jarvis.events import SystemEventBus
from .configuration import SystemConfiguration
from jarvis.core.services import CoreServices


class _CognitiveAdapterLLMClient:
    """Wrapper síncrono que adapta BaseLLMAdapter al contrato de LLMCapability."""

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
    def provide_memory_engine(config: SystemConfiguration, event_bus: Optional[SystemEventBus] = None) -> MemoryEngine:
        if config.infrastructure_mode == 'real':
            from jarvis.memory.persistent_vector_provider import PersistentVectorProvider
            from jarvis.memory.embedding import RealEmbeddingProvider, DeterministicEmbeddingProvider
            if config.llm_provider == 'openai':
                embedder = RealEmbeddingProvider(api_key=os.environ.get('OPENAI_API_KEY'))
            elif config.llm_provider == 'anthropic':
                # Anthropic no tiene SDK de embeddings incluido; usar determinista como fallback seguro
                embedder = DeterministicEmbeddingProvider()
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
    ) -> AgentEngine:
        engine = AgentEngine(event_bus=event_bus)

        # Registrar capacidades autorizadas en Producción
        from jarvis.agents.capabilities.health_check import MissionHealthCheckCapability
        from jarvis.agents.capabilities.llm import LLMCapability
        from jarvis.agents.capabilities.obsidian import ObsidianCapability
        from jarvis.agents.capabilities.ostool import OSToolCapability
        from jarvis.agents.capabilities.file_read import WorkspaceScopedFileReadCapability

        is_real_llm = bool(
            config is not None
            and config.infrastructure_mode == "real"
            and config.llm_provider != "mock"
        )
        adapter = getattr(getattr(cognitive_engine, "reasoning", None), "_adapter", None)
        if is_real_llm and adapter is not None:
            llm_capability = LLMCapability(client=_CognitiveAdapterLLMClient(adapter))
        else:
            llm_capability = LLMCapability()

        engine.register_capability(MissionHealthCheckCapability())
        engine.register_capability(llm_capability)
        engine.register_capability(ObsidianCapability())
        engine.register_capability(OSToolCapability())
        engine.register_capability(WorkspaceScopedFileReadCapability())

        # Registrar herramientas oficiales expuestas también como ToolCapabilityAdapter (TASK-C3)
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

        # Registrar los 6 agentes especializados con dependencias inyectadas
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
    ) -> CoreEngine:
        services = CoreServices.create_default(event_bus=event_bus)
        engine = CoreEngine(services=services)
        engine._logger_ext = logger
        engine._metrics_ext = metrics_engine
        # Conectar AgentEngine, MemoryEngine y CognitiveEngine al Orchestrator del CoreEngine
        engine._orchestrator.configure_dependencies(
            agent_engine,
            memory_engine,
            logger=logger,
            metrics_engine=metrics_engine,
            cognitive_engine=cognitive_engine,
        )
        return engine

    @staticmethod
    def provide_gateway_engine(config: SystemConfiguration, core_engine: CoreEngine) -> GatewayEngine:
        return GatewayEngine(core_engine=core_engine)

    @staticmethod
    def provide_cognitive_engine(config: SystemConfiguration):
        from jarvis.cognition.engine import CognitiveEngine
        from jarvis.cognition.reasoning import ReasoningEngine
        from jarvis.cognition.reflection import InternalCritic, ReflectionEngine
        if config.infrastructure_mode == 'real':
            if config.llm_provider == 'openai':
                from jarvis.adapters.openai_adapter import OpenAIAdapter
                adapter = OpenAIAdapter(api_key=os.environ.get('OPENAI_API_KEY'))
            elif config.llm_provider == 'anthropic':
                from jarvis.adapters.anthropic_adapter import AnthropicAdapter
                adapter = AnthropicAdapter(api_key=os.environ.get('ANTHROPIC_API_KEY'))
            elif config.llm_provider == 'ollama':
                from jarvis.adapters.ollama_adapter import OllamaAdapter
                host_url = os.environ.get('OLLAMA_BASE_URL') or getattr(config, 'ollama_host', 'http://localhost:11434')
                adapter = OllamaAdapter(host_url=host_url)
            elif config.llm_provider == 'mock':
                if config.environment == 'production':
                    raise ValueError(
                        "Proveedor 'mock' prohibido en ambiente 'production' con infrastructure_mode='real'."
                    )
                from jarvis.adapters.mock_adapter import MockLLMAdapter
                adapter = MockLLMAdapter()
            else:
                raise ValueError(f"Proveedor LLM no soportado en modo real: {config.llm_provider}")
        else:
            from jarvis.adapters.mock_adapter import MockLLMAdapter
            adapter = MockLLMAdapter()
        reasoning = ReasoningEngine(adapter=adapter)
        reflection = ReflectionEngine(adapter=adapter)
        critic = InternalCritic(adapter=adapter)
        return CognitiveEngine(
            reasoning_engine=reasoning,
            reflection_engine=reflection,
            internal_critic=critic,
        )
