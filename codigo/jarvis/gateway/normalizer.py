"""
Normalizador de Contratos (RequestNormalizer) del Gateway Oficial.
"""

import time
import uuid
import sys
from pathlib import Path

# Importación limpia del contrato CoreRequest del Core
codigo_path = Path(__file__).resolve().parent.parent
if str(codigo_path) not in sys.path:
    sys.path.insert(0, str(codigo_path))

from jarvis.core.contracts import CoreRequest
from .contracts import InboundChannelRequest


class RequestNormalizer:
    """Transforma InboundChannelRequest en la estructura tipada e inmutable CoreRequest."""

    def normalize(self, request: InboundChannelRequest) -> CoreRequest:
        req_id = f"req_{uuid.uuid4().hex[:8]}"
        timestamp_now = request.timestamp if request.timestamp > 0 else time.time()

        metadata = request.channel_metadata.copy() if request.channel_metadata else {}
        metadata["gateway_normalized"] = True
        metadata["original_channel"] = request.channel_id

        return CoreRequest(
            request_id=req_id,
            channel_id=request.channel_id.strip(),
            user_id=request.channel_user_id.strip() if request.channel_user_id else "default_user",
            workspace_id=request.workspace_id.strip(),
            message=request.raw_message.strip(),
            metadata=metadata,
            timestamp=timestamp_now
        )
