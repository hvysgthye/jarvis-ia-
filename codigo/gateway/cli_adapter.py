"""
Adaptador de Canal CLI (CLIChannelAdapter) del Gateway Oficial.
Conector de canal de consola de comandos para la Fase I del Gateway.
"""

import time
from typing import TYPE_CHECKING, Any, Dict, Optional
from .adapter import BaseChannelAdapter
from .contracts import GatewayResponse, InboundChannelRequest

if TYPE_CHECKING:
    from .engine import GatewayEngine


class CLIChannelAdapter(BaseChannelAdapter):
    """Adaptador específico para la interfaz de consola/CLI."""

    def __init__(self, gateway_engine: "GatewayEngine"):
        super().__init__(channel_id="cli")
        self._gateway_engine = gateway_engine

    def send_request(
        self,
        raw_input: str,
        workspace_id: str,
        user_id: str = "default_user",
        metadata: Optional[Dict[str, Any]] = None
    ) -> GatewayResponse:
        inbound_req = InboundChannelRequest(
            channel_id=self.channel_id,
            channel_user_id=user_id,
            workspace_id=workspace_id,
            raw_message=raw_input,
            channel_metadata=metadata or {},
            timestamp=time.time()
        )
        return self._gateway_engine.process_channel_request(inbound_req)
