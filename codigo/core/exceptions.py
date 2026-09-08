"""
Jerarquía de Excepciones Técnicas del Core Oficial de JARVIS AI.
"""

from typing import Any, Dict, Optional


class CoreException(Exception):
    """Excepción base para todos los errores generados dentro del Core."""

    def __init__(self, message: str, code: str = "CORE_ERROR", details: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.details = details or {}


class IntentAnalysisException(CoreException):
    """Lanzada cuando el análisis de la intención falla o es ambiguo sin recuperación."""

    def __init__(self, message: str, details: Optional[Dict[str, Any]] = None):
        super().__init__(message, code="INTENT_ANALYSIS_ERROR", details=details)


class ContextResolutionException(CoreException):
    """Lanzada cuando la resolución de contexto del Workspace o Memoria falla."""

    def __init__(self, message: str, details: Optional[Dict[str, Any]] = None):
        super().__init__(message, code="CONTEXT_RESOLUTION_ERROR", details=details)


class RoutingException(CoreException):
    """Lanzada cuando no existe ruta o agente disponible para la intención deseada."""

    def __init__(self, message: str, details: Optional[Dict[str, Any]] = None):
        super().__init__(message, code="ROUTING_ERROR", details=details)


class CapabilityExecutionException(CoreException):
    """Lanzada durante un fallo en la ejecución coordinada de una capacidad."""

    def __init__(self, message: str, details: Optional[Dict[str, Any]] = None):
        super().__init__(message, code="CAPABILITY_EXECUTION_ERROR", details=details)


class UserConfirmationRequiredException(CoreException):
    """Señala que una acción sensible requiere confirmación explícita del usuario (ADR-002)."""

    def __init__(self, message: str, confirmation_reason: str, details: Optional[Dict[str, Any]] = None):
        super().__init__(message, code="USER_CONFIRMATION_REQUIRED", details=details)
        self.confirmation_reason = confirmation_reason
