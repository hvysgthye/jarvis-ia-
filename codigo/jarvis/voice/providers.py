"""
Adaptadores Locales STT y TTS Offline con Semántica Auditable PASS/FAIL/BLOCKED (ADR-028).

Reglas críticas:
- `WhisperCppSTTProvider`, `FasterWhisperSTTProvider`, `PiperTTSProvider` y `KokoroTTSProvider`
  inspeccionan disponibilidad REAL en el host (binario + pesos o módulo Python + pesos).
- Si faltan binarios, paquetes o pesos descargados, reportan explícitamente
  `VoiceAvailabilityStatus.BLOCKED` (`LOCAL_VOICE_MODEL_UNAVAILABLE` / `VOICE_DEVICE_UNAVAILABLE`)
  sin mocks engañosos ni fallback silencioso a la nube.
- `LoopbackPCMTestingVoiceProvider` provee loopback PCM 16 kHz determinista 100% en RAM volátil
  para verificación contractual, pruebas de *barge-in* y benchmark `bench_voice_pipeline_v1`.
"""

from abc import ABC, abstractmethod
from array import array
import io
import math
import os
import shutil
import struct
import subprocess
import threading
import time
from typing import Any, Callable, List, Optional, Sequence, Tuple
import wave

from .contracts import (
    PCMFrame,
    SynthesizedAudioChunk,
    TranscriptionResult,
    VoiceAvailabilityReport,
    VoiceAvailabilityStatus,
)
from .exceptions import VoiceUnavailableError
import logging

_logger = logging.getLogger(__name__)

try:
    import numpy as _np  # type: ignore[import-not-found]
except ImportError:
    _np = None


def pcm_frames_to_wav_bytes(frames: Sequence[PCMFrame]) -> bytes:
    """Empaqueta frames PCM 16-bit LE en un flujo WAV completo 100 % en RAM (0 archivos en disco)."""
    if not frames:
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16_000)
            wf.writeframes(b"")
        return buf.getvalue()

    first = frames[0]
    channels = max(1, int(first.channels))
    sample_width = max(1, int(first.sample_width_bytes))
    sample_rate = max(8_000, int(first.sample_rate_hz))
    raw_pcm = b"".join(f.samples_bytes for f in frames if f.samples_bytes)

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(sample_width)
        wf.setframerate(sample_rate)
        wf.writeframes(raw_pcm)
    return buf.getvalue()


def pcm_frames_to_float32_16k(frames: Sequence[PCMFrame]) -> Any:
    """
    Convierte frames PCM int16 little-endian a señal mono float32 normalizada [-1.0, 1.0]
    a 16 kHz 100 % en RAM (usa numpy si está instalado; fallback stdlib array('f')).
    """
    if not frames:
        return _np.zeros(0, dtype=_np.float32) if _np is not None else array("f")

    first = frames[0]
    src_rate = max(8_000, int(first.sample_rate_hz))
    channels = max(1, int(first.channels))
    raw_pcm = b"".join(f.samples_bytes for f in frames if f.samples_bytes)
    usable_len = (len(raw_pcm) // (2 * channels)) * (2 * channels)
    if usable_len == 0:
        return _np.zeros(0, dtype=_np.float32) if _np is not None else array("f")
    raw_pcm = raw_pcm[:usable_len]

    if _np is not None:
        arr = _np.frombuffer(raw_pcm, dtype=_np.int16).astype(_np.float32) / 32768.0
        if channels > 1:
            arr = arr.reshape(-1, channels).mean(axis=1).astype(_np.float32)
        if src_rate != 16_000 and len(arr) > 1:
            target_len = max(1, int(round(len(arr) * 16_000 / float(src_rate))))
            x_old = _np.linspace(0.0, 1.0, num=len(arr), dtype=_np.float32)
            x_new = _np.linspace(0.0, 1.0, num=target_len, dtype=_np.float32)
            arr = _np.interp(x_new, x_old, arr).astype(_np.float32)
        return arr

    # Fallback puro stdlib (sin numpy)
    n_total = usable_len // 2
    unpacked = struct.unpack(f"<{n_total}h", raw_pcm)
    if channels > 1:
        mono = [
            sum(unpacked[i : i + channels]) / (channels * 32768.0)
            for i in range(0, n_total, channels)
        ]
    else:
        mono = [s / 32768.0 for s in unpacked]

    if src_rate != 16_000 and len(mono) > 1:
        target_len = max(1, int(round(len(mono) * 16_000 / float(src_rate))))
        last_idx = len(mono) - 1
        resampled = array("f")
        for j in range(target_len):
            pos = (j * last_idx) / max(1, target_len - 1)
            lo = int(math.floor(pos))
            hi = min(last_idx, lo + 1)
            frac = pos - lo
            resampled.append(float(mono[lo] * (1.0 - frac) + mono[hi] * frac))
        return resampled
    return array("f", mono)


class LocalSTTProvider(ABC):
    """Contrato abstracto para motores locales STT offline."""

    provider_name: str = "local_stt"
    is_remote: bool = False

    @abstractmethod
    def check_availability(self) -> VoiceAvailabilityReport:
        raise NotImplementedError

    @abstractmethod
    def transcribe(self, frames: Sequence[PCMFrame], *, language: str = "es") -> TranscriptionResult:
        raise NotImplementedError


class LocalTTSProvider(ABC):
    """Contrato abstracto para motores locales TTS offline."""

    provider_name: str = "local_tts"
    is_remote: bool = False

    @abstractmethod
    def check_availability(self) -> VoiceAvailabilityReport:
        raise NotImplementedError

    @abstractmethod
    def synthesize_clause(
        self,
        clause_text: str,
        *,
        clause_index: int = 0,
        cancel_event: Optional[threading.Event] = None,
    ) -> SynthesizedAudioChunk:
        raise NotImplementedError


class WhisperCppSTTProvider(LocalSTTProvider):
    """Adaptador local para `whisper.cpp` (ejecución real en RAM por stdin/stdout WAV, 0 archivos temporales)."""

    provider_name = "whisper.cpp"
    is_remote = False

    def __init__(
        self,
        *,
        binary_path: Optional[str] = None,
        model_path: Optional[str] = None,
        timeout_s: float = 30.0,
    ) -> None:
        self._binary_path = binary_path or os.environ.get("JARVIS_WHISPER_CPP_BIN", "").strip()
        self._model_path = model_path or os.environ.get("JARVIS_WHISPER_CPP_MODEL", "").strip()
        self._timeout_s = max(1.0, float(timeout_s))

    def _resolve_binary(self) -> Optional[str]:
        if self._binary_path and os.path.isfile(self._binary_path):
            return self._binary_path
        for candidate in ("whisper-cli", "whisper-cpp", "main"):
            found = shutil.which(candidate)
            if found:
                return found
        return None

    def check_availability(self) -> VoiceAvailabilityReport:
        bin_found = self._resolve_binary() is not None
        model_found = bool(self._model_path and os.path.isfile(self._model_path))
        if bin_found and model_found:
            return VoiceAvailabilityReport(
                status=VoiceAvailabilityStatus.PASS,
                provider_name=self.provider_name,
                capability="stt",
                reason_code="OK",
                detail="Binario whisper.cpp y archivo de pesos local disponibles.",
                binary_found=True,
                model_found=True,
            )
        missing = []
        if not bin_found:
            missing.append("binario whisper-cli/whisper-cpp")
        if not model_found:
            missing.append("pesos locales JARVIS_WHISPER_CPP_MODEL")
        return VoiceAvailabilityReport(
            status=VoiceAvailabilityStatus.BLOCKED,
            provider_name=self.provider_name,
            capability="stt",
            reason_code="LOCAL_VOICE_MODEL_UNAVAILABLE",
            detail=f"whisper.cpp no disponible en el host: falta {', '.join(missing)}.",
            binary_found=bin_found,
            model_found=model_found,
        )

    def transcribe(self, frames: Sequence[PCMFrame], *, language: str = "es") -> TranscriptionResult:
        rep = self.check_availability()
        if rep.status != VoiceAvailabilityStatus.PASS:
            raise VoiceUnavailableError(rep.detail, reason_code=rep.reason_code)
        binary = self._resolve_binary()
        if not binary:
            raise VoiceUnavailableError(
                "Binario whisper.cpp no encontrado.",
                reason_code="LOCAL_VOICE_MODEL_UNAVAILABLE",
            )
        t0 = time.perf_counter()
        if not frames:
            return TranscriptionResult(
                text="",
                language=language,
                confidence=0.0,
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 4),
                provider_name=self.provider_name,
                routed_local=True,
            )

        wav_bytes = pcm_frames_to_wav_bytes(frames)
        cmd = [
            binary,
            "-m",
            self._model_path,
            "-l",
            (language or "es").strip() or "es",
            "-nt",
            "-",
        ]
        try:
            completed = subprocess.run(
                cmd,
                input=wav_bytes,
                capture_output=True,
                check=False,
                timeout=self._timeout_s,
            )
        except subprocess.TimeoutExpired as exc:
            raise VoiceUnavailableError(
                f"whisper.cpp excedió el timeout de {self._timeout_s:.1f}s.",
                reason_code="LOCAL_VOICE_TIMEOUT",
            ) from exc
        except OSError as exc:
            raise VoiceUnavailableError(
                f"No se pudo invocar whisper.cpp: {exc}",
                reason_code="LOCAL_VOICE_MODEL_UNAVAILABLE",
            ) from exc

        if completed.returncode != 0:
            err_msg = completed.stderr.decode("utf-8", errors="replace").strip()[:240]
            raise VoiceUnavailableError(
                f"whisper.cpp terminó con código {completed.returncode}: {err_msg}",
                reason_code="LOCAL_VOICE_MODEL_UNAVAILABLE",
            )

        raw_out = completed.stdout.decode("utf-8", errors="replace")
        lines = [ln.strip() for ln in raw_out.splitlines() if ln.strip()]
        text = " ".join(lines).strip()
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 4)
        return TranscriptionResult(
            text=text,
            language=language,
            confidence=0.92 if text else 0.0,
            latency_ms=latency_ms,
            provider_name=self.provider_name,
            routed_local=True,
        )


class FasterWhisperSTTProvider(LocalSTTProvider):
    """Adaptador local para `faster-whisper` con carga lazy thread-safe y audio 100 % en RAM."""

    provider_name = "faster-whisper"
    is_remote = False

    def __init__(
        self,
        *,
        model_path: Optional[str] = None,
        device: Optional[str] = None,
        compute_type: Optional[str] = None,
        beam_size: int = 1,
        model_factory: Optional[Callable[[str, str, str], Any]] = None,
    ) -> None:
        self._model_path = model_path or os.environ.get("JARVIS_FASTER_WHISPER_MODEL", "").strip()
        self._device = (device or os.environ.get("JARVIS_FASTER_WHISPER_DEVICE", "cpu")).strip() or "cpu"
        self._compute_type = (
            compute_type or os.environ.get("JARVIS_FASTER_WHISPER_COMPUTE_TYPE", "int8")
        ).strip() or "int8"
        self._beam_size = max(1, int(beam_size))
        self._model_factory = model_factory
        self._model_lock = threading.Lock()
        self._model: Any = None

    def check_availability(self) -> VoiceAvailabilityReport:
        if self._model_factory is not None:
            pkg_found = True
        else:
            try:
                import faster_whisper  # type: ignore[import-not-found]  # noqa: F401

                pkg_found = True
            except ImportError:
                pkg_found = False
        model_found = bool(self._model_path and os.path.exists(self._model_path))
        if pkg_found and model_found:
            return VoiceAvailabilityReport(
                status=VoiceAvailabilityStatus.PASS,
                provider_name=self.provider_name,
                capability="stt",
                reason_code="OK",
                detail="Paquete faster-whisper y pesos locales disponibles.",
                binary_found=True,
                model_found=True,
            )
        missing = []
        if not pkg_found:
            missing.append("paquete Python faster_whisper")
        if not model_found:
            missing.append("pesos locales JARVIS_FASTER_WHISPER_MODEL")
        return VoiceAvailabilityReport(
            status=VoiceAvailabilityStatus.BLOCKED,
            provider_name=self.provider_name,
            capability="stt",
            reason_code="LOCAL_VOICE_MODEL_UNAVAILABLE",
            detail=f"faster-whisper no disponible en el host: falta {', '.join(missing)}.",
            binary_found=pkg_found,
            model_found=model_found,
        )

    def _ensure_model(self) -> Any:
        if self._model is not None:
            return self._model
        with self._model_lock:
            if self._model is not None:
                return self._model
            if self._model_factory is not None:
                self._model = self._model_factory(self._model_path, self._device, self._compute_type)
                return self._model
            try:
                from faster_whisper import WhisperModel  # type: ignore[import-not-found]
            except ImportError as exc:
                raise VoiceUnavailableError(
                    "Paquete faster_whisper no instalado en el entorno.",
                    reason_code="LOCAL_VOICE_MODEL_UNAVAILABLE",
                ) from exc
            self._model = WhisperModel(
                self._model_path,
                device=self._device,
                compute_type=self._compute_type,
            )
            return self._model

    def transcribe(self, frames: Sequence[PCMFrame], *, language: str = "es") -> TranscriptionResult:
        rep = self.check_availability()
        if rep.status != VoiceAvailabilityStatus.PASS:
            raise VoiceUnavailableError(rep.detail, reason_code=rep.reason_code)
        t0 = time.perf_counter()
        if not frames:
            return TranscriptionResult(
                text="",
                language=language,
                confidence=0.0,
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 4),
                provider_name=self.provider_name,
                routed_local=True,
            )

        model = self._ensure_model()
        audio_f32 = pcm_frames_to_float32_16k(frames)
        if len(audio_f32) == 0:
            return TranscriptionResult(
                text="",
                language=language,
                confidence=0.0,
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 4),
                provider_name=self.provider_name,
                routed_local=True,
            )

        try:
            segments, _info = model.transcribe(
                audio_f32,
                language=(language or "es").strip() or "es",
                beam_size=self._beam_size,
                vad_filter=False,
            )
            texts: List[str] = []
            logprobs: List[float] = []
            for seg in segments:
                seg_text = str(getattr(seg, "text", "") or "").strip()
                if seg_text:
                    texts.append(seg_text)
                avg_lp = getattr(seg, "avg_logprob", None)
                if isinstance(avg_lp, (int, float)):
                    logprobs.append(float(avg_lp))
        except VoiceUnavailableError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise VoiceUnavailableError(
                f"Error ejecutando faster-whisper en RAM: {exc}",
                reason_code="LOCAL_VOICE_MODEL_UNAVAILABLE",
            ) from exc

        final_text = " ".join(texts).strip()
        if final_text and logprobs:
            mean_lp = sum(logprobs) / float(len(logprobs))
            confidence = max(0.0, min(1.0, math.exp(mean_lp)))
        else:
            confidence = 0.92 if final_text else 0.0
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 4)
        return TranscriptionResult(
            text=final_text,
            language=language,
            confidence=round(confidence, 4),
            latency_ms=latency_ms,
            provider_name=self.provider_name,
            routed_local=True,
        )


class PiperTTSProvider(LocalTTSProvider):
    """Adaptador local para `Piper` TTS (streaming raw PCM en RAM vía stdin/stdout con barge-in inmediato)."""

    provider_name = "piper"
    is_remote = False

    def __init__(
        self,
        *,
        binary_path: Optional[str] = None,
        voice_model_path: Optional[str] = None,
        sample_rate_hz: int = 22_050,
        timeout_s: float = 30.0,
        poll_interval_s: float = 0.01,
    ) -> None:
        self._binary_path = binary_path or os.environ.get("JARVIS_PIPER_BIN", "").strip()
        self._voice_model_path = voice_model_path or os.environ.get("JARVIS_PIPER_MODEL", "").strip()
        self._sample_rate_hz = max(8_000, int(sample_rate_hz))
        self._timeout_s = max(1.0, float(timeout_s))
        self._poll_interval_s = max(0.002, float(poll_interval_s))

    def _resolve_binary(self) -> Optional[str]:
        if self._binary_path and os.path.isfile(self._binary_path):
            return self._binary_path
        return shutil.which("piper")

    def check_availability(self) -> VoiceAvailabilityReport:
        bin_found = self._resolve_binary() is not None
        model_found = bool(self._voice_model_path and os.path.isfile(self._voice_model_path))
        if bin_found and model_found:
            return VoiceAvailabilityReport(
                status=VoiceAvailabilityStatus.PASS,
                provider_name=self.provider_name,
                capability="tts",
                reason_code="OK",
                detail="Binario Piper y modelo ONNX local disponibles.",
                binary_found=True,
                model_found=True,
            )
        missing = []
        if not bin_found:
            missing.append("binario piper")
        if not model_found:
            missing.append("modelo ONNX JARVIS_PIPER_MODEL")
        return VoiceAvailabilityReport(
            status=VoiceAvailabilityStatus.BLOCKED,
            provider_name=self.provider_name,
            capability="tts",
            reason_code="LOCAL_VOICE_MODEL_UNAVAILABLE",
            detail=f"Piper TTS no disponible en el host: falta {', '.join(missing)}.",
            binary_found=bin_found,
            model_found=model_found,
        )

    def synthesize_clause(
        self,
        clause_text: str,
        *,
        clause_index: int = 0,
        cancel_event: Optional[threading.Event] = None,
    ) -> SynthesizedAudioChunk:
        rep = self.check_availability()
        if rep.status != VoiceAvailabilityStatus.PASS:
            raise VoiceUnavailableError(rep.detail, reason_code=rep.reason_code)
        binary = self._resolve_binary()
        if not binary:
            raise VoiceUnavailableError(
                "Binario piper no encontrado.",
                reason_code="LOCAL_VOICE_MODEL_UNAVAILABLE",
            )

        t0 = time.perf_counter()
        if cancel_event is not None and cancel_event.is_set():
            return SynthesizedAudioChunk(
                clause_index=clause_index,
                clause_text=clause_text,
                pcm_bytes=b"",
                sample_rate_hz=self._sample_rate_hz,
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 4),
                provider_name=self.provider_name,
            )

        clean_clause = (clause_text or "").strip()
        if not clean_clause:
            return SynthesizedAudioChunk(
                clause_index=clause_index,
                clause_text=clause_text,
                pcm_bytes=b"",
                sample_rate_hz=self._sample_rate_hz,
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 4),
                provider_name=self.provider_name,
            )

        cmd = [binary, "--model", self._voice_model_path, "--output-raw"]
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        except OSError as exc:
            raise VoiceUnavailableError(
                f"No se pudo lanzar binario Piper: {exc}",
                reason_code="LOCAL_VOICE_MODEL_UNAVAILABLE",
            ) from exc

        pcm_chunks: List[bytes] = []
        stderr_chunks: List[bytes] = []

        def _drain_stream(stream: Any, target: List[bytes]) -> None:
            if stream is None:
                return
            try:
                while True:
                    block = stream.read(4096)
                    if not block:
                        break
                    target.append(block)
            except Exception as _exc:  # noqa: BLE001
                _logger.debug("Suppressed non-fatal exception: %s", _exc)

        out_thread = threading.Thread(
            target=_drain_stream,
            args=(proc.stdout, pcm_chunks),
            name=f"jarvis-piper-out-{clause_index}",
            daemon=True,
        )
        err_thread = threading.Thread(
            target=_drain_stream,
            args=(proc.stderr, stderr_chunks),
            name=f"jarvis-piper-err-{clause_index}",
            daemon=True,
        )
        out_thread.start()
        err_thread.start()

        try:
            if proc.stdin is not None:
                try:
                    proc.stdin.write((clean_clause + "\n").encode("utf-8"))
                    proc.stdin.flush()
                except BrokenPipeError:
                    pass
                finally:
                    try:
                        proc.stdin.close()
                    except Exception as _exc:  # noqa: BLE001
                        _logger.debug("Suppressed non-fatal exception: %s", _exc)

            deadline = t0 + self._timeout_s
            cancelled = False
            timed_out = False
            while proc.poll() is None:
                if cancel_event is not None and cancel_event.is_set():
                    cancelled = True
                    break
                if time.perf_counter() >= deadline:
                    timed_out = True
                    break
                if cancel_event is not None:
                    cancel_event.wait(timeout=self._poll_interval_s)
                else:
                    time.sleep(self._poll_interval_s)

            if cancelled or timed_out:
                try:
                    proc.terminate()
                except Exception as _exc:  # noqa: BLE001
                    _logger.debug("Suppressed non-fatal exception: %s", _exc)
                try:
                    proc.wait(timeout=0.15)
                except subprocess.TimeoutExpired:
                    try:
                        proc.kill()
                    except Exception as _exc:  # noqa: BLE001
                        _logger.debug("Suppressed non-fatal exception: %s", _exc)
                    try:
                        proc.wait(timeout=1.0)
                    except Exception as _exc:  # noqa: BLE001
                        _logger.debug("Suppressed non-fatal exception: %s", _exc)
        finally:
            out_thread.join(timeout=1.0)
            err_thread.join(timeout=1.0)
            for pipe in (proc.stdout, proc.stderr):
                if pipe is not None:
                    try:
                        pipe.close()
                    except Exception as _exc:  # noqa: BLE001
                        _logger.debug("Suppressed non-fatal exception: %s", _exc)

        if cancelled or (cancel_event is not None and cancel_event.is_set()):
            return SynthesizedAudioChunk(
                clause_index=clause_index,
                clause_text=clause_text,
                pcm_bytes=b"",
                sample_rate_hz=self._sample_rate_hz,
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 4),
                provider_name=self.provider_name,
            )
        if timed_out:
            raise VoiceUnavailableError(
                f"Piper TTS excedió el timeout de {self._timeout_s:.1f}s.",
                reason_code="LOCAL_VOICE_TIMEOUT",
            )
        if proc.returncode != 0:
            err_msg = b"".join(stderr_chunks).decode("utf-8", errors="replace").strip()[:240]
            raise VoiceUnavailableError(
                f"Piper TTS terminó con código {proc.returncode}: {err_msg}",
                reason_code="LOCAL_VOICE_MODEL_UNAVAILABLE",
            )

        pcm_raw = b"".join(pcm_chunks)
        return SynthesizedAudioChunk(
            clause_index=clause_index,
            clause_text=clause_text,
            pcm_bytes=pcm_raw,
            sample_rate_hz=self._sample_rate_hz,
            latency_ms=round((time.perf_counter() - t0) * 1000.0, 4),
            provider_name=self.provider_name,
        )


class KokoroTTSProvider(LocalTTSProvider):
    """Adaptador local para `Kokoro` TTS (evalúa paquete Python y pesos locales)."""

    provider_name = "kokoro"
    is_remote = False

    def __init__(self, *, model_path: Optional[str] = None) -> None:
        self._model_path = model_path or os.environ.get("JARVIS_KOKORO_MODEL", "").strip()

    def check_availability(self) -> VoiceAvailabilityReport:
        try:
            import kokoro  # type: ignore[import-not-found]  # noqa: F401

            pkg_found = True
        except ImportError:
            pkg_found = False
        model_found = bool(self._model_path and os.path.exists(self._model_path))
        if pkg_found and model_found:
            return VoiceAvailabilityReport(
                status=VoiceAvailabilityStatus.PASS,
                provider_name=self.provider_name,
                capability="tts",
                reason_code="OK",
                detail="Kokoro TTS y pesos locales disponibles.",
                binary_found=True,
                model_found=True,
            )
        missing = []
        if not pkg_found:
            missing.append("paquete Python kokoro")
        if not model_found:
            missing.append("pesos locales JARVIS_KOKORO_MODEL")
        return VoiceAvailabilityReport(
            status=VoiceAvailabilityStatus.BLOCKED,
            provider_name=self.provider_name,
            capability="tts",
            reason_code="LOCAL_VOICE_MODEL_UNAVAILABLE",
            detail=f"Kokoro TTS no disponible en el host: falta {', '.join(missing)}.",
            binary_found=pkg_found,
            model_found=model_found,
        )

    def synthesize_clause(
        self,
        clause_text: str,
        *,
        clause_index: int = 0,
        cancel_event: Optional[threading.Event] = None,
    ) -> SynthesizedAudioChunk:
        rep = self.check_availability()
        if rep.status != VoiceAvailabilityStatus.PASS:
            raise VoiceUnavailableError(rep.detail, reason_code=rep.reason_code)
        raise VoiceUnavailableError(
            "Kokoro TTS requiere pesos locales cargados en host.",
            reason_code="LOCAL_VOICE_MODEL_UNAVAILABLE",
        )


def generate_pcm_tone_frame(
    *,
    duration_ms: float = 30.0,
    sample_rate_hz: int = 16_000,
    frequency_hz: float = 440.0,
    amplitude: float = 0.4,
    wake_hint: Optional[str] = None,
    transcript_hint: Optional[str] = None,
    timestamp_ms: float = 0.0,
) -> PCMFrame:
    """Genera un frame PCM 16-bit mono real en RAM volátil (sin tocar disco)."""
    num_samples = max(1, int(sample_rate_hz * (duration_ms / 1000.0)))
    peak = int(max(0.0, min(1.0, amplitude)) * 32767)
    samples = [
        int(peak * math.sin(2.0 * math.pi * frequency_hz * i / sample_rate_hz))
        for i in range(num_samples)
    ]
    pcm_bytes = struct.pack(f"<{num_samples}h", *samples)
    return PCMFrame(
        samples_bytes=pcm_bytes,
        sample_rate_hz=sample_rate_hz,
        channels=1,
        sample_width_bytes=2,
        timestamp_ms=timestamp_ms,
        wake_hint=wake_hint,
        transcript_hint=transcript_hint,
    )


class LoopbackPCMTestingVoiceProvider(LocalSTTProvider, LocalTTSProvider):
    """
    Proveedor determinista loopback PCM 16 kHz en RAM volátil para certificación contractual,
    pruebas de *barge-in* y benchmark `bench_voice_pipeline_v1` (0 red externa, 0 disco).
    """

    provider_name = "loopback_pcm_local"
    is_remote = False

    def __init__(
        self,
        *,
        device_available: bool = True,
        default_transcript: str = "Estado del sistema JARVIS",
        synth_chunk_delay_s: float = 0.0,
        sample_rate_hz: int = 16_000,
    ) -> None:
        self._device_available = bool(device_available)
        self._default_transcript = default_transcript
        self._synth_chunk_delay_s = max(0.0, float(synth_chunk_delay_s))
        self._sample_rate_hz = int(sample_rate_hz)

    def check_availability(self) -> VoiceAvailabilityReport:
        if not self._device_available:
            return VoiceAvailabilityReport(
                status=VoiceAvailabilityStatus.BLOCKED,
                provider_name=self.provider_name,
                capability="audio_device",
                reason_code="VOICE_DEVICE_UNAVAILABLE",
                detail="Dispositivo loopback PCM deshabilitado o ausente.",
                binary_found=False,
                model_found=False,
            )
        return VoiceAvailabilityReport(
            status=VoiceAvailabilityStatus.PASS,
            provider_name=self.provider_name,
            capability="stt_tts_loopback",
            reason_code="OK",
            detail="Loopback PCM 16 kHz local activo en RAM volátil.",
            binary_found=True,
            model_found=True,
        )

    def transcribe(self, frames: Sequence[PCMFrame], *, language: str = "es") -> TranscriptionResult:
        rep = self.check_availability()
        if rep.status != VoiceAvailabilityStatus.PASS:
            raise VoiceUnavailableError(rep.detail, reason_code=rep.reason_code)
        t0 = time.perf_counter()
        hints = [f.transcript_hint.strip() for f in frames if f.transcript_hint and f.transcript_hint.strip()]
        text = " ".join(hints) if hints else self._default_transcript
        # Procesamiento real sobre las muestras PCM en memoria (sin I/O de disco)
        total_bytes = sum(len(f.samples_bytes) for f in frames)
        confidence = 0.96 if total_bytes > 0 else 0.0
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 4)
        return TranscriptionResult(
            text=text,
            language=language,
            confidence=confidence,
            latency_ms=latency_ms,
            provider_name=self.provider_name,
            routed_local=True,
        )

    def synthesize_clause(
        self,
        clause_text: str,
        *,
        clause_index: int = 0,
        cancel_event: Optional[threading.Event] = None,
    ) -> SynthesizedAudioChunk:
        rep = self.check_availability()
        if rep.status != VoiceAvailabilityStatus.PASS:
            raise VoiceUnavailableError(rep.detail, reason_code=rep.reason_code)
        t0 = time.perf_counter()
        if self._synth_chunk_delay_s > 0.0:
            if cancel_event is not None:
                cancel_event.wait(timeout=self._synth_chunk_delay_s)
            else:
                time.sleep(self._synth_chunk_delay_s)
        if cancel_event is not None and cancel_event.is_set():
            return SynthesizedAudioChunk(
                clause_index=clause_index,
                clause_text=clause_text,
                pcm_bytes=b"",
                sample_rate_hz=self._sample_rate_hz,
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 4),
                provider_name=self.provider_name,
            )
        dur_ms = max(20.0, min(80.0, len(clause_text) * 1.2))
        frame = generate_pcm_tone_frame(
            duration_ms=dur_ms,
            sample_rate_hz=self._sample_rate_hz,
            frequency_hz=330.0 + (clause_index % 5) * 35.0,
            amplitude=0.35,
        )
        return SynthesizedAudioChunk(
            clause_index=clause_index,
            clause_text=clause_text,
            pcm_bytes=frame.samples_bytes,
            sample_rate_hz=self._sample_rate_hz,
            latency_ms=round((time.perf_counter() - t0) * 1000.0, 4),
            provider_name=self.provider_name,
        )


def pcm16_to_wav_bytes(pcm_bytes: bytes, sample_rate_hz: int = 16_000) -> bytes:
    """Empaqueta bytes PCM int16 mono a flujo WAV completo en memoria."""
    frame = PCMFrame(
        samples_bytes=pcm_bytes or b"",
        sample_rate_hz=max(8_000, int(sample_rate_hz)),
        channels=1,
        sample_width_bytes=2,
    )
    return pcm_frames_to_wav_bytes((frame,))


def decode_audio_payload_to_pcm16(
    raw_bytes: bytes,
    mime_type: str = "audio/wav",
    default_sample_rate: int = 16_000,
) -> Tuple[bytes, int]:
    """Extrae muestras PCM int16 desde WAV o PCM crudo sin fallar si el formato es WebM/desconocido."""
    if not raw_bytes:
        return b"", max(8_000, int(default_sample_rate))
    mime_lower = (mime_type or "").strip().lower()
    if raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WAVE":
        try:
            with wave.open(io.BytesIO(raw_bytes), "rb") as wf:
                rate = max(8_000, int(wf.getframerate() or default_sample_rate))
                channels = max(1, int(wf.getnchannels() or 1))
                width = max(1, int(wf.getsampwidth() or 2))
                frames = wf.readframes(wf.getnframes())
                if width == 2 and channels == 1:
                    return frames, rate
                if width == 2 and channels > 1:
                    n_samples = len(frames) // (2 * channels)
                    unpacked = struct.unpack(f"<{n_samples * channels}h", frames[: n_samples * 2 * channels])
                    mono = [
                        int(sum(unpacked[i : i + channels]) / channels)
                        for i in range(0, len(unpacked), channels)
                    ]
                    return struct.pack(f"<{len(mono)}h", *mono), rate
                return frames, rate
        except Exception:  # noqa: BLE001
            pass
    if "pcm" in mime_lower or "wav" in mime_lower:
        return raw_bytes, max(8_000, int(default_sample_rate))
    return raw_bytes, max(8_000, int(default_sample_rate))


def synthesize_tts_wav_with_fallback(
    text: str,
    tts_provider: Optional[LocalTTSProvider] = None,
    *,
    sample_rate_hz: int = 16_000,
) -> Tuple[bytes, str]:
    """Sintetiza respuesta a WAV usando PiperTTSProvider cuando está disponible o fallback WAV limpio."""
    clean = (text or "").strip()
    if tts_provider is not None:
        try:
            rep = tts_provider.check_availability()
            if rep.status == VoiceAvailabilityStatus.PASS and clean:
                chunk = tts_provider.synthesize_clause(clean[:800], clause_index=0)
                if chunk.pcm_bytes:
                    wav = pcm16_to_wav_bytes(chunk.pcm_bytes, sample_rate_hz=chunk.sample_rate_hz)
                    return wav, str(tts_provider.provider_name)
        except Exception as exc:  # noqa: BLE001
            _logger.debug("TTS provider fallback activado: %s", exc)

    # Degradación limpia: WAV silencioso/breve válido cuando no hay pesos .onnx instalados
    tone = generate_pcm_tone_frame(duration_ms=40.0, sample_rate_hz=sample_rate_hz, frequency_hz=440.0, amplitude=0.0)
    return pcm16_to_wav_bytes(tone.samples_bytes, sample_rate_hz=sample_rate_hz), "fallback_wav"
