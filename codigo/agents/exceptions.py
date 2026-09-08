"""
Jerarquía de Excepciones del Subsistema de Agentes de JARVIS AI.

Responsabilidades:
- Definir las excepciones tipadas para controlar fallos de autoridad, contexto, herramientas y límites.

Dependencias Permitidas:
- typing nativo de Python.

Dependencias Prohibidas:
- Dependencias con Core, Gateway, Memory o librerías de terceros.
"""

from typing import Any, Dict, Optional


class AgentException(Exception):
    """Excepción base para todos los errores originados en el Subsistema de Agentes."""

    def __init__(self, message: str, code: str = "AGENT_ERROR", details: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.details = details or {}


class AgentAuthorizationError(AgentException):
    """Lanzada cuando se intenta ejecutar una acción o tarea sin la autoridad debida."""

    def __init__(self, message: str, details: Optional[Dict[str, Any]] = None):
        super().__init__(message, code="AGENT_AUTHORIZATION_ERROR", details=details)


class AgentPolicyViolation(AgentException):
    """Lanzada cuando un paso violaría las políticas de seguridad o requiere confirmación ADR-002."""

    def __init__(self, message: str, details: Optional[Dict[str, Any]] = None):
        super().__init__(message, code="AGENT_POLICY_VIOLATION", details=details)


class AgentToolError(AgentException):
    """Lanzada cuando la invocación o resolución de una herramienta falla."""

    def __init__(self, message: str, details: Optional[Dict[str, Any]] = None):
        super().__init__(message, code="AGENT_TOOL_ERROR", details=details)


class AgentExecutionError(AgentException):
    """Lanzada durante fallos no recuperables en la ejecución táctica del agente."""

    def __init__(self, message: str, details: Optional[Dict[str, Any]] = None):
        super().__init__(message, code="AGENT_EXECUTION_ERROR", details=details)


class AgentStepLimitExceeded(AgentException):
    """Lanzada cuando la ejecución excede el número máximo de pasos autorizados (maxSteps)."""

    def __init__(self, message: str, details: Optional[Dict[str, Any]] = None):
        super().__init__(message, code="AGENT_STEP_LIMIT_EXCEEDED", details=details)


class AgentTimeout(AgentException):
    """Lanzada cuando el tiempo de ejecución de la tarea supera el límite máximo."""

    def __init__(self, message: str, details: Optional[Dict[str, Any]] = None):
        super().__init__(message, code="AGENT_TIMEOUT", details=details)


class AgentWorkspaceViolation(AgentException):
    """Lanzada cuando un paso o herramienta intenta operar fuera del workspace_id (ADR-003)."""

    def __init__(self, message: str, details: Optional[Dict[str, Any]] = None):
        super().__init__(message, code="AGENT_WORKSPACE_VIOLATION", details=details)


class AgentCancelled(AgentException):
    """Lanzada cuando la Task es cancelada o revocada por el Core/Usuario."""

    def __init__(self, message: str, details: Optional[Dict[str, Any]] = None):
        super().__init__(message, code="AGENT_CANCELLED", details=details)
