"""
Fábricas (Providers) de Instanciación para el DependencyContainer.

Responsabilidades:
- Proveer fábricas desacopladas para construir MemoryEngine, AgentEngine, CoreEngine, GatewayEngine.

Dependencias Permitidas:
- typing.
- memory, agents, core, gateway.
"""

from memory import MemoryEngine, InMemoryStorageProvider
from agents import AgentEngine
from core import CoreEngine
from gateway import GatewayEngine
from events import SystemEventBus
from .configuration import SystemConfiguration
from typing import Optional
from core.services import CoreServices


class SystemProviders:
    """Fábricas oficiales para la construcción de subsistemas."""

    @staticmethod
    def provide_memory_engine(config: SystemConfiguration, event_bus: Optional[SystemEventBus] = None) -> MemoryEngine:
        if config.infrastructure_mode == 'real':
            from memory.persistent_vector_provider import PersistentVectorProvider
            from memory.embedding import RealEmbeddingProvider, DeterministicEmbeddingProvider
            if config.llm_provider in ['openai', 'anthropic']:
                import os
                embedder = RealEmbeddingProvider(api_key=os.environ.get('OPENAI_API_KEY'))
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
        from agents.capabilities.health_check import MissionHealthCheckCapability
        from agents.capabilities.llm import LLMCapability
        from agents.capabilities.obsidian import ObsidianCapability
        from agents.capabilities.ostool import OSToolCapability
        from agents.capabilities.file_read import WorkspaceScopedFileReadCapability
        
        engine.register_capability(MissionHealthCheckCapability())
        engine.register_capability(LLMCapability())
        engine.register_capability(ObsidianCapability())
        engine.register_capability(OSToolCapability())
        engine.register_capability(WorkspaceScopedFileReadCapability())
        
        return engine

    @staticmethod
    def provide_core_engine(config: SystemConfiguration, agent_engine: AgentEngine, event_bus: Optional[SystemEventBus] = None, memory_engine=None) -> CoreEngine:
        services = CoreServices.create_default(event_bus=event_bus)
        engine = CoreEngine(services=services)
        # Conectar AgentEngine al Orchestrator del CoreEngine
        engine._orchestrator._agent_engine = agent_engine
        engine._orchestrator._memory_engine = memory_engine
        return engine

    @staticmethod
    def provide_gateway_engine(config: SystemConfiguration, core_engine: CoreEngine) -> GatewayEngine:
        return GatewayEngine(core_engine=core_engine)

    @staticmethod
    def provide_cognitive_engine(config: SystemConfiguration):
        from cognition.engine import CognitiveEngine
        from cognition.reasoning import ReasoningEngine
        if config.infrastructure_mode == 'real':
            if config.llm_provider == 'openai':
                from adapters.openai_adapter import OpenAIAdapter
                import os
                adapter = OpenAIAdapter(api_key=os.environ.get('OPENAI_API_KEY'))
            elif config.llm_provider == 'anthropic':
                from adapters.anthropic_adapter import AnthropicAdapter
                import os
                adapter = AnthropicAdapter(api_key=os.environ.get('ANTHROPIC_API_KEY'))
            else:
                from adapters.mock_adapter import MockLLMAdapter
                adapter = MockLLMAdapter()
        else:
            from adapters.mock_adapter import MockLLMAdapter
            adapter = MockLLMAdapter()
        reasoning = ReasoningEngine(adapter=adapter)
        return CognitiveEngine(reasoning_engine=reasoning)
