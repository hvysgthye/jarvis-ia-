"""
Pruebas de Producción Fase 5:
1. Windows 11 Desktop Agent:
   - Prototipos Win64 explícitos en DPAPI (`CryptProtectData`, `CryptUnprotectData`, `LocalFree`),
     limpieza de buffers con `ctypes.memset` y cifrado autenticado `AESGCM` sin `_xor_stream`.
   - `SingleInstanceGuard`: reclamación automática de lockfiles huérfanos por PID muerto y rechazo
     cuando el PID sigue vivo.
   - `DesktopGatewayClient`: codificación segura `urllib.parse.quote` en rutas con `/`, `#`, `?`, `..`.
   - `python -m jarvis_desktop`: detector `DoubleClapDetector`, validación URL PWA y `--check`.
2. Voz Local Real 100 % en RAM (0 archivos temporales):
   - `FasterWhisperSTTProvider`: carga lazy thread-safe y conversión `int16` -> `float32` en RAM.
   - `WhisperCppSTTProvider`: envío WAV válido por `stdin` y lectura por `stdout` sin disco.
   - `PiperTTSProvider`: síntesis raw PCM por `stdin`/`stdout` y terminación inmediata del subproceso
     ante `cancel_event` (*barge-in* real).
   - `LocalWakeWordDetector`: detección acústica/léxica real restringiendo `wake_hint` a loopback.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
import math
import os
from pathlib import Path
import struct
import subprocess
import sys
import threading
import time
from typing import Any, List
import wave

import httpx
import pytest

_REPO_ROOT = Path(__file__).resolve().parent.parent
_DESKTOP_ROOT = _REPO_ROOT / "desktop"
if str(_DESKTOP_ROOT) not in sys.path:
    sys.path.insert(0, str(_DESKTOP_ROOT))

from jarvis.voice import (  # noqa: E402
    FasterWhisperSTTProvider,
    LocalVoicePipeline,
    LocalWakeWordDetector,
    LoopbackPCMTestingVoiceProvider,
    PiperTTSProvider,
    TranscriptionResult,
    VoiceAvailabilityStatus,
    WhisperCppSTTProvider,
    generate_pcm_tone_frame,
    pcm_frames_to_float32_16k,
    pcm_frames_to_wav_bytes,
)
from jarvis_desktop import (  # noqa: E402
    DesktopClientConfig,
    DesktopGatewayClient,
    DesktopKeystore,
    DesktopSessionCredential,
    KeystoreSecurityError,
    SingleInstanceConflictError,
    SingleInstanceGuard,
    focus_or_open_pwa_window,
    is_pid_alive,
)
from jarvis_desktop.__main__ import DoubleClapDetector, main as desktop_cli_main  # noqa: E402
import jarvis_desktop.keystore as desktop_keystore_mod  # noqa: E402


# ---------------------------------------------------------------------------
# 1. Desktop Agent: DPAPI 64-bit, AESGCM fallback, Lockfile huérfano, URL quote
# ---------------------------------------------------------------------------


def test_01_dpapi_64bit_prototypes_roundtrip_and_aesgcm_fallback(tmp_path: Path) -> None:
    # _xor_stream casero debe haber sido eliminado
    assert not hasattr(DesktopKeystore, "_xor_stream")

    # Verificar prototipos Win64 explícitos en crypt32 y kernel32
    if sys.platform == "win32":
        crypt32 = ctypes.windll.crypt32  # type: ignore[attr-defined]
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        desktop_keystore_mod._configure_dpapi_prototypes(crypt32, kernel32)
        assert crypt32.CryptProtectData.restype is wintypes.BOOL
        assert len(crypt32.CryptProtectData.argtypes) == 7
        assert crypt32.CryptUnprotectData.restype is wintypes.BOOL
        assert len(crypt32.CryptUnprotectData.argtypes) == 7
        assert kernel32.LocalFree.argtypes == [ctypes.c_void_p]
        assert kernel32.LocalFree.restype is ctypes.c_void_p

        ks = DesktopKeystore(str(tmp_path / "dpapi64"))
        assert ks.backend_name == "windows_dpapi"
        secret = "tok_win64_dpapi_roundtrip_secret_9911"
        ks.store_session(
            DesktopSessionCredential(
                workspace_id="ws_dpapi",
                user_id="hector",
                access_token=secret,
                issued_at=time.time(),
            )
        )
        loaded = ks.load_session("ws_dpapi", "hector")
        assert loaded is not None
        assert loaded.access_token == secret

    # Verificar _zero_buffer con ctypes.memset
    buf = ctypes.create_string_buffer(b"SUPER_SECRET_BYTES", 18)
    desktop_keystore_mod._zero_buffer(buf, 18)
    assert buf.raw == b"\x00" * 18

    # Verificar fallback autenticado AES-256-GCM (no-Windows) y detección de manipulación
    ks_aead = DesktopKeystore(str(tmp_path / "aead_ks"), force_aesgcm_fallback=True)
    assert ks_aead.backend_name == "aesgcm_memory_vault"
    ks_aead.store_session(
        DesktopSessionCredential(
            workspace_id="ws_aead",
            user_id="hector",
            access_token="tok_aead_authenticated_777",
            issued_at=1_700_000_000.0,
        )
    )
    loaded_aead = ks_aead.load_session("ws_aead", "hector")
    assert loaded_aead is not None
    assert loaded_aead.access_token == "tok_aead_authenticated_777"

    # Alterar 1 byte del ciphertext almacenado en RAM -> debe fallar autenticación GCM
    raw_ct = bytearray(ks_aead._memory_vault[("ws_aead", "hector")])
    raw_ct[-1] ^= 0xFF
    ks_aead._memory_vault[("ws_aead", "hector")] = bytes(raw_ct)
    with pytest.raises(KeystoreSecurityError):
        ks_aead.load_session("ws_aead", "hector")


def test_02_single_instance_reclaims_orphaned_lockfile_from_dead_pid(tmp_path: Path) -> None:
    lock_file = tmp_path / "jarvis_orphan.lock"

    # Crear un subproceso efímero real que termina de inmediato para obtener un PID 100 % muerto
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    dead_pid = proc.pid
    proc.wait(timeout=10)
    assert is_pid_alive(dead_pid) is False
    assert is_pid_alive(os.getpid()) is True

    # Simular crash anterior dejando el lockfile con ese PID muerto
    lock_file.write_text(f"{dead_pid}\n1700000000.000\n", encoding="ascii")

    guard = SingleInstanceGuard(str(lock_file))
    guard.acquire()
    try:
        assert guard.acquired is True
        assert guard.reclaimed_stale_lock is True
        first_line = lock_file.read_text(encoding="ascii").splitlines()[0].strip()
        assert int(first_line) == os.getpid()

        # Una segunda instancia con el PID actual VIVO debe ser rechazada
        guard_conflict = SingleInstanceGuard(str(lock_file))
        with pytest.raises(SingleInstanceConflictError):
            guard_conflict.acquire()
    finally:
        guard.release()
    assert not lock_file.exists()


def test_03_gateway_client_quotes_path_segments_safely(tmp_path: Path) -> None:
    captured_raw_paths: List[bytes] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        captured_raw_paths.append(request.url.raw_path)
        return httpx.Response(200, json={"ok": True})

    ks = DesktopKeystore(str(tmp_path / "ks_quote"), force_aesgcm_fallback=True)
    ks.store_session(
        DesktopSessionCredential(
            workspace_id="ws_q",
            user_id="hector",
            access_token="tok_quote_123",
            issued_at=time.time(),
        )
    )
    client = DesktopGatewayClient(
        DesktopClientConfig(
            gateway_base_url="http://127.0.0.1:8000",
            workspace_id="ws_q",
            user_id="hector",
        ),
        ks,
        transport=httpx.MockTransport(_handler),
    )
    try:
        client.resolve_source("docs/spec v1.md#L1-L4?evil=1")
        client.delete_document("../../secret/doc#frag")
        client.resolve_approval("act/42?override=true", approved=True, reason="ok")
    finally:
        client.close()

    assert len(captured_raw_paths) == 3
    assert b"%2F" in captured_raw_paths[0] and b"%23" in captured_raw_paths[0] and b"%3F" in captured_raw_paths[0]
    assert b".." not in captured_raw_paths[1] or b"%2F" in captured_raw_paths[1]
    assert b"%23" in captured_raw_paths[1]
    assert captured_raw_paths[2].endswith(b"/resolve")
    assert b"%2F" in captured_raw_paths[2] and b"%3F" in captured_raw_paths[2]


def test_04_desktop_main_clap_detector_pwa_url_guard_and_check_cli(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # 1. Validación URL PWA contra esquemas peligrosos
    with pytest.raises(ValueError):
        focus_or_open_pwa_window("javascript:alert(1)")
    with pytest.raises(ValueError):
        focus_or_open_pwa_window("file:///C:/Windows/System32/cmd.exe")

    # 2. DoubleClapDetector en RAM (ventana 220ms-900ms)
    detector = DoubleClapDetector()
    n = 800  # 50 ms a 16 kHz
    silence = struct.pack(f"<{n}h", *([0] * n))
    clap = struct.pack(f"<{n}h", *[int(28000 * math.sin(2 * math.pi * 1200 * i / 16000)) for i in range(n)])

    assert detector.analyze_pcm_chunk(silence, now=1.00) is False
    assert detector.analyze_pcm_chunk(clap, now=1.20) is False
    assert detector.analyze_pcm_chunk(silence, now=1.40) is False
    assert detector.analyze_pcm_chunk(clap, now=1.60) is True
    # Cooldown activo inmediatamente tras detección
    assert detector.analyze_pcm_chunk(clap, now=1.90) is False

    # 3. CLI `python -m jarvis_desktop --check`
    lock_path = str(tmp_path / "cli_check.lock")
    rc = desktop_cli_main(["--check", "--disable-clap", "--lock-path", lock_path])
    assert rc == 0
    out = capsys.readouterr().out.strip()
    data = json.loads(out)
    assert data["status"] == "ok"
    assert data["clap_enabled"] is False
    assert not Path(lock_path).exists()


# ---------------------------------------------------------------------------
# 2. Voz Local Real 100 % en RAM + Barge-in real + Wake Word sin wake_hint
# ---------------------------------------------------------------------------


def test_05_faster_whisper_lazy_thread_safe_in_ram_zero_disk_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    model_dir = tmp_path / "fw_model"
    model_dir.mkdir()
    before_files = set(tmp_path.rglob("*"))

    init_calls: List[tuple[str, str, str]] = []
    init_lock = threading.Lock()
    received_lengths: List[int] = []

    class _FakeSegment:
        def __init__(self, text: str, avg_logprob: float = -0.1) -> None:
            self.text = text
            self.avg_logprob = avg_logprob

    class _FakeWhisperModel:
        def transcribe(self, audio: Any, *, language: str = "es", beam_size: int = 1, vad_filter: bool = False):
            assert vad_filter is False
            assert beam_size >= 1
            received_lengths.append(len(audio))
            # Verificar que la señal esté normalizada en [-1.0, 1.0]
            assert all(-1.01 <= float(v) <= 1.01 for v in audio[:32])
            return [_FakeSegment("jarvis verifica el sistema")], {"language": language}

    def _factory(path: str, device: str, compute_type: str) -> Any:
        time.sleep(0.03)
        with init_lock:
            init_calls.append((path, device, compute_type))
        return _FakeWhisperModel()

    provider = FasterWhisperSTTProvider(
        model_path=str(model_dir),
        device="cpu",
        compute_type="int8",
        model_factory=_factory,
    )
    assert provider.check_availability().status == VoiceAvailabilityStatus.PASS
    assert init_calls == []  # Carga lazy: todavía no se inicializó

    frame = generate_pcm_tone_frame(duration_ms=40.0, sample_rate_hz=16_000, amplitude=0.5)
    results: List[TranscriptionResult] = []
    errors: List[Exception] = []

    def _worker() -> None:
        try:
            results.append(provider.transcribe((frame,), language="es"))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=_worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5.0)

    assert errors == []
    assert len(init_calls) == 1  # Thread-safe: inicializado exactamente 1 vez
    assert len(results) == 4
    assert all(r.text == "jarvis verifica el sistema" and r.routed_local for r in results)
    assert all(length == 640 for length in received_lengths)  # 40ms * 16kHz = 640 samples
    assert set(tmp_path.rglob("*")) == before_files  # 0 archivos temporales en disco


def test_06_whisper_cpp_ram_wav_stdin_stdout_zero_disk_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    fake_bin = tmp_path / "whisper-cli.exe"
    fake_model = tmp_path / "ggml-tiny.bin"
    fake_bin.write_bytes(b"stub")
    fake_model.write_bytes(b"stub")
    before_files = set(tmp_path.rglob("*"))

    captured_stdin: List[bytes] = []
    captured_cmd: List[List[str]] = []

    def _fake_run(cmd, *, input=None, capture_output=False, check=False, timeout=None):  # noqa: A002
        captured_cmd.append(list(cmd))
        captured_stdin.append(bytes(input or b""))
        return subprocess.CompletedProcess(
            args=cmd,
            returncode=0,
            stdout=b"Jarvis reporte completo desde RAM\n",
            stderr=b"",
        )

    monkeypatch.setattr("jarvis.voice.providers.subprocess.run", _fake_run)

    provider = WhisperCppSTTProvider(binary_path=str(fake_bin), model_path=str(fake_model))
    assert provider.check_availability().status == VoiceAvailabilityStatus.PASS

    frame = generate_pcm_tone_frame(duration_ms=30.0, sample_rate_hz=16_000, amplitude=0.45)
    res = provider.transcribe((frame,), language="es")

    assert res.text == "Jarvis reporte completo desde RAM"
    assert res.provider_name == "whisper.cpp"
    assert res.routed_local is True
    assert captured_cmd[0][-1] == "-"  # Lectura desde stdin (sin archivo temporal)
    # Validar que stdin contiene un WAV RIFF real y legible
    wav_raw = captured_stdin[0]
    assert wav_raw.startswith(b"RIFF") and wav_raw[8:12] == b"WAVE"
    import io

    with wave.open(io.BytesIO(wav_raw), "rb") as wf:
        assert wf.getnchannels() == 1
        assert wf.getsampwidth() == 2
        assert wf.getframerate() == 16_000
        assert wf.readframes(wf.getnframes()) == frame.samples_bytes

    assert set(tmp_path.rglob("*")) == before_files
    # Verificar helper auxiliar también
    assert pcm_frames_to_wav_bytes((frame,)) == wav_raw
    assert len(pcm_frames_to_float32_16k((frame,))) == 480


def test_07_piper_tts_stdin_stdout_and_real_barge_in_process_termination(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    fake_bin = tmp_path / "piper_stub.bin"
    fake_onnx = tmp_path / "es_ES-davefx.onnx"
    fake_bin.write_bytes(b"stub")
    fake_onnx.write_bytes(b"stub")
    before_files = set(tmp_path.rglob("*"))

    # Caso A: síntesis real por stdin -> stdout raw PCM usando un subproceso Python ligero
    real_popen = subprocess.Popen

    def _synth_popen(cmd, **kwargs):
        assert "--model" in cmd and "--output-raw" in cmd
        script = (
            "import sys; "
            "text = sys.stdin.buffer.read().decode('utf-8').strip(); "
            "sys.stdout.buffer.write((b'\\x01\\x02' * max(4, len(text)))); "
            "sys.stdout.buffer.flush()"
        )
        return real_popen([sys.executable, "-c", script], **kwargs)

    monkeypatch.setattr("jarvis.voice.providers.subprocess.Popen", _synth_popen)
    piper = PiperTTSProvider(binary_path=str(fake_bin), voice_model_path=str(fake_onnx), sample_rate_hz=22_050)
    assert piper.check_availability().status == VoiceAvailabilityStatus.PASS

    chunk = piper.synthesize_clause("Hola Hector.", clause_index=0)
    assert len(chunk.pcm_bytes) == 2 * len("Hola Hector.")
    assert chunk.sample_rate_hz == 22_050
    assert chunk.provider_name == "piper"

    # Caso B: barge-in real — cancel_event termina un subproceso largo inmediatamente
    spawned_procs: List[subprocess.Popen[Any]] = []

    def _slow_popen(_cmd, **kwargs):
        proc = real_popen([sys.executable, "-c", "import time; time.sleep(10)"], **kwargs)
        spawned_procs.append(proc)
        return proc

    monkeypatch.setattr("jarvis.voice.providers.subprocess.Popen", _slow_popen)
    cancel_evt = threading.Event()
    timer = threading.Timer(0.06, cancel_evt.set)
    timer.start()
    t0 = time.perf_counter()
    try:
        aborted_chunk = piper.synthesize_clause("Clausula muy larga interrumpida.", cancel_event=cancel_evt)
    finally:
        timer.cancel()
    elapsed_s = time.perf_counter() - t0

    assert aborted_chunk.pcm_bytes == b""
    assert elapsed_s < 1.5
    assert len(spawned_procs) == 1
    assert spawned_procs[0].poll() is not None  # Subproceso efectivamente terminado
    assert set(tmp_path.rglob("*")) == before_files


def test_08_wake_word_restricts_wake_hint_to_loopback_and_uses_real_lexical_or_acoustic(tmp_path: Path) -> None:
    model_dir = tmp_path / "fw_wake"
    model_dir.mkdir()

    class _NoWakeModel:
        def transcribe(self, _audio: Any, **_kwargs: Any):
            return [type("Seg", (), {"text": "hola mundo sin palabra clave", "avg_logprob": -0.1})()], {}

    class _WakeModel:
        def transcribe(self, _audio: Any, **_kwargs: Any):
            return [type("Seg", (), {"text": "Oye Járvis dime el estado", "avg_logprob": -0.1})()], {}

    loopback = LoopbackPCMTestingVoiceProvider()

    # Con FasterWhisperSTTProvider real, LocalVoicePipeline desactiva wake_hint automáticamente
    fw_no_wake = FasterWhisperSTTProvider(model_path=str(model_dir), model_factory=lambda *_: _NoWakeModel())
    pipe_real = LocalVoicePipeline(stt_provider=fw_no_wake, tts_provider=loopback)
    assert pipe_real.wake_detector.allow_wake_hint is False

    spoofed_frame = generate_pcm_tone_frame(amplitude=0.45, wake_hint="jarvis")
    detected_spoof, _ = pipe_real.wake_detector.detect((spoofed_frame,))
    assert detected_spoof is False  # wake_hint ignorado en proveedor real

    # Con transcripción léxica real conteniendo "Járvis" (con tilde) -> detectado sin wake_hint
    fw_with_wake = FasterWhisperSTTProvider(model_path=str(model_dir), model_factory=lambda *_: _WakeModel())
    pipe_wake = LocalVoicePipeline(stt_provider=fw_with_wake, tts_provider=loopback)
    real_frame_no_hint = generate_pcm_tone_frame(amplitude=0.45, wake_hint=None)
    detected_real, _ = pipe_wake.wake_detector.detect((real_frame_no_hint,))
    assert detected_real is True

    # Con openwakeword_model acústico -> detectado sin wake_hint
    class _FakeOpenWakeWord:
        def predict(self, _samples: Any) -> dict[str, float]:
            return {"hey_jarvis": 0.91}

    acoustic_det = LocalWakeWordDetector(
        wake_word="jarvis",
        energy_threshold=0.05,
        openwakeword_model=_FakeOpenWakeWord(),
    )
    assert acoustic_det.allow_wake_hint is False
    assert acoustic_det.detect((real_frame_no_hint,))[0] is True

    # Con LoopbackPCMTestingVoiceProvider -> wake_hint permitido solo para tests loopback
    pipe_loop = LocalVoicePipeline(stt_provider=loopback, tts_provider=loopback)
    assert pipe_loop.wake_detector.allow_wake_hint is True
    assert pipe_loop.wake_detector.detect((spoofed_frame,))[0] is True
