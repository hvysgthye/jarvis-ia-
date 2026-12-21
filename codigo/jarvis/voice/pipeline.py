"""
Pipeline Local de Voz Continua Offline (`LocalVoicePipeline`) (Fase 14.1 — ADR-028 / G17).

Flujo extremo a extremo 100% local:
  RAM RingBuffer (0 disco) -> LocalWakeWordDetector + LocalVADProcessor -> LocalSTTProvider
  -> IntelligenceGateway.stream_chat() (ADR-024) -> segmentación incremental por cláusulas
  -> LocalTTSProvider -> cancelación determinista por barge-in (0 hilos/sockets huérfanos).

Garantías:
- 0 archivos PCM escritos en disco (búfer circular volátil sobreescrito con ceros al cerrar turno).
- Guardia fail-closed `LOCAL_ONLY`: 0 bytes de audio o transcripción enviados a red externa.
- Semántica auditable `PASS` / `FAIL` / `BLOCKED` sin maquillar ausencia de binarios/pesos.
"""

from collections import deque
import math
import re
import struct
import threading
import time
from typing import Any, Callable, Deque, Dict, List, Optional, Sequence, Tuple
import unicodedata
import uuid

from jarvis.adapters.openai_compatible import ChatCompletionMessage

from .contracts import (
    PCMFrame,
    SynthesizedAudioChunk,
    TranscriptionResult,
    VoiceAvailabilityStatus,
    VoiceGatewayRequest,
    VoicePipelineState,
    VoiceStatusSnapshot,
    VoiceTurnTelemetry,
)
from .exceptions import VoicePrivacyViolationError, VoiceUnavailableError
from .providers import LocalSTTProvider, LocalTTSProvider, LoopbackPCMTestingVoiceProvider
import logging

_logger = logging.getLogger(__name__)

_CLAUSE_SPLIT_RE = re.compile(r"([.!?;:\n]+(?:\s+|$))")
_VALID_SCOPES = frozenset({"LOCAL_ONLY", "PRIVATE", "WORKSPACE"})


class VolatilePCMRingBuffer:
    """Búfer circular acotado exclusivamente en RAM volátil con borrado seguro al cierre de turno."""

    def __init__(self, *, max_bytes: int = 512 * 1024) -> None:
        self._max_bytes = max(4096, int(max_bytes))
        self._lock = threading.RLock()
        self._chunks: Deque[bytearray] = deque()
        self._total_bytes: int = 0

    @property
    def total_bytes(self) -> int:
        with self._lock:
            return self._total_bytes

    def push(self, pcm_bytes: bytes) -> None:
        if not pcm_bytes:
            return
        buf = bytearray(pcm_bytes)
        with self._lock:
            self._chunks.append(buf)
            self._total_bytes += len(buf)
            while self._total_bytes > self._max_bytes and self._chunks:
                dropped = self._chunks.popleft()
                self._total_bytes -= len(dropped)
                for i in range(len(dropped)):
                    dropped[i] = 0

    def wipe(self) -> None:
        """Sobreescribe todos los buffers PCM en RAM con ceros y libera referencias."""
        with self._lock:
            while self._chunks:
                buf = self._chunks.popleft()
                for i in range(len(buf)):
                    buf[i] = 0
            self._total_bytes = 0


def compute_pcm16_rms(pcm_bytes: bytes) -> float:
    """Calcula la energía RMS normalizada [0.0, 1.0] de un frame PCM 16-bit LE en RAM."""
    if not pcm_bytes or len(pcm_bytes) < 2:
        return 0.0
    n_samples = len(pcm_bytes) // 2
    samples = struct.unpack(f"<{n_samples}h", pcm_bytes[: n_samples * 2])
    mean_sq = sum(s * s for s in samples) / float(n_samples)
    return min(1.0, math.sqrt(mean_sq) / 32768.0)


def _normalize_wake_text(text: str) -> str:
    """Normaliza texto en minúsculas sin tildes ni puntuación para emparejamiento léxico KWS."""
    nfkd = unicodedata.normalize("NFKD", (text or "").strip().lower())
    stripped = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9\s]+", " ", stripped).strip()


class LocalWakeWordDetector:
    """
    Detector local offline de palabra de activación (KWS) sobre RAM volátil (0 red, 0 disco).

    Prioriza detección real:
    1. Modelo acústico `openwakeword` (si se provee `openwakeword_model`).
    2. Verificación léxica sobre micro-STT local real (`stt_probe`).
    3. `wake_hint` restringido exclusivamente a pruebas loopback (`allow_wake_hint=True`).
    """

    def __init__(
        self,
        *,
        wake_word: str = "jarvis",
        energy_threshold: float = 0.05,
        allow_wake_hint: Optional[bool] = None,
        stt_probe: Optional[Callable[[Sequence[PCMFrame]], TranscriptionResult]] = None,
        openwakeword_model: Any = None,
        openwakeword_threshold: float = 0.5,
    ) -> None:
        self.wake_word = _normalize_wake_text(wake_word or "jarvis") or "jarvis"
        self.energy_threshold = float(energy_threshold)
        self._stt_probe = stt_probe
        self._openwakeword_model = openwakeword_model
        self._openwakeword_threshold = float(openwakeword_threshold)
        if allow_wake_hint is None:
            self.allow_wake_hint = (stt_probe is None and openwakeword_model is None)
        else:
            self.allow_wake_hint = bool(allow_wake_hint)
        self._word_re = re.compile(rf"\b{re.escape(self.wake_word)}\b")

    def detect(self, frames: Sequence[PCMFrame]) -> Tuple[bool, float]:
        t0 = time.perf_counter()
        active_frames = [
            frame for frame in frames if compute_pcm16_rms(frame.samples_bytes) >= self.energy_threshold
        ]
        if not active_frames:
            return False, round((time.perf_counter() - t0) * 1000.0, 4)

        # 1. Ruta acústica real (openwakeword / scorer PCM en RAM)
        if self._openwakeword_model is not None:
            raw_pcm = b"".join(f.samples_bytes for f in active_frames if f.samples_bytes)
            usable = (len(raw_pcm) // 2) * 2
            if usable >= 2:
                samples = struct.unpack(f"<{usable // 2}h", raw_pcm[:usable])
                preds = self._openwakeword_model.predict(samples)
                if isinstance(preds, dict):
                    for key, score in preds.items():
                        key_norm = _normalize_wake_text(str(key))
                        if (
                            self.wake_word in key_norm or key_norm == self.wake_word
                        ) and float(score) >= self._openwakeword_threshold:
                            return True, round((time.perf_counter() - t0) * 1000.0, 4)

        # 2. Ruta léxica real vía proveedor STT local sobre frames con energía vocal
        if self._stt_probe is not None:
            try:
                res = self._stt_probe(active_frames)
            except Exception:  # noqa: BLE001
                res = None
            if res is not None:
                norm_text = _normalize_wake_text(getattr(res, "text", ""))
                if norm_text and self._word_re.search(norm_text):
                    return True, round((time.perf_counter() - t0) * 1000.0, 4)

        # 3. Ruta sintética `wake_hint`: estrictamente restringida a LoopbackPCMTestingVoiceProvider / tests
        if self.allow_wake_hint:
            for frame in active_frames:
                hint = _normalize_wake_text(frame.wake_hint or "")
                if hint == self.wake_word:
                    return True, round((time.perf_counter() - t0) * 1000.0, 4)

        return False, round((time.perf_counter() - t0) * 1000.0, 4)


class LocalVADProcessor:
    """Detector local de actividad vocal (VAD) con endpointing y detección de barge-in en RAM."""

    def __init__(self, *, speech_rms_threshold: float = 0.04, min_speech_frames: int = 1) -> None:
        self.speech_rms_threshold = float(speech_rms_threshold)
        self.min_speech_frames = max(1, int(min_speech_frames))

    def detect_speech_segments(self, frames: Sequence[PCMFrame]) -> Tuple[Tuple[PCMFrame, ...], float]:
        t0 = time.perf_counter()
        active: List[PCMFrame] = []
        for frame in frames:
            if compute_pcm16_rms(frame.samples_bytes) >= self.speech_rms_threshold:
                active.append(frame)
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 4)
        if len(active) < self.min_speech_frames:
            return (), elapsed_ms
        return tuple(active), elapsed_ms

    def is_user_barge_in(self, frame: PCMFrame) -> bool:
        return compute_pcm16_rms(frame.samples_bytes) >= self.speech_rms_threshold


def split_incremental_clauses(buffer: str, *, max_clause_chars: int = 72) -> Tuple[List[str], str]:
    """Segmenta texto acumulado de SSE en cláusulas completas para TTS de baja latencia."""
    if not buffer:
        return [], ""
    parts = _CLAUSE_SPLIT_RE.split(buffer)
    clauses: List[str] = []
    i = 0
    while i + 1 < len(parts):
        seg = (parts[i] + parts[i + 1]).strip()
        if seg:
            clauses.append(seg)
        i += 2
    remainder = parts[-1] if len(parts) % 2 == 1 else ""
    if len(remainder) >= max_clause_chars and " " in remainder:
        cut = remainder.rfind(" ", 0, max_clause_chars)
        if cut > 0:
            clauses.append(remainder[:cut].strip())
            remainder = remainder[cut:].lstrip()
    return clauses, remainder


class LocalVoicePipeline:
    """Motor soberano del Pipeline Local de Voz Continua Offline (ADR-028 / G17)."""

    def __init__(
        self,
        *,
        stt_provider: LocalSTTProvider,
        tts_provider: LocalTTSProvider,
        wake_detector: Optional[LocalWakeWordDetector] = None,
        vad_processor: Optional[LocalVADProcessor] = None,
        ring_buffer_max_bytes: int = 512 * 1024,
    ) -> None:
        self.stt_provider = stt_provider
        self.tts_provider = tts_provider
        if wake_detector is not None:
            self.wake_detector = wake_detector
        elif isinstance(stt_provider, LoopbackPCMTestingVoiceProvider):
            self.wake_detector = LocalWakeWordDetector(allow_wake_hint=True)
        else:
            self.wake_detector = LocalWakeWordDetector(
                allow_wake_hint=False,
                stt_probe=stt_provider.transcribe,
            )
        self.vad_processor = vad_processor or LocalVADProcessor()
        self._ring_buffer = VolatilePCMRingBuffer(max_bytes=ring_buffer_max_bytes)

        self._lock = threading.RLock()
        self._state = VoicePipelineState.IDLE
        self._active_turn_id: Optional[str] = None
        self._active_cancels: Dict[str, Tuple[str, str, threading.Event, List[Any]]] = {}
        self._last_turn_audio: Dict[str, Tuple[bytes, int]] = {}

    def pop_turn_wav_bytes(self, turn_id: str) -> Optional[bytes]:
        """Recupera y elimina de RAM el audio WAV sintetizado para un turno reciente."""
        with self._lock:
            entry = self._last_turn_audio.pop(turn_id, None)
        if not entry:
            return None
        pcm_bytes, rate = entry
        if not pcm_bytes:
            return None
        from .providers import pcm16_to_wav_bytes

        return pcm16_to_wav_bytes(pcm_bytes, sample_rate_hz=rate)

    @property
    def state(self) -> VoicePipelineState:
        with self._lock:
            return self._state

    @property
    def active_turns_count(self) -> int:
        with self._lock:
            return len(self._active_cancels)

    def _set_state(self, new_state: VoicePipelineState) -> None:
        with self._lock:
            self._state = new_state

    def status(
        self,
        *,
        workspace_id: Optional[str] = None,
        user_id: Optional[str] = None,
    ) -> VoiceStatusSnapshot:
        """Retorna instantánea inmutable de disponibilidad real (PASS/BLOCKED) y estado del pipeline."""
        stt_rep = self.stt_provider.check_availability()
        tts_rep = self.tts_provider.check_availability()
        if stt_rep.status == VoiceAvailabilityStatus.PASS and tts_rep.status == VoiceAvailabilityStatus.PASS:
            overall = VoiceAvailabilityStatus.PASS
        elif stt_rep.status == VoiceAvailabilityStatus.FAIL or tts_rep.status == VoiceAvailabilityStatus.FAIL:
            overall = VoiceAvailabilityStatus.FAIL
        else:
            overall = VoiceAvailabilityStatus.BLOCKED

        with self._lock:
            scoped = workspace_id is not None or user_id is not None
            if scoped:
                matching_ids = [
                    tid
                    for tid, (ws, uid, _evt, _iters) in self._active_cancels.items()
                    if (workspace_id is None or ws == workspace_id)
                    and (user_id is None or uid == user_id)
                ]
                active_turn_id = matching_ids[-1] if matching_ids else None
                active_count = len(matching_ids)
                if overall != VoiceAvailabilityStatus.PASS:
                    cur_state = VoicePipelineState.BLOCKED
                elif active_count == 0 and self._state not in (VoicePipelineState.IDLE, VoicePipelineState.BLOCKED):
                    cur_state = VoicePipelineState.IDLE
                else:
                    cur_state = self._state
                ram_bytes = self._ring_buffer.total_bytes if active_count > 0 else 0
            else:
                active_turn_id = self._active_turn_id
                active_count = len(self._active_cancels)
                cur_state = self._state if overall == VoiceAvailabilityStatus.PASS else VoicePipelineState.BLOCKED
                ram_bytes = self._ring_buffer.total_bytes

            return VoiceStatusSnapshot(
                state=cur_state,
                availability=overall,
                stt_report=stt_rep,
                tts_report=tts_rep,
                active_turn_id=active_turn_id,
                active_turns_count=active_count,
                local_only_guard_active=True,
                volatile_ram_buffer_bytes=ram_bytes,
                captured_at=time.time(),
            )

    def _enforce_local_only_guard(
        self,
        *,
        privacy_scope: str,
        offline_mode: bool,
        gateway: Any,
    ) -> str:
        scope = (privacy_scope or "LOCAL_ONLY").strip().upper()
        if scope not in _VALID_SCOPES:
            raise VoicePrivacyViolationError(f"privacy_scope inválido en pipeline de voz: {privacy_scope!r}")

        must_stay_local = (scope == "LOCAL_ONLY") or bool(offline_mode)
        if must_stay_local:
            if getattr(self.stt_provider, "is_remote", False):
                raise VoicePrivacyViolationError(
                    "Bloqueo fail-closed ADR-028: proveedor STT remoto prohibido bajo LOCAL_ONLY/offline."
                )
            if getattr(self.tts_provider, "is_remote", False):
                raise VoicePrivacyViolationError(
                    "Bloqueo fail-closed ADR-028: proveedor TTS remoto prohibido bajo LOCAL_ONLY/offline."
                )
            if gateway is not None and hasattr(gateway, "health"):
                health = gateway.health()
                if not getattr(health, "local_provider_loopback_valid", False):
                    raise VoicePrivacyViolationError(
                        "Bloqueo fail-closed ADR-028/ADR-022: IntelligenceGateway sin proveedor loopback válido para LOCAL_ONLY."
                    )
        return scope

    def trigger_barge_in(
        self,
        turn_id: Optional[str] = None,
        *,
        workspace_id: Optional[str] = None,
        user_id: Optional[str] = None,
    ) -> Tuple[int, float]:
        """
        Dispara cancelación determinista por *barge-in*: detiene TTS en curso y aborta
        el stream SSE del IntelligenceGateway sin dejar hilos ni sockets huérfanos.
        Acotado a `(workspace_id, user_id)` cuando se suministran.
        """
        t0 = time.perf_counter()
        with self._lock:
            targets: List[Tuple[threading.Event, List[Any]]] = []
            if turn_id is not None:
                entry = self._active_cancels.get(turn_id)
                if entry is not None:
                    ws, uid, cancel_evt, iter_holder = entry
                    if (workspace_id is None or ws == workspace_id) and (user_id is None or uid == user_id):
                        targets.append((cancel_evt, iter_holder))
            else:
                for ws, uid, cancel_evt, iter_holder in self._active_cancels.values():
                    if (workspace_id is None or ws == workspace_id) and (user_id is None or uid == user_id):
                        targets.append((cancel_evt, iter_holder))

        cancelled = 0
        for cancel_evt, iter_holder in targets:
            cancel_evt.set()
            cancelled += 1
            for it in list(iter_holder):
                close_fn = getattr(it, "close", None)
                if callable(close_fn):
                    try:
                        close_fn()
                    except Exception as _exc:  # noqa: BLE001
                        _logger.debug("Suppressed non-fatal exception: %s", _exc)

        if cancelled > 0:
            self._set_state(VoicePipelineState.INTERRUPTED)

        stop_ms = round((time.perf_counter() - t0) * 1000.0, 4)
        return cancelled, stop_ms

    def run_turn(
        self,
        *,
        workspace_id: str,
        user_id: str,
        pcm_frames: Sequence[PCMFrame],
        gateway: Any,
        privacy_scope: str = "LOCAL_ONLY",
        route_name: str = "FAST_DIRECT",
        offline_mode: bool = True,
        require_wake_word: bool = True,
        push_to_talk: bool = False,
        language: str = "es",
        barge_in_event: Optional[threading.Event] = None,
        on_audio_chunk: Optional[Callable[[SynthesizedAudioChunk], None]] = None,
    ) -> VoiceTurnTelemetry:
        """Ejecuta un turno completo de voz offline con streaming SSE, TTS incremental y barge-in."""
        turn_id = f"vturn_{uuid.uuid4().hex[:12]}"
        scope = self._enforce_local_only_guard(
            privacy_scope=privacy_scope,
            offline_mode=offline_mode,
            gateway=gateway,
        )

        # 1. Validación real de disponibilidad STT y TTS (semántica BLOCKED sin maquillaje)
        stt_rep = self.stt_provider.check_availability()
        if stt_rep.status != VoiceAvailabilityStatus.PASS:
            self._set_state(VoicePipelineState.BLOCKED)
            raise VoiceUnavailableError(stt_rep.detail, reason_code=stt_rep.reason_code)

        tts_rep = self.tts_provider.check_availability()
        if tts_rep.status != VoiceAvailabilityStatus.PASS:
            self._set_state(VoicePipelineState.BLOCKED)
            raise VoiceUnavailableError(tts_rep.detail, reason_code=tts_rep.reason_code)

        cancel_evt = barge_in_event or threading.Event()
        iter_holder: List[Any] = []
        with self._lock:
            self._active_turn_id = turn_id
            self._active_cancels[turn_id] = (workspace_id, user_id, cancel_evt, iter_holder)

        wake_detected = False
        wake_to_listen_ms = 0.0
        vad_endpoint_ms = 0.0
        stt_latency_ms = 0.0
        llm_ttft_ms = 0.0
        tts_first_audio_ms = 0.0
        voice_e2e_first_audio_ms = 0.0
        barge_in_stop_ms = 0.0
        interrupted = False
        transcript = ""
        response_parts: List[str] = []
        clauses_synthesized = 0
        pcm_bytes_emitted = 0

        try:
            # 2. Almacenar frames únicamente en RAM volátil
            for frame in pcm_frames:
                self._ring_buffer.push(frame.samples_bytes)

            # 3. Wake-Word o Push-to-Talk -> LISTENING
            if push_to_talk:
                wake_detected = True
                self._set_state(VoicePipelineState.LISTENING)
            elif require_wake_word:
                wake_detected, wake_to_listen_ms = self.wake_detector.detect(pcm_frames)
                if not wake_detected:
                    self._set_state(VoicePipelineState.IDLE)
                    return VoiceTurnTelemetry(
                        turn_id=turn_id,
                        workspace_id=workspace_id,
                        user_id=user_id,
                        final_state=VoicePipelineState.IDLE,
                        availability_status=VoiceAvailabilityStatus.PASS,
                        wake_word_detected=False,
                        interrupted_by_barge_in=False,
                        routed_local=True,
                        privacy_scope=scope,
                        route_name=route_name,
                        transcript="",
                        response_text="",
                        clauses_synthesized=0,
                        pcm_bytes_emitted=0,
                        wake_to_listen_ms=wake_to_listen_ms,
                        vad_endpoint_ms=0.0,
                        stt_latency_ms=0.0,
                        llm_ttft_ms=0.0,
                        tts_first_audio_ms=0.0,
                        voice_e2e_first_audio_ms=0.0,
                        barge_in_stop_ms=0.0,
                        reason_code="NO_WAKE_WORD",
                    )
                self._set_state(VoicePipelineState.LISTENING)
            else:
                wake_detected = True
                self._set_state(VoicePipelineState.LISTENING)

            # 4. VAD local -> TRANSCRIBING
            speech_frames, vad_endpoint_ms = self.vad_processor.detect_speech_segments(pcm_frames)
            t_user_speech_end = time.perf_counter()
            self._set_state(VoicePipelineState.TRANSCRIBING)
            stt_res = self.stt_provider.transcribe(speech_frames or pcm_frames, language=language)
            transcript = stt_res.text.strip()
            stt_latency_ms = stt_res.latency_ms

            if not transcript:
                self._set_state(VoicePipelineState.IDLE)
                return VoiceTurnTelemetry(
                    turn_id=turn_id,
                    workspace_id=workspace_id,
                    user_id=user_id,
                    final_state=VoicePipelineState.IDLE,
                    availability_status=VoiceAvailabilityStatus.PASS,
                    wake_word_detected=wake_detected,
                    interrupted_by_barge_in=False,
                    routed_local=True,
                    privacy_scope=scope,
                    route_name=route_name,
                    transcript="",
                    response_text="",
                    clauses_synthesized=0,
                    pcm_bytes_emitted=0,
                    wake_to_listen_ms=wake_to_listen_ms,
                    vad_endpoint_ms=vad_endpoint_ms,
                    stt_latency_ms=stt_latency_ms,
                    llm_ttft_ms=0.0,
                    tts_first_audio_ms=0.0,
                    voice_e2e_first_audio_ms=0.0,
                    barge_in_stop_ms=0.0,
                    reason_code="EMPTY_TRANSCRIPT",
                )

            # 5. Streaming SSE desde IntelligenceGateway (ADR-024) + TTS incremental por cláusulas
            self._set_state(VoicePipelineState.THINKING)
            gw_req = VoiceGatewayRequest(
                workspace_id=workspace_id,
                user_id=user_id,
                messages=(ChatCompletionMessage(role="user", content=transcript),),
                privacy_scope=scope,
                offline_mode=(scope == "LOCAL_ONLY") or bool(offline_mode),
                prefer_local=True,
                route_name=route_name,
            )

            event_iter = gateway.stream_chat(gw_req, cancel_event=cancel_evt)
            iter_holder.append(event_iter)

            clause_buffer = ""
            first_token_perf: Optional[float] = None
            first_audio_emitted = False
            turn_pcm_chunks: List[bytes] = []
            turn_pcm_rate = 16_000

            def _emit_clause(clause_txt: str) -> None:
                nonlocal clauses_synthesized, pcm_bytes_emitted, first_audio_emitted
                nonlocal tts_first_audio_ms, voice_e2e_first_audio_ms, interrupted, barge_in_stop_ms, turn_pcm_rate
                if cancel_evt.is_set():
                    interrupted = True
                    return
                chunk = self.tts_provider.synthesize_clause(
                    clause_txt,
                    clause_index=clauses_synthesized,
                    cancel_event=cancel_evt,
                )
                if cancel_evt.is_set() or not chunk.pcm_bytes:
                    interrupted = True
                    return
                now_audio = time.perf_counter()
                if not first_audio_emitted:
                    first_audio_emitted = True
                    self._set_state(VoicePipelineState.SPEAKING)
                    if first_token_perf is not None:
                        tts_first_audio_ms = round((now_audio - first_token_perf) * 1000.0, 4)
                    else:
                        tts_first_audio_ms = chunk.latency_ms
                    voice_e2e_first_audio_ms = round((now_audio - t_user_speech_end) * 1000.0, 4)
                clauses_synthesized += 1
                pcm_bytes_emitted += len(chunk.pcm_bytes)
                turn_pcm_chunks.append(chunk.pcm_bytes)
                turn_pcm_rate = int(chunk.sample_rate_hz or 16_000)
                if on_audio_chunk is not None:
                    on_audio_chunk(chunk)

            for evt in event_iter:
                if cancel_evt.is_set():
                    t_b0 = time.perf_counter()
                    interrupted = True
                    close_fn = getattr(event_iter, "close", None)
                    if callable(close_fn):
                        close_fn()
                    barge_in_stop_ms = round((time.perf_counter() - t_b0) * 1000.0, 4)
                    break

                ev_type = getattr(evt, "event", "")
                ev_data = getattr(evt, "data", {}) or {}

                if ev_type == "delta":
                    piece = str(ev_data.get("text", ""))
                    if first_token_perf is None:
                        first_token_perf = time.perf_counter()
                        llm_ttft_ms = float(ev_data.get("ttft_ms", 0.0) or 0.0)
                    response_parts.append(piece)
                    clause_buffer += piece
                    ready_clauses, clause_buffer = split_incremental_clauses(clause_buffer)
                    for c_txt in ready_clauses:
                        _emit_clause(c_txt)
                        if interrupted or cancel_evt.is_set():
                            t_b0 = time.perf_counter()
                            interrupted = True
                            close_fn = getattr(event_iter, "close", None)
                            if callable(close_fn):
                                close_fn()
                            barge_in_stop_ms = round((time.perf_counter() - t_b0) * 1000.0, 4)
                            break
                    if interrupted:
                        break

                elif ev_type == "done":
                    if clause_buffer.strip() and not cancel_evt.is_set():
                        _emit_clause(clause_buffer.strip())
                        clause_buffer = ""

            if not interrupted and clause_buffer.strip() and not cancel_evt.is_set():
                _emit_clause(clause_buffer.strip())

            final_state = VoicePipelineState.INTERRUPTED if interrupted else VoicePipelineState.IDLE
            self._set_state(final_state)
            if turn_pcm_chunks and not interrupted:
                with self._lock:
                    if len(self._last_turn_audio) >= 16:
                        oldest = next(iter(self._last_turn_audio))
                        self._last_turn_audio.pop(oldest, None)
                    self._last_turn_audio[turn_id] = (b"".join(turn_pcm_chunks), turn_pcm_rate)
            return VoiceTurnTelemetry(
                turn_id=turn_id,
                workspace_id=workspace_id,
                user_id=user_id,
                final_state=final_state,
                availability_status=VoiceAvailabilityStatus.PASS,
                wake_word_detected=wake_detected,
                interrupted_by_barge_in=interrupted,
                routed_local=True,
                privacy_scope=scope,
                route_name=route_name,
                transcript=transcript,
                response_text="".join(response_parts),
                clauses_synthesized=clauses_synthesized,
                pcm_bytes_emitted=pcm_bytes_emitted,
                wake_to_listen_ms=wake_to_listen_ms,
                vad_endpoint_ms=vad_endpoint_ms,
                stt_latency_ms=stt_latency_ms,
                llm_ttft_ms=llm_ttft_ms,
                tts_first_audio_ms=tts_first_audio_ms,
                voice_e2e_first_audio_ms=voice_e2e_first_audio_ms,
                barge_in_stop_ms=barge_in_stop_ms,
                reason_code="INTERRUPTED_BY_BARGE_IN" if interrupted else "OK",
            )
        finally:
            cancel_evt.set()
            for it in iter_holder:
                close_fn = getattr(it, "close", None)
                if callable(close_fn):
                    try:
                        close_fn()
                    except Exception as _exc:  # noqa: BLE001
                        _logger.debug("Suppressed non-fatal exception: %s", _exc)
            self._ring_buffer.wipe()
            with self._lock:
                self._active_cancels.pop(turn_id, None)
                if self._active_turn_id == turn_id:
                    self._active_turn_id = None
                if self._state not in (VoicePipelineState.BLOCKED, VoicePipelineState.INTERRUPTED):
                    self._state = VoicePipelineState.IDLE
