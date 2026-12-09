"""
Contratos inmutables para el Pipeline Local de Voz Continua Offline (Fase 14.1 — ADR-028).

Invariantes constitucionales:
- Exclusivamente `Enum` y `@dataclass(frozen=True)` (ConstitutionValidator 5/5 PASS).
- Cero dependencias hacia `jarvis.gateway` (0 ciclos DAG Tarjan SCC).
"""

from dataclasses import dataclass
from enum import Enum
from typing import Any, Optional, Tuple


class VoicePipelineState(str, Enum):
    """Máquina de estados del pipeline local de voz (ADR-028 §1)."""

    IDLE = "IDLE"
    LISTENING = "LISTENING"
    TRANSCRIBING = "TRANSCRIBING"
    THINKING = "THINKING"
    SPEAKING = "SPEAKING"
    INTERRUPTED = "INTERRUPTED"
    BLOCKED = "BLOCKED"


class VoiceAvailabilityStatus(str, Enum):
    """Semántica auditable PASS / FAIL / BLOCKED (ADR-028 §5)."""

    PASS = "PASS"
    FAIL = "FAIL"
    BLOCKED = "BLOCKED"


@dataclass(frozen=True)
class PCMFrame:
    """Frame PCM crudo en RAM volátil (16 kHz mono 16-bit por defecto; jamás persistido en disco)."""

    samples_bytes: bytes
    sample_rate_hz: int = 16_000
    channels: int = 1
    sample_width_bytes: int = 2
    timestamp_ms: float = 0.0
    wake_hint: Optional[str] = None
    transcript_hint: Optional[str] = None


@dataclass(frozen=True)
class VoiceAvailabilityReport:
    """Resultado auditable de inspección de disponibilidad real de binarios/pesos/dispositivo local."""

    status: VoiceAvailabilityStatus
    provider_name: str
    capability: str
    reason_code: str
    detail: str
    binary_found: bool = False
    model_found: bool = False


@dataclass(frozen=True)
class TranscriptionResult:
    """Resultado inmutable de transcripción STT local offline."""

    text: str
    language: str
    confidence: float
    latency_ms: float
    provider_name: str
    routed_local: bool = True


@dataclass(frozen=True)
class SynthesizedAudioChunk:
    """Segmento de audio PCM sintetizado incrementalmente por cláusula."""

    clause_index: int
    clause_text: str
    pcm_bytes: bytes
    sample_rate_hz: int
    latency_ms: float
    provider_name: str


@dataclass(frozen=True)
class VoiceGatewayRequest:
    """Solicitud inmutable compatible estructuralmente con IntelligenceGateway.stream_chat() (0 ciclos DAG)."""

    workspace_id: str
    user_id: str
    messages: Tuple[Any, ...]
    privacy_scope: str = "LOCAL_ONLY"
    model: Optional[str] = None
    temperature: float = 0.2
    max_tokens: Optional[int] = None
    offline_mode: bool = True
    prefer_local: bool = True
    route_name: Optional[str] = "FAST_DIRECT"
    use_rag: bool = False
    rag_top_k: int = 4
    rag_query: Optional[str] = None


@dataclass(frozen=True)
class VoiceTurnTelemetry:
    """Telemetría completa inmutable de un turno de voz extremo a extremo (ADR-028 §3)."""

    turn_id: str
    workspace_id: str
    user_id: str
    final_state: VoicePipelineState
    availability_status: VoiceAvailabilityStatus
    wake_word_detected: bool
    interrupted_by_barge_in: bool
    routed_local: bool
    privacy_scope: str
    route_name: str
    transcript: str
    response_text: str
    clauses_synthesized: int
    pcm_bytes_emitted: int
    wake_to_listen_ms: float
    vad_endpoint_ms: float
    stt_latency_ms: float
    llm_ttft_ms: float
    tts_first_audio_ms: float
    voice_e2e_first_audio_ms: float
    barge_in_stop_ms: float
    reason_code: str = "OK"


@dataclass(frozen=True)
class VoiceStatusSnapshot:
    """Instantánea inmutable de estado del subsistema local de voz."""

    state: VoicePipelineState
    availability: VoiceAvailabilityStatus
    stt_report: VoiceAvailabilityReport
    tts_report: VoiceAvailabilityReport
    active_turn_id: Optional[str]
    active_turns_count: int
    local_only_guard_active: bool
    volatile_ram_buffer_bytes: int
    captured_at: float
