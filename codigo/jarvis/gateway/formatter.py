"""
Formateador de Respuestas (ResponseFormatter) del Gateway Oficial.
"""

import time
import sys
from pathlib import Path

codigo_path = Path(__file__).resolve().parent.parent
if str(codigo_path) not in sys.path:
    sys.path.insert(0, str(codigo_path))

from jarvis.core.contracts import CoreResponse, CoreStatus
from .contracts import (
    ConfirmationPrompt,
    GatewayErrorDetails,
    GatewayResponse,
    GatewayStatus,
)


class ResponseFormatter:
    """Transforma CoreResponse en el contrato GatewayResponse adaptado al canal."""

    def format_response(self, channel_id: str, core_response: CoreResponse) -> GatewayResponse:
        timestamp_now = time.time()

        if core_response.status == CoreStatus.SUCCESS:
            return GatewayResponse(
                request_id=core_response.request_id,
                channel_id=channel_id,
                status=GatewayStatus.SUCCESS,
                text_output=core_response.text_output,
                data=core_response.data,
                timestamp=timestamp_now
            )

        elif core_response.status == CoreStatus.REQUIRES_USER_CONFIRMATION:
            prompt = ConfirmationPrompt(
                reason=core_response.confirmation_reason or "Acción sensible requiere autorización.",
                instructions="Por favor responda [SI] para autorizar o [NO] para rechazar la operación."
            )
            return GatewayResponse(
                request_id=core_response.request_id,
                channel_id=channel_id,
                status=GatewayStatus.REQUIRES_USER_CONFIRMATION,
                text_output=core_response.text_output,
                confirmation_prompt=prompt,
                data=core_response.data,
                timestamp=timestamp_now
            )

        else:  # ERROR
            err_details = None
            if core_response.error:
                err_details = GatewayErrorDetails(
                    code=core_response.error.code,
                    message=core_response.error.message,
                    details=core_response.error.details
                )

            return GatewayResponse(
                request_id=core_response.request_id,
                channel_id=channel_id,
                status=GatewayStatus.ERROR,
                text_output=core_response.text_output,
                error=err_details,
                timestamp=timestamp_now
            )
