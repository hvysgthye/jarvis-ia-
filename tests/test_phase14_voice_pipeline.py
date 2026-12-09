"""
Pruebas de Contratos, Privacidad LOCAL_ONLY y Semántica BLOCKED del Pipeline Local de Voz (ADR-028 / G17).

Valida:
1. Semántica honesta `BLOCKED` en adaptadores reales (`WhisperCppSTTProvider`, `FasterWhisperSTTProvider`,
   `PiperTTSProvider`, `KokoroTTSProvider`) y dispositivo ausente (`VOICE_DEVICE_UNAVAILABLE`).
2. 0 archivos PCM crudos persistidos en disco y limpieza con ceros del `VolatilePCMRingBuffer`.
3. Guardia fail-closed `LOCAL_ONLY`: 0 bytes enviados a proveedores remotos STT/TTS/LLM.
4. Wake-word, VAD local y segmentación incremental por cláusulas.
5. Auditoría AST de inmutabilidad (`@dataclass(frozen=True)`) sobre `codigo/jarvis/voice/`.
"""

import ast
import json
import os
from pathlib import Path
import threading
from typing import Sequence

import httpx
import pytest

from jarvis.adapters.openai_compatible import OpenAICompatibleAdapter, OpenAICompatibleConfig
from jarvis.gateway.intelligence_gateway import IntelligenceGateway
from jarvis.voice import (
    FasterWhisperSTTProvider,
    KokoroTTSProvider,
    LocalSTTProvider,
    LocalVADProcessor,
    LocalVoicePipeline,
    LocalWakeWordDetector,
    LoopbackPCMTestingVoiceProvider,
    PCMFrame,
    PiperTTSProvider,
    TranscriptionResult,
    VoiceAvailabilityReport,
    VoiceAvailabilityStatus,
    VoicePipelineState,
    VoicePrivacyViolationError,
    VoiceUnavailableError,
    WhisperCppSTTProvider,
    generate_pcm_tone_frame,
    split_incremental_clauses,
)


def _make_local_sse_gateway() -> IntelligenceGateway:
    def _handler(_request: httpx.Request) -> httpx.Response:
        sse = (
            'data: {"choices":[{"delta":{"content":"Hola Hector. "}}]}\n\n'
            'data: {"choices":[{"delta":{"content":"El sistema esta operativo y local."}}]}\n\n'
            "data: [DONE]\n\n"
        ).encode("utf-8")
        return httpx.Response(200, content=sse, headers={"Content-Type": "text/event-stream"})

    adapter = OpenAICompatibleAdapter(
        OpenAICompatibleConfig(base_url="http://127.0.0.1:11434", model="gemma3:4b-it-qat"),
        transport=httpx.MockTransport(_handler),
    )
    return IntelligenceGateway(local_adapter=adapter, offline_mode=True)


def test_01_real_providers_report_blocked_without_binaries_or_weights() -> None:
    providers = [
        WhisperCppSTTProvider(binary_path="/nonexistent/whisper-cli", model_path="/nonexistent/ggml.bin"),
        FasterWhisperSTTProvider(model_path="/nonexistent/fw-model"),
        PiperTTSProvider(binary_path="/nonexistent/piper", voice_model_path="/nonexistent/voice.onnx"),
        KokoroTTSProvider(model_path="/nonexistent/kokoro.pth"),
    ]
    for prov in providers:
        rep = prov.check_availability()
        assert rep.status == VoiceAvailabilityStatus.BLOCKED
        assert rep.reason_code == "LOCAL_VOICE_MODEL_UNAVAILABLE"

    # Dispositivo de audio ausente -> VOICE_DEVICE_UNAVAILABLE
    no_dev = LoopbackPCMTestingVoiceProvider(device_available=False)
    rep_dev = no_dev.check_availability()
    assert rep_dev.status == VoiceAvailabilityStatus.BLOCKED
    assert rep_dev.reason_code == "VOICE_DEVICE_UNAVAILABLE"

    pipeline = LocalVoicePipeline(stt_provider=no_dev, tts_provider=no_dev)
    assert pipeline.status().availability == VoiceAvailabilityStatus.BLOCKED
    with pytest.raises(VoiceUnavailableError) as exc_dev:
        pipeline.run_turn(
            workspace_id="ws_v",
            user_id="hector",
            pcm_frames=(generate_pcm_tone_frame(wake_hint="jarvis"),),
            gateway=_make_local_sse_gateway(),
        )
    assert exc_dev.value.reason_code == "VOICE_DEVICE_UNAVAILABLE"
    assert pipeline.state == VoicePipelineState.BLOCKED


def test_02_zero_pcm_files_written_and_ram_buffer_wiped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    before_files = set(tmp_path.rglob("*"))

    loopback = LoopbackPCMTestingVoiceProvider()
    pipeline = LocalVoicePipeline(stt_provider=loopback, tts_provider=loopback)
    gw = _make_local_sse_gateway()

    emitted_chunks = []
    frame = generate_pcm_tone_frame(
        duration_ms=40.0,
        amplitude=0.45,
        wake_hint="jarvis",
        transcript_hint="Verifica el estado del sistema",
    )
    tel = pipeline.run_turn(
        workspace_id="ws_voice",
        user_id="hector",
        pcm_frames=(frame,),
        gateway=gw,
        privacy_scope="LOCAL_ONLY",
        route_name="FAST_DIRECT",
        on_audio_chunk=emitted_chunks.append,
    )

    after_files = set(tmp_path.rglob("*"))
    assert after_files == before_files, f"Se escribieron archivos PCM inesperados en disco: {after_files - before_files}"
    assert tel.final_state == VoicePipelineState.IDLE
    assert tel.availability_status == VoiceAvailabilityStatus.PASS
    assert tel.wake_word_detected is True
    assert tel.routed_local is True
    assert tel.clauses_synthesized >= 2
    assert tel.pcm_bytes_emitted > 0
    assert len(emitted_chunks) == tel.clauses_synthesized
    assert pipeline.status().volatile_ram_buffer_bytes == 0


def test_03_local_only_guard_blocks_remote_voice_or_llm_with_zero_egress() -> None:
    remote_calls = []

    def _remote_handler(request: httpx.Request) -> httpx.Response:
        remote_calls.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, json={"choices": [{"message": {"content": "should never run"}}]})

    remote_adapter = OpenAICompatibleAdapter(
        OpenAICompatibleConfig(base_url="https://api.cloud.invalid", api_key="sk-cloud-123456", model="cloud-model"),
        transport=httpx.MockTransport(_remote_handler),
    )
    remote_only_gw = IntelligenceGateway(local_adapter=None, remote_adapter=remote_adapter, offline_mode=False)

    loopback = LoopbackPCMTestingVoiceProvider()
    pipeline = LocalVoicePipeline(stt_provider=loopback, tts_provider=loopback)

    with pytest.raises(VoicePrivacyViolationError) as exc_gw:
        pipeline.run_turn(
            workspace_id="ws_voice",
            user_id="hector",
            pcm_frames=(generate_pcm_tone_frame(wake_hint="jarvis", transcript_hint="secreto de voz"),),
            gateway=remote_only_gw,
            privacy_scope="LOCAL_ONLY",
        )
    assert exc_gw.value.reason_code == "LOCAL_ONLY_VOICE_EGRESS_BLOCKED"
    assert remote_calls == []

    # Proveedor STT remoto explícito también bloqueado fail-closed
    class _ForbiddenRemoteSTT(LocalSTTProvider):
        provider_name = "cloud_whisper"
        is_remote = True

        def check_availability(self) -> VoiceAvailabilityReport:
            return VoiceAvailabilityReport(
                status=VoiceAvailabilityStatus.PASS,
                provider_name=self.provider_name,
                capability="stt",
                reason_code="OK",
                detail="remote",
            )

        def transcribe(self, frames: Sequence[PCMFrame], *, language: str = "es") -> TranscriptionResult:
            raise AssertionError("Jamás debe invocarse STT remoto bajo LOCAL_ONLY")

    bad_pipe = LocalVoicePipeline(stt_provider=_ForbiddenRemoteSTT(), tts_provider=loopback)
    with pytest.raises(VoicePrivacyViolationError):
        bad_pipe.run_turn(
            workspace_id="ws_voice",
            user_id="hector",
            pcm_frames=(generate_pcm_tone_frame(wake_hint="jarvis"),),
            gateway=_make_local_sse_gateway(),
            privacy_scope="LOCAL_ONLY",
        )


def test_04_wake_word_vad_and_incremental_clause_splitting() -> None:
    wake = LocalWakeWordDetector(wake_word="jarvis", energy_threshold=0.05)
    vad = LocalVADProcessor(speech_rms_threshold=0.04)

    silent = generate_pcm_tone_frame(amplitude=0.0, wake_hint="jarvis")
    wrong_word = generate_pcm_tone_frame(amplitude=0.4, wake_hint="otra_palabra")
    valid_wake = generate_pcm_tone_frame(amplitude=0.4, wake_hint="jarvis")

    assert wake.detect((silent,))[0] is False
    assert wake.detect((wrong_word,))[0] is False
    assert wake.detect((valid_wake,))[0] is True
    assert vad.is_user_barge_in(silent) is False
    assert vad.is_user_barge_in(valid_wake) is True

    clauses, rem = split_incremental_clauses("Primera oracion. Segunda pregunta? Tercera en curso")
    assert clauses == ["Primera oracion.", "Segunda pregunta?"]
    assert rem == "Tercera en curso"


def test_05_ast_immutability_all_voice_dataclasses_frozen() -> None:
    voice_dir = Path(os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "codigo", "jarvis", "voice")))
    py_files = sorted(voice_dir.glob("*.py"))
    assert len(py_files) >= 5

    dc_count = 0
    for py_file in py_files:
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            for dec in node.decorator_list:
                is_dc = (
                    (isinstance(dec, ast.Name) and dec.id == "dataclass")
                    or (
                        isinstance(dec, ast.Call)
                        and isinstance(dec.func, ast.Name)
                        and dec.func.id == "dataclass"
                    )
                )
                if not is_dc:
                    continue
                dc_count += 1
                assert isinstance(dec, ast.Call)
                frozen_kw = [kw for kw in dec.keywords if kw.arg == "frozen"]
                assert frozen_kw and isinstance(frozen_kw[0].value, ast.Constant) and frozen_kw[0].value.value is True
    assert dc_count >= 7
    assert threading.current_thread().is_alive()
