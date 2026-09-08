"""
Jerarquía de Excepciones del Gateway Oficial de JARVIS AI.
"""

from typing import Any, Dict, Optional


class GatewayException(Exception):
    """Excepción base para todos los errores originados en la Capa Gateway."""

    def __init__(self, message: str, code: str = "GATEWAY_ERROR", details: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.details = details or {}


class GatewayValidationError(GatewayException):
    """Lanzada cuando una solicitud de canal no supera las validaciones de frontera."""

    def __init__(self, message: str, details: Optional[Dict[str, Any]] = None):
        super().__init__(message, code="GATEWAY_VALIDATION_ERROR", details=details)


class GatewayDispatchError(GatewayException):
    """Lanzada cuando la entrega o comunicación con el Core falla."""

    def __init__(self, message: str, details: Optional[Dict[str, Any]] = None):
        super().__init__(message, code="GATEWAY_DISPATCH_ERROR", details=details)
