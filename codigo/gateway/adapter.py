"""
Adaptador Base de Canales (BaseChannelAdapter) del Gateway Oficial.
Clase base abstracta que permite la incorporación de múltiples canales sin modificar el Core (ADR-006).
"""

from abc import ABC, abstractmethod
from typing import Any, Dict
from .contracts import GatewayResponse, InboundChannelRequest


class BaseChannelAdapter(ABC):
    """Interfaz abstracta para conectores de canal hacia el Gateway."""

    def __init__(self, channel_id: str):
        self._channel_id = channel_id

    @property
    def channel_id(self) -> str:
        return self._channel_id

    @abstractmethod
    def send_request(self, raw_input: str, user_id: str, workspace_id: str, metadata: Dict[str, Any] = None) -> GatewayResponse:
        """Transmite una solicitud del canal al Gateway y devuelve la respuesta formateada."""
        pass
