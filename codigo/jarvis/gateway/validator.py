"""
Validador de Frontera (RequestValidator) del Gateway Oficial.
"""

from .contracts import InboundChannelRequest
from .exceptions import GatewayValidationError


class RequestValidator:
    """Valida la integridad y restricciones de frontera de una solicitud entrante."""

    MAX_MESSAGE_LENGTH = 10000

    def validate(self, request: InboundChannelRequest) -> None:
        if not request:
            raise GatewayValidationError("Solicitud nula recibida en el Gateway.")

        if not request.channel_id or not request.channel_id.strip():
            raise GatewayValidationError("ID de canal no especificado o inválido.")

        if not request.workspace_id or not request.workspace_id.strip():
            raise GatewayValidationError("ID de Workspace no especificado o inválido.")

        if not request.raw_message or not request.raw_message.strip():
            raise GatewayValidationError("El mensaje de la solicitud no puede estar vacío.")

        if len(request.raw_message) > self.MAX_MESSAGE_LENGTH:
            raise GatewayValidationError(
                f"El mensaje excede la longitud máxima permitida ({self.MAX_MESSAGE_LENGTH} caracteres).",
                details={"length": len(request.raw_message)}
            )
