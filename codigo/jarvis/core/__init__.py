"""
Core Oficial de JARVIS AI - Capa de Orquestación (ADR-001, PLANO-002)
"""

from .contracts import (
    CoreRequest,
    CoreResponse,
    CoreStatus,
    IntentType,
    ParsedIntent,
    ExecutionPlan,
    ExecutionResult,
)
from .exceptions import (
    CoreException,
    IntentAnalysisException,
    ContextResolutionException,
    RoutingException,
    CapabilityExecutionException,
    UserConfirmationRequiredException,
)
from .lifecycle import CoreState, LifecycleManager
from .engine import CoreEngine

__all__ = [
    "CoreRequest",
    "CoreResponse",
    "CoreStatus",
    "IntentType",
    "ParsedIntent",
    "ExecutionPlan",
    "ExecutionResult",
    "CoreException",
    "IntentAnalysisException",
    "ContextResolutionException",
    "RoutingException",
    "CapabilityExecutionException",
    "UserConfirmationRequiredException",
    "CoreState",
    "LifecycleManager",
    "CoreEngine",
]
