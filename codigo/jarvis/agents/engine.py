"""
Facade Principal (AgentEngine) del Subsistema de Agentes de JARVIS AI.

Responsabilidades:
- Exponer el punto unificado de interacción del subsistema de agentes que consumirá posteriormente el Core.
- Registrar agentes y herramientas sin acoplamiento con Gateway, Memory o Core.

Dependencias Permitidas:
- typing.
- .contracts, .exceptions, .tool_registry, .executor, .base_agent.

Dependencias Prohibidas:
- Dependencias con Core, Gateway, Memory, LLMs o modelos de IA reales.
"""

from typing import Any, Callable, Dict, Optional
from .base_agent import BaseAgent
from .contracts import AgentTaskRequest, AgentTaskResult, ToolExecutionTrace
from .exceptions import AgentExecutionError
from .executor import AgentExecutor
from .tool_registry import BaseTool, ToolRegistry
from jarvis.events import SystemEventBus
from .capabilities.registry import CapabilityRegistry
from .capabilities.base import BaseCapability
from .capabilities.tool_adapter import ToolCapabilityAdapter

class AgentEngine:
    """Facade central de la Capa de Agentes Oficial."""

    def __init__(
        self,
        event_bus: Optional[SystemEventBus] = None,
        tool_cache: Optional[Any] = None,
        trace_sink: Optional[Callable[[ToolExecutionTrace], None]] = None,
    ):
        self._tool_registry = ToolRegistry()
        self._capability_registry = CapabilityRegistry()
        self._agents: Dict[str, BaseAgent] = {}
        self._tool_cache = tool_cache
        self._trace_sink = trace_sink
        self._executor = AgentExecutor(
            self._tool_registry,
            self._capability_registry,
            event_bus,
            tool_cache=tool_cache,
            trace_sink=trace_sink,
        )

    @property
    def trace_sink(self) -> Optional[Callable[[ToolExecutionTrace], None]]:
        return self._trace_sink

    def set_trace_sink(self, trace_sink: Optional[Callable[[ToolExecutionTrace], None]]) -> None:
        self._trace_sink = trace_sink
        self._executor.set_trace_sink(trace_sink)

    @property
    def tool_registry(self) -> ToolRegistry:
        return self._tool_registry

    def register_tool(self, tool: BaseTool, expose_as_capability: bool = True) -> None:
        """Registra una herramienta autorizada en ToolRegistry y opcionalmente como BaseCapability unificada."""
        self._tool_registry.register(tool)
        if expose_as_capability and not self._capability_registry.has_capability(tool.tool_id):
            self._capability_registry.register(ToolCapabilityAdapter(tool, tool_cache=self._tool_cache))

    @property
    def capability_registry(self) -> CapabilityRegistry:
        return self._capability_registry

    def register_capability(self, capability: BaseCapability) -> None:
        """Registra una capability autorizada en el catálogo global del subsistema."""
        self._capability_registry.register(capability)

    def register_agent(self, agent: BaseAgent) -> None:
        """Registra un agente especializado en la Capa de Agentes."""
        if not agent or not agent.agent_type:
            raise AgentExecutionError("Agente no válido para registro.")
        self._agents[agent.agent_type] = agent

    def get_agent(self, agent_type: str) -> Optional[BaseAgent]:
        """Obtiene un agente registrado por su tipo."""
        return self._agents.get(agent_type)

    def execute_task(self, request: AgentTaskRequest) -> AgentTaskResult:
        """Punto de entrada consumible por el CoreEngine para despachar una Task a un Agente."""
        agent = self.get_agent(request.agent_type)
        if agent:
            return agent.execute_task(request)

        # Si no hay un agente específico registrado, el AgentExecutor procesa la tarea directamente
        return self._executor.run_execution_cycle(request)
