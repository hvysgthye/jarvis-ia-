"""
Contratos y Estructuras de Datos del Gateway Oficial de JARVIS AI.
"""

from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Any, Dict, Optional


class GatewayStatus(Enum):
    SUCCESS = "SUCCESS"
    REQUIRES_USER_CONFIRMATION = "REQUIRES_USER_CONFIRMATION"
    ERROR = "ERROR"


@dataclass(frozen=True)
class InboundChannelRequest:
    """Solicitud recibida desde una interfaz o canal externo."""
    channel_id: str
    channel_user_id: str
    workspace_id: str
    raw_message: str
    channel_metadata: Dict[str, Any] = field(default_factory=dict)
    timestamp: float = field(default=0.0)


@dataclass(frozen=True)
class GatewayErrorDetails:
    """Detalle de error generado en la frontera del Gateway."""
    code: str
    message: str
    details: Dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ConfirmationPrompt:
    """Detalles de confirmación ADR-002 formateados para la interfaz del canal."""
    reason: str
    instructions: str = "Responda [SI] para autorizar o [NO] para cancelar."


@dataclass(frozen=True)
class GatewayResponse:
    """Respuesta estructurada devuelta por el Gateway hacia la interfaz de origen."""
    request_id: str
    channel_id: str
    status: GatewayStatus
    text_output: str
    confirmation_prompt: Optional[ConfirmationPrompt] = None
    data: Dict[str, Any] = field(default_factory=dict)
    error: Optional[GatewayErrorDetails] = None
    timestamp: float = field(default=0.0)
