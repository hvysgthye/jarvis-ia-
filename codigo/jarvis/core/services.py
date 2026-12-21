"""
Fachada de Servicios del Core (CoreServices).

Responsabilidades:
- Agrupar la inyección de dependencias internas del CoreEngine para evitar el Parameter Explosion (H-03).

Dependencias Permitidas:
- dataclasses nativas de Python.
- Módulos internos del Core: LifecycleManager, IntentAnalyzer, ContextManager, TaskRouter, Orchestrator, UserGatekeeper.
"""

from dataclasses import dataclass
from .lifecycle import LifecycleManager
from .intent_analyzer import IntentAnalyzer
from .context_manager import ContextManager
from .task_router import TaskRouter
from .orchestrator import Orchestrator
from .gatekeeper import UserGatekeeper
from .confirmation_store import PendingConfirmationStore
from jarvis.events import SystemEventBus
from typing import Any, Optional

@dataclass(frozen=True)
class CoreServices:
    lifecycle: LifecycleManager
    intent_analyzer: IntentAnalyzer
    context_manager: ContextManager
    task_router: TaskRouter
    orchestrator: Orchestrator
    gatekeeper: UserGatekeeper
    event_bus: Optional[SystemEventBus] = None
    snapshot_engine: Optional[Any] = None
    conversation_store: Optional[Any] = None
    confirmation_store: Optional[PendingConfirmationStore] = None

    @classmethod
    def create_default(
        cls,
        event_bus: Optional[SystemEventBus] = None,
        snapshot_engine: Optional[Any] = None,
        conversation_store: Optional[Any] = None,
        confirmation_store: Optional[PendingConfirmationStore] = None,
        agent_engine: Optional[Any] = None,
        context_manager: Optional[ContextManager] = None,
    ) -> "CoreServices":
        resolved_agent_engine = agent_engine
        if resolved_agent_engine is None:
            from jarvis.agents import AgentEngine
            from jarvis.agents.capabilities.health_check import MissionHealthCheckCapability
            from jarvis.agents.capabilities.llm import LLMCapability

            resolved_agent_engine = AgentEngine(event_bus=event_bus)
            resolved_agent_engine.register_capability(MissionHealthCheckCapability())
            resolved_agent_engine.register_capability(LLMCapability())

        return cls(
            lifecycle=LifecycleManager(),
            intent_analyzer=IntentAnalyzer(
                capability_registry=getattr(resolved_agent_engine, "capability_registry", None)
            ),
            context_manager=context_manager or ContextManager(),
            task_router=TaskRouter(),
            orchestrator=Orchestrator(agent_engine=resolved_agent_engine, event_bus=event_bus),
            gatekeeper=UserGatekeeper(),
            event_bus=event_bus,
            snapshot_engine=snapshot_engine,
            conversation_store=conversation_store,
            confirmation_store=confirmation_store or PendingConfirmationStore(),
        )
