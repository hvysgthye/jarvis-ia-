"""Excepciones tipadas fail-closed para el Pipeline Local de Voz (ADR-028)."""

from .contracts import VoiceAvailabilityStatus


class VoicePipelineError(RuntimeError):
    """Error base del subsistema local de voz."""

    def __init__(
        self,
        message: str,
        *,
        reason_code: str = "VOICE_PIPELINE_ERROR",
        availability_status: VoiceAvailabilityStatus = VoiceAvailabilityStatus.FAIL,
    ) -> None:
        super().__init__(message)
        self.reason_code = reason_code
        self.availability_status = availability_status


class VoiceUnavailableError(VoicePipelineError):
    """Error explícito BLOCKED cuando faltan dispositivos, binarios o pesos locales STT/TTS."""

    def __init__(
        self,
        message: str,
        *,
        reason_code: str = "LOCAL_VOICE_MODEL_UNAVAILABLE",
    ) -> None:
        super().__init__(
            message,
            reason_code=reason_code,
            availability_status=VoiceAvailabilityStatus.BLOCKED,
        )


class VoicePrivacyViolationError(PermissionError):
    """Error fail-closed ante cualquier intento de fuga de audio o transcripción bajo LOCAL_ONLY."""

    def __init__(
        self,
        message: str,
        *,
        reason_code: str = "LOCAL_ONLY_VOICE_EGRESS_BLOCKED",
    ) -> None:
        super().__init__(message)
        self.reason_code = reason_code
