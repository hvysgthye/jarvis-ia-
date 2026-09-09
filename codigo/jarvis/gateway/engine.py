"""
Motor Principal del Gateway (GatewayEngine) del Gateway Oficial de JARVIS AI.
Facade central de frontera que coordina validación, normalización, despacho y formateo.
"""

import time
import sys
from pathlib import Path
from typing import Optional

codigo_path = Path(__file__).resolve().parent.parent
if str(codigo_path) not in sys.path:
    sys.path.insert(0, str(codigo_path))

from jarvis.core import CoreEngine, CoreState
from .contracts import (
    GatewayErrorDetails,
    GatewayResponse,
    GatewayStatus,
    InboundChannelRequest,
)
from .dispatcher import CoreDispatcher
from .exceptions import GatewayException, GatewayValidationError
from .formatter import ResponseFormatter
from .normalizer import RequestNormalizer
from .validator import RequestValidator


class GatewayEngine:
    """Coordinador de Frontera del Gateway (ADR-007, PLANO-007)."""

    def __init__(self, core_engine: CoreEngine):
        self._core_engine = core_engine
        self._validator = RequestValidator()
        self._normalizer = RequestNormalizer()
        self._dispatcher = CoreDispatcher(core_engine)
        self._formatter = ResponseFormatter()

    def process_channel_request(self, request: InboundChannelRequest) -> GatewayResponse:
        """Procesa una InboundChannelRequest validándola, normalizándola y despachándola al Core."""
        timestamp_now = time.time()
        channel_id = request.channel_id if request and request.channel_id else "unknown_channel"

        try:
            # 1. Validación de frontera
            self._validator.validate(request)

            # 2. Normalización a CoreRequest
            core_req = self._normalizer.normalize(request)

            # 3. Despacho al CoreEngine
            core_resp = self._dispatcher.dispatch(core_req)

            # 4. Formateo a GatewayResponse
            return self._formatter.format_response(channel_id, core_resp)

        except GatewayValidationError as e:
            return GatewayResponse(
                request_id="req_validation_failed",
                channel_id=channel_id,
                status=GatewayStatus.ERROR,
                text_output=f"Error de validación en Gateway: {e.message}",
                error=GatewayErrorDetails(code=e.code, message=e.message, details=e.details),
                timestamp=timestamp_now
            )

        except GatewayException as e:
            return GatewayResponse(
                request_id="req_gateway_failed",
                channel_id=channel_id,
                status=GatewayStatus.ERROR,
                text_output=f"Fallo en Capa Gateway: {e.message}",
                error=GatewayErrorDetails(code=e.code, message=e.message, details=e.details),
                timestamp=timestamp_now
            )

        except Exception as e:
            return GatewayResponse(
                request_id="req_unhandled_failed",
                channel_id=channel_id,
                status=GatewayStatus.ERROR,
                text_output="Fallo interno no controlado en la Capa Gateway.",
                error=GatewayErrorDetails(
                    code="UNHANDLED_GATEWAY_ERROR",
                    message=str(e)
                ),
                timestamp=timestamp_now
            )
