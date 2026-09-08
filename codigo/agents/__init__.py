"""
Subpaquete de Agentes Oficial de JARVIS AI (Misiones 014 a 019).
Subsistema de Agentes.
"""

from .contracts import (
    AgentTaskRequest,
    AgentTaskResult,
    StepResult,
    ToolCall,
    ToolResult,
    ExecutionContext,
    ExecutionReport,
)
from .exceptions import (
    AgentException,
    AgentAuthorizationError,
    AgentPolicyViolation,
    AgentToolError,
    AgentExecutionError,
    AgentStepLimitExceeded,
    AgentTimeout,
    AgentWorkspaceViolation,
    AgentCancelled,
)
from .state import AgentState, MissionState, ExecutionState
from .tool_registry import BaseTool, ToolRegistry
from .step_engine import StepEngine
from .base_agent import BaseAgent
from .executor import AgentExecutor
from .engine import AgentEngine

__all__ = [
    "AgentTaskRequest",
    "AgentTaskResult",
    "StepResult",
    "ToolCall",
    "ToolResult",
    "ExecutionContext",
    "ExecutionState",
    "ExecutionReport",
    "AgentException",
    "AgentAuthorizationError",
    "AgentPolicyViolation",
    "AgentToolError",
    "AgentExecutionError",
    "AgentStepLimitExceeded",
    "AgentTimeout",
    "AgentWorkspaceViolation",
    "AgentCancelled",
    "AgentState",
    "MissionState",
    "BaseTool",
    "ToolRegistry",
    "StepEngine",
    "BaseAgent",
    "AgentExecutor",
    "AgentEngine",
]
