"""Paquete JARVIS Pipeline Local de Voz Continua Offline (Fase 14.1 — ADR-028)."""

from .contracts import (
    PCMFrame,
    SynthesizedAudioChunk,
    TranscriptionResult,
    VoiceAvailabilityReport,
    VoiceAvailabilityStatus,
    VoiceGatewayRequest,
    VoicePipelineState,
    VoiceStatusSnapshot,
    VoiceTurnTelemetry,
)
from .exceptions import (
    VoicePipelineError,
    VoicePrivacyViolationError,
    VoiceUnavailableError,
)
from .pipeline import (
    LocalVADProcessor,
    LocalVoicePipeline,
    LocalWakeWordDetector,
    VolatilePCMRingBuffer,
    compute_pcm16_rms,
    split_incremental_clauses,
)
from .providers import (
    FasterWhisperSTTProvider,
    KokoroTTSProvider,
    LocalSTTProvider,
    LocalTTSProvider,
    LoopbackPCMTestingVoiceProvider,
    PiperTTSProvider,
    WhisperCppSTTProvider,
    generate_pcm_tone_frame,
    pcm_frames_to_float32_16k,
    pcm_frames_to_wav_bytes,
)

__all__ = [
    "FasterWhisperSTTProvider",
    "KokoroTTSProvider",
    "LocalSTTProvider",
    "LocalTTSProvider",
    "LocalVADProcessor",
    "LocalVoicePipeline",
    "LocalWakeWordDetector",
    "LoopbackPCMTestingVoiceProvider",
    "PCMFrame",
    "PiperTTSProvider",
    "SynthesizedAudioChunk",
    "TranscriptionResult",
    "VoiceAvailabilityReport",
    "VoiceAvailabilityStatus",
    "VoiceGatewayRequest",
    "VoicePipelineError",
    "VoicePipelineState",
    "VoicePrivacyViolationError",
    "VoiceStatusSnapshot",
    "VoiceTurnTelemetry",
    "VoiceUnavailableError",
    "VolatilePCMRingBuffer",
    "WhisperCppSTTProvider",
    "compute_pcm16_rms",
    "generate_pcm_tone_frame",
    "pcm_frames_to_float32_16k",
    "pcm_frames_to_wav_bytes",
    "split_incremental_clauses",
]
