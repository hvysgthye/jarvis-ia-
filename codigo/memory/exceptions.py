"""
Jerarquía de Excepciones de la Capa de Memoria Oficial de JARVIS AI.
"""

from typing import Any, Dict, Optional


class MemoryException(Exception):
    """Excepción base para todos los errores originados en el subsistema de Memoria."""

    def __init__(self, message: str, code: str = "MEMORY_ERROR", details: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.details = details or {}


class MemoryNotFoundException(MemoryException):
    """Lanzada cuando un elemento de memoria solicitado no existe o fue eliminado."""

    def __init__(self, message: str, details: Optional[Dict[str, Any]] = None):
        super().__init__(message, code="MEMORY_NOT_FOUND", details=details)


class WorkspaceAccessDeniedException(MemoryException):
    """Lanzada cuando se intenta acceder o almacenar memoria sin un workspace_id válido (ADR-003)."""

    def __init__(self, message: str, details: Optional[Dict[str, Any]] = None):
        super().__init__(message, code="WORKSPACE_ACCESS_DENIED", details=details)


class PolicyEvaluationException(MemoryException):
    """Lanzada cuando la evaluación de políticas de conocimiento falla."""

    def __init__(self, message: str, details: Optional[Dict[str, Any]] = None):
        super().__init__(message, code="POLICY_EVALUATION_ERROR", details=details)
