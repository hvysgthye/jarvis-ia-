"""
Modelos de Estado del Subsistema de Agentes de JARVIS AI.

Responsabilidades:
- Definir los Enums oficiales de estados del agente (AgentState) y de la misión (MissionState).
- Definir la dataclass mutable de estado local de ejecución (ExecutionState).

Dependencias Permitidas:
- dataclasses, enum y typing nativos de Python.

Dependencias Prohibidas:
- Dependencias con Core, Gateway, Memory o librerías de terceros.
"""

from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Any, Dict, List
from .contracts import StepResult


class AgentState(Enum):
    IDLE = auto()
    READY = auto()
    VALIDATING_AUTHORITY = auto()
    PLANNING = auto()
    EXECUTING = auto()
    VALIDATING_POLICY = auto()
    WAITING_TOOL = auto()
    VALIDATING_RESULT = auto()
    SUCCESS = auto()
    FAILED = auto()
    CANCELLED = auto()
    REQUIRES_CONFIRMATION = auto()


class MissionState(Enum):
    CREATED = auto()
    ANALYZING = auto()
    PLANNING = auto()
    DISPATCHING = auto()
    RUNNING = auto()
    WAITING_CONFIRMATION = auto()
    REPLANNING = auto()
    COMPLETED = auto()
    FAILED = auto()
    CANCELLED = auto()


@dataclass(frozen=True)
class ExecutionState:
    """Estado local volátil de ejecución de la tarea activa. Nunca almacena estado global del sistema."""
    task_id: str
    current_step_index: int = 0
    executed_steps: List[StepResult] = field(default_factory=list)
    local_variables: Dict[str, Any] = field(default_factory=dict)
    tools_called_names: List[str] = field(default_factory=list)

    def add_step_result(self, step_result: StepResult) -> "ExecutionState":
        new_steps = list(self.executed_steps) + [step_result]
        new_tools = list(self.tools_called_names)
        if step_result.tool_call:
            new_tools.append(step_result.tool_call.tool_name)
        
        return ExecutionState(
            task_id=self.task_id,
            current_step_index=self.current_step_index + 1,
            executed_steps=new_steps,
            local_variables=dict(self.local_variables),
            tools_called_names=new_tools
        )
