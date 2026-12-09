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
from enum import Enum
from types import MappingProxyType
from typing import Any, Dict, List, Mapping, Optional, Tuple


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


class SwarmAgentRole(Enum):
    """Roles especializados de Swarm 2.0 bajo arbitraje exclusivo del Director (ADR-020)."""

    DIRECTOR = "DIRECTOR"
    RESEARCHER = "RESEARCHER"
    CODER = "CODER"
    CRITIC = "CRITIC"
    EXECUTOR = "EXECUTOR"


@dataclass(frozen=True)
class MissionBudgetSpec:
    """Cuotas máximas globales por misión compartidas por todo el enjambre (ADR-020 / ADR-031)."""

    max_tokens: int
    max_cost_usd: float
    max_steps: int
    max_wall_time_s: float
    max_tool_calls: Optional[int] = None

    def __post_init__(self) -> None:
        if int(self.max_tokens) <= 0:
            raise ValueError("max_tokens debe ser > 0.")
        if float(self.max_cost_usd) < 0.0:
            raise ValueError("max_cost_usd debe ser >= 0.0.")
        if int(self.max_steps) <= 0:
            raise ValueError("max_steps debe ser > 0.")
        if float(self.max_wall_time_s) <= 0.0:
            raise ValueError("max_wall_time_s debe ser > 0.0.")
        if self.max_tool_calls is not None and int(self.max_tool_calls) <= 0:
            raise ValueError("max_tool_calls debe ser > 0 cuando se especifica.")


@dataclass(frozen=True)
class BudgetReservation:
    """Reserva atómica previa a una llamada LLM o ejecución de herramienta en Swarm 2.0."""

    reservation_id: str
    mission_id: str
    agent_role: SwarmAgentRole
    reserved_tokens: int
    reserved_cost_usd: float
    reserved_steps: int
    created_at: float
    reserved_tool_calls: int = 0


@dataclass(frozen=True)
class BudgetSnapshot:
    """Instantánea inmutable del consumo y saldo de presupuesto de misión para telemetría/auditoría."""

    mission_id: str
    spec: MissionBudgetSpec
    committed_tokens: int
    reserved_tokens: int
    remaining_tokens: int
    committed_cost_usd: float
    reserved_cost_usd: float
    remaining_cost_usd: float
    committed_steps: int
    reserved_steps: int
    remaining_steps: int
    elapsed_wall_time_s: float
    remaining_wall_time_s: float
    active_reservations: int
    exhausted: bool
    captured_at: float
    committed_tool_calls: int = 0
    reserved_tool_calls: int = 0
    remaining_tool_calls: Optional[int] = None


@dataclass(frozen=True)
class DirectorArbitrationDecision:
    """Decisión de arbitraje exclusivo emitida por el Director de Swarm 2.0 (ADR-020)."""

    decision_id: str
    mission_id: str
    approved: bool
    selected_agent_role: SwarmAgentRole
    rationale: str
    aborted_branches: Tuple[str, ...] = field(default_factory=tuple)
    consolidated_summary: str = ""
    requires_user_confirmation: bool = False
    decided_at: float = 0.0


class ToolEffectClass(str, Enum):
    """Clasificación fail-closed de efectos secundarios de herramientas locales (ADR-031)."""

    READ_ONLY = "read_only"
    IS_MUTATING = "is_mutating"


@dataclass(frozen=True)
class GovernedToolDescriptor:
    """Descriptor declarativo inmutable de una herramienta local gobernada (ADR-031)."""

    tool_name: str
    family: str
    effect_class: ToolEffectClass
    description: str
    allowed_roles: Tuple[SwarmAgentRole, ...]
    parameter_keys: Tuple[str, ...] = ()
    timeout_s: float = 10.0
    max_output_bytes: int = 65_536
    requires_network: bool = False


@dataclass(frozen=True)
class ToolApprovalReceipt:
    """Recibo inmutable de aprobación humana ADR-002 vinculado a args_digest exacto (ADR-031)."""

    receipt_id: str
    action_id: str
    workspace_id: str
    user_id: str
    step_idempotency_key: str
    args_digest: str
    approved_by: str
    approved_at: float
    expires_at: float


@dataclass(frozen=True)
class ToolCallProposal:
    """Propuesta tipada emitida por un worker al SwarmDirector para invocar una herramienta local."""

    proposal_id: str
    mission_id: str
    branch_id: str
    worker_id: str
    agent_role: SwarmAgentRole
    workspace_id: str
    user_id: str
    tool_name: str
    arguments: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))
    privacy_scope: str = "PRIVATE"
    step_idempotency_key: str = ""
    action_id: Optional[str] = None
    approval_receipt: Optional[Any] = None
    proposed_at: float = 0.0

    def __post_init__(self) -> None:
        frozen_args = MappingProxyType(dict(self.arguments)) if self.arguments else MappingProxyType({})
        object.__setattr__(self, "arguments", frozen_args)


@dataclass(frozen=True)
class SandboxExecutionRequest:
    """Solicitud inmutable de ejecución acotada dentro de LocalToolSandbox (ADR-031)."""

    request_id: str
    workspace_id: str
    user_id: str
    tool_name: str
    argv: Tuple[str, ...] = ()
    target_path: Optional[str] = None
    privacy_scope: str = "PRIVATE"
    offline_mode: bool = False
    timeout_s: float = 5.0
    max_output_bytes: int = 32_768
    max_memory_mb: Optional[int] = None


@dataclass(frozen=True)
class SandboxExecutionResult:
    """Resultado inmutable devuelto por LocalToolSandbox tras ejecución o bloqueo fail-closed."""

    request_id: str
    allowed: bool
    verdict: str
    exit_code: int
    stdout: str
    stderr: str
    truncated: bool
    timed_out: bool
    duration_ms: float
    resolved_path: Optional[str] = None
    error: Optional[str] = None


@dataclass(frozen=True)
class ToolExecutionTrace:
    """Traza auditable inmutable y sanitizada de cada invocación de herramienta (ADR-031 / ADR-026)."""

    tool_call_id: str
    mission_id: str
    worker_id: str
    tool_name: str
    effect_class: ToolEffectClass
    workspace_id: str
    user_id: str
    sanitized_args: Mapping[str, Any]
    args_digest: str
    sandbox_verdict: str
    approval_request_id: Optional[str]
    exit_status: int
    duration_ms: float
    budget_delta_tool_calls: int = 0
    source_ids: Tuple[str, ...] = ()
    recorded_at: float = 0.0

    def __post_init__(self) -> None:
        frozen_args = (
            MappingProxyType(dict(self.sanitized_args))
            if self.sanitized_args
            else MappingProxyType({})
        )
        object.__setattr__(self, "sanitized_args", frozen_args)
