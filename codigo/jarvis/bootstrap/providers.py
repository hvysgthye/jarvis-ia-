"""
Fábricas (Providers) de Instanciación para el DependencyContainer.

Responsabilidades:
- Proveer fábricas desacopladas para construir MemoryEngine, AgentEngine, CoreEngine, GatewayEngine.

Dependencias Permitidas:
- typing.
- memory, agents, core, gateway.
"""

from jarvis.memory import MemoryEngine, InMemoryStorageProvider
from jarvis.agents import AgentEngine
from jarvis.core import CoreEngine
from jarvis.gateway import GatewayEngine
from jarvis.events import SystemEventBus
from .configuration import SystemConfiguration
from typing import Optional
from jarvis.core.services import CoreServices


class SystemProviders:
    """Fábricas oficiales para la construcción de subsistemas."""

    @staticmethod
    def provide_memory_engine(config: SystemConfiguration, event_bus: Optional[SystemEventBus] = None) -> MemoryEngine:
        if config.infrastructure_mode == 'real':
            from jarvis.memory.persistent_vector_provider import PersistentVectorProvider
            from jarvis.memory.embedding import RealEmbeddingProvider, DeterministicEmbeddingProvider
            if config.llm_provider == 'openai':
                import os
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
    def provide_agent_engine(config: SystemConfiguration, event_bus: Optional[SystemEventBus] = None) -> AgentEngine:
        engine = AgentEngine(event_bus=event_bus)
        
        # Registrar capacidades autorizadas en Producción
        from jarvis.agents.capabilities.health_check import MissionHealthCheckCapability
        from jarvis.agents.capabilities.llm import LLMCapability
        from jarvis.agents.capabilities.obsidian import ObsidianCapability
        from jarvis.agents.capabilities.ostool import OSToolCapability
        from jarvis.agents.capabilities.file_read import WorkspaceScopedFileReadCapability
        
        engine.register_capability(MissionHealthCheckCapability())
        engine.register_capability(LLMCapability())
        engine.register_capability(ObsidianCapability())
        engine.register_capability(OSToolCapability())
        engine.register_capability(WorkspaceScopedFileReadCapability())
        
        return engine

    @staticmethod
    def provide_core_engine(config: SystemConfiguration, agent_engine: AgentEngine, event_bus: Optional[SystemEventBus] = None, memory_engine=None, logger=None, metrics_engine=None) -> CoreEngine:
        services = CoreServices.create_default(event_bus=event_bus)
        engine = CoreEngine(services=services)
        engine._logger_ext = logger
        engine._metrics_ext = metrics_engine
        # Conectar AgentEngine al Orchestrator del CoreEngine
        engine._orchestrator.configure_dependencies(agent_engine, memory_engine, logger=logger, metrics_engine=metrics_engine)
        return engine

    @staticmethod
    def provide_gateway_engine(config: SystemConfiguration, core_engine: CoreEngine) -> GatewayEngine:
        return GatewayEngine(core_engine=core_engine)

    @staticmethod
    def provide_cognitive_engine(config: SystemConfiguration):
        from jarvis.cognition.engine import CognitiveEngine
        from jarvis.cognition.reasoning import ReasoningEngine
        if config.infrastructure_mode == 'real':
            if config.llm_provider == 'openai':
                from jarvis.adapters.openai_adapter import OpenAIAdapter
                import os
                adapter = OpenAIAdapter(api_key=os.environ.get('OPENAI_API_KEY'))
            elif config.llm_provider == 'anthropic':
                from jarvis.adapters.anthropic_adapter import AnthropicAdapter
                import os
                adapter = AnthropicAdapter(api_key=os.environ.get('ANTHROPIC_API_KEY'))
            else:
                from jarvis.adapters.mock_adapter import MockLLMAdapter
                adapter = MockLLMAdapter()
        else:
            from jarvis.adapters.mock_adapter import MockLLMAdapter
            adapter = MockLLMAdapter()
        reasoning = ReasoningEngine(adapter=adapter)
        return CognitiveEngine(reasoning_engine=reasoning)
