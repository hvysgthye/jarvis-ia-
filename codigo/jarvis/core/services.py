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
from jarvis.events import SystemEventBus
from jarvis.observability.contracts import TraceContext
from jarvis.observability.tracing import DistributedTracing
from typing import Optional

@dataclass(frozen=True)
class CoreServices:
    lifecycle: LifecycleManager
    intent_analyzer: IntentAnalyzer
    context_manager: ContextManager
    task_router: TaskRouter
    orchestrator: Orchestrator
    gatekeeper: UserGatekeeper
    event_bus: Optional[SystemEventBus] = None

    @classmethod
    def create_default(cls, event_bus: Optional[SystemEventBus] = None) -> "CoreServices":
        return cls(
            lifecycle=LifecycleManager(),
            intent_analyzer=IntentAnalyzer(),
            context_manager=ContextManager(),
            task_router=TaskRouter(),
            orchestrator=Orchestrator(event_bus=event_bus),
            gatekeeper=UserGatekeeper(),
            event_bus=event_bus
        )
