"""
Contratos y Estructuras de Datos del Subsistema de Agentes de JARVIS AI.

Responsabilidades:
- Definir las dataclasses inmutables de transferencia para tareas, resultados, pasos y auditoría.

Dependencias Permitidas:
- Dataclasses y typing nativos de Python.

Dependencias Prohibidas:
- Dependencias con Core, Gateway, Memory o librerías de terceros.
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass(frozen=True)
class ExecutionContext:
    """Contexto constitucional inmutable entregado por el Core a la Task."""
    workspace_id: str
    user_id: str
    permitted_tools: List[str] = field(default_factory=list)
    active_memory_snippets: List[str] = field(default_factory=list)
    security_policies: Dict[str, Any] = field(default_factory=dict)
    max_steps: int = 10
    timeout: float = 30.0


@dataclass(frozen=True)
class AgentTaskRequest:
    """Solicitud de Task inmutable entregada desde el Core a un Agente."""
    task_id: str
    mission_id: str
    agent_type: str
    objective: str
    execution_context: ExecutionContext
    parameters: Dict[str, Any] = field(default_factory=dict)
    timestamp: float = field(default=0.0)


@dataclass(frozen=True)
class ToolCall:
    """Invocación de una herramienta por parte del StepEngine."""
    call_id: str
    tool_name: str
    parameters: Dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ToolResult:
    """Resultado determinista devuelto por una herramienta."""
    call_id: str
    tool_name: str
    success: bool
    output_text: str
    data: Dict[str, Any] = field(default_factory=dict)
    error_message: Optional[str] = None


@dataclass(frozen=True)
class StepResult:
    """Resultado inmutable de un paso individual ejecutado en el StepEngine."""
    step_index: int
    tool_call: Optional[ToolCall] = None
    tool_result: Optional[ToolResult] = None
    thought_summary: str = ""
    success: bool = True
    requires_user_confirmation: bool = False
    confirmation_reason: Optional[str] = None
    timestamp: float = field(default=0.0)


@dataclass(frozen=True)
class ExecutionReport:
    """Reporte auditable inmutable que consolida toda la ejecución de la Task."""
    report_id: str
    task_id: str
    mission_id: str
    agent_type: str
    total_steps_executed: int
    steps_history: List[StepResult] = field(default_factory=list)
    tools_used: List[str] = field(default_factory=list)
    final_output: str = ""
    total_execution_time: float = 0.0
    timestamp: float = field(default=0.0)


@dataclass(frozen=True)
class AgentTaskResult:
    """Resultado inmutable devuelto por un Agente hacia el CoreEngine."""
    task_id: str
    mission_id: str
    success: bool
    status_name: str
    execution_report: ExecutionReport
    summary: str
    data: Dict[str, Any] = field(default_factory=dict)
    confirmation_reason: Optional[str] = None
    error_message: Optional[str] = None
