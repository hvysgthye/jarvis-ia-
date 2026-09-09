"""
Capa Gateway Oficial de JARVIS AI (ADR-006, ADR-007, PLANO-007).
Frontera Única de Entrada al Sistema.
"""

from .contracts import (
    InboundChannelRequest,
    GatewayResponse,
    GatewayStatus,
)
from .exceptions import (
    GatewayException,
    GatewayValidationError,
    GatewayDispatchError,
)
from .adapter import BaseChannelAdapter
from .cli_adapter import CLIChannelAdapter
from .engine import GatewayEngine

__all__ = [
    "InboundChannelRequest",
    "GatewayResponse",
    "GatewayStatus",
    "GatewayException",
    "GatewayValidationError",
    "GatewayDispatchError",
    "BaseChannelAdapter",
    "CLIChannelAdapter",
    "GatewayEngine",
]
