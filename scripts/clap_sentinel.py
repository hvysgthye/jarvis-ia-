"""Standalone Windows acoustic double-clap sentinel for JARVIS IA.

This script runs independently outside ``codigo/jarvis/`` and listens to the
default microphone using WinMM quad-buffering (Windows only). When two sharp
claps separated by 220ms-900ms are detected, it optionally probes the JARVIS
Gateway, speaks a Windows greeting if ``--speak`` is enabled, and opens the
JARVIS Stark HUD with voice auto-listen enabled.
"""

from __future__ import annotations

import argparse
import array
import ctypes
import math
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from typing import Callable, Optional, Sequence

if sys.platform == "win32":
    from ctypes import wintypes

    WAVE_FORMAT_PCM = 1
    CALLBACK_EVENT = 0x00050000
    WHDR_DONE = 0x00000001
    WAIT_OBJECT_0 = 0x00000000
    WAIT_TIMEOUT = 0x00000102
    WAVE_MAPPER = 0xFFFFFFFF

    class WAVEFORMATEX(ctypes.Structure):
        _fields_ = [
            ("wFormatTag", wintypes.WORD),
            ("nChannels", wintypes.WORD),
            ("nSamplesPerSec", wintypes.DWORD),
            ("nAvgBytesPerSec", wintypes.DWORD),
            ("nBlockAlign", wintypes.WORD),
            ("wBitsPerSample", wintypes.WORD),
            ("cbSize", wintypes.WORD),
        ]

    class WAVEHDR(ctypes.Structure):
        pass

    WAVEHDR._fields_ = [
        ("lpData", ctypes.c_void_p),
        ("dwBufferLength", wintypes.DWORD),
        ("dwBytesRecorded", wintypes.DWORD),
        ("dwUser", ctypes.c_size_t),
        ("dwFlags", wintypes.DWORD),
        ("dwLoops", wintypes.DWORD),
        ("lpNext", ctypes.POINTER(WAVEHDR)),
        ("reserved", ctypes.c_size_t),
    ]


class DoubleClapAnalyzer:
    """Detects double-clap acoustic transients from 16-bit mono PCM frames."""

    def __init__(
        self,
        sample_rate: int = 16000,
        threshold: float = 0.22,
        frame_ms: float = 20.0,
        min_gap_ms: float = 220.0,
        max_gap_ms: float = 900.0,
        echo_cooldown_ms: float = 180.0,
        trigger_cooldown_ms: float = 1400.0,
    ) -> None:
        if sample_rate <= 0:
            raise ValueError("sample_rate must be positive")
        if frame_ms <= 0:
            raise ValueError("frame_ms must be positive")
        self.sample_rate = int(sample_rate)
        self.threshold = float(threshold) / 32768.0 if threshold > 1.0 else float(threshold)
        self.frame_samples = max(1, int(round(self.sample_rate * (frame_ms / 1000.0))))
        self.min_gap_ms = float(min_gap_ms)
        self.max_gap_ms = float(max_gap_ms)
        self.echo_cooldown_ms = float(echo_cooldown_ms)
        self.trigger_cooldown_ms = float(trigger_cooldown_ms)

        self._pending_samples: array.array[int] = array.array("h")
        self._total_samples: int = 0
        self._noise_floor: float = 0.015
        self._first_clap_ms: Optional[float] = None
        self._last_burst_ms: float = -1e9
        self._last_trigger_ms: float = -1e9
        self.triggers_detected: int = 0

    def reset(self) -> None:
        """Clear buffered audio and state."""
        self._pending_samples = array.array("h")
        self._total_samples = 0
        self._noise_floor = 0.015
        self._first_clap_ms = None
        self._last_burst_ms = -1e9
        self._last_trigger_ms = -1e9

    def feed(self, pcm_data: bytes | bytearray | Sequence[int]) -> bool:
        """Feed 16-bit signed little-endian PCM bytes or int16 samples.

        Returns True if one or more double-clap events are detected in this chunk.
        """
        samples = self._coerce_int16(pcm_data)
        if not samples:
            return False

        self._pending_samples.extend(samples)
        triggered = False
        idx = 0
        total_len = len(self._pending_samples)

        while idx + self.frame_samples <= total_len:
            frame = self._pending_samples[idx : idx + self.frame_samples]
            idx += self.frame_samples
            frame_center_samples = self._total_samples + (self.frame_samples // 2)
            self._total_samples += self.frame_samples
            t_ms = (frame_center_samples * 1000.0) / float(self.sample_rate)

            if self._process_frame(frame, t_ms):
                triggered = True

        if idx > 0:
            del self._pending_samples[:idx]
        return triggered

    @staticmethod
    def _coerce_int16(pcm_data: bytes | bytearray | Sequence[int]) -> array.array[int]:
        if isinstance(pcm_data, (bytes, bytearray, memoryview)):
            raw = bytes(pcm_data)
            usable = len(raw) - (len(raw) % 2)
            if usable <= 0:
                return array.array("h")
            arr = array.array("h")
            arr.frombytes(raw[:usable])
            if sys.byteorder != "little":
                arr.byteswap()
            return arr
        return array.array("h", (max(-32768, min(32767, int(v))) for v in pcm_data))

    def _process_frame(self, frame: Sequence[int], t_ms: float) -> bool:
        peak_raw = 0
        sq_sum = 0.0
        for sample in frame:
            abs_val = -sample if sample < 0 else sample
            if abs_val > peak_raw:
                peak_raw = abs_val
            sq_sum += float(sample * sample)

        peak = peak_raw / 32768.0
        rms = math.sqrt(sq_sum / float(len(frame))) / 32768.0

        # Expire stale first clap if the 900ms window has elapsed.
        if self._first_clap_ms is not None and (t_ms - self._first_clap_ms) > self.max_gap_ms:
            self._first_clap_ms = None

        # Keep adaptive noise floor updated only during quiet frames.
        is_burst = (
            peak >= self.threshold
            and peak >= max(self._noise_floor * 2.5, 0.05)
            and rms >= self.threshold * 0.08
        )
        if not is_burst:
            self._noise_floor = min(0.15, max(0.005, self._noise_floor * 0.94 + rms * 0.06))
            return False

        # Ignore post-trigger cooldown and room echo ring-down.
        if (t_ms - self._last_trigger_ms) < self.trigger_cooldown_ms:
            return False
        if (t_ms - self._last_burst_ms) < self.echo_cooldown_ms:
            return False

        self._last_burst_ms = t_ms

        if self._first_clap_ms is None:
            self._first_clap_ms = t_ms
            return False

        gap_ms = t_ms - self._first_clap_ms
        if self.min_gap_ms <= gap_ms <= self.max_gap_ms:
            self._first_clap_ms = None
            self._last_trigger_ms = t_ms
            self.triggers_detected += 1
            return True

        # Gap was too short (< min_gap_ms) or too long (> max_gap_ms); treat as fresh clap 1.
        self._first_clap_ms = t_ms
        return False


def _configure_winmm_apis() -> tuple[ctypes.WinDLL, ctypes.WinDLL]:
    winmm = ctypes.WinDLL("winmm")
    kernel32 = ctypes.WinDLL("kernel32")

    kernel32.CreateEventW.argtypes = [
        ctypes.c_void_p,
        wintypes.BOOL,
        wintypes.BOOL,
        wintypes.LPCWSTR,
    ]
    kernel32.CreateEventW.restype = ctypes.c_void_p
    kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = wintypes.BOOL

    winmm.waveInOpen.argtypes = [
        ctypes.POINTER(ctypes.c_void_p),
        wintypes.UINT,
        ctypes.POINTER(WAVEFORMATEX),
        ctypes.c_size_t,
        ctypes.c_size_t,
        wintypes.DWORD,
    ]
    winmm.waveInOpen.restype = wintypes.DWORD
    winmm.waveInPrepareHeader.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(WAVEHDR),
        wintypes.UINT,
    ]
    winmm.waveInPrepareHeader.restype = wintypes.DWORD
    winmm.waveInUnprepareHeader.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(WAVEHDR),
        wintypes.UINT,
    ]
    winmm.waveInUnprepareHeader.restype = wintypes.DWORD
    winmm.waveInAddBuffer.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(WAVEHDR),
        wintypes.UINT,
    ]
    winmm.waveInAddBuffer.restype = wintypes.DWORD
    winmm.waveInStart.argtypes = [ctypes.c_void_p]
    winmm.waveInStart.restype = wintypes.DWORD
    winmm.waveInReset.argtypes = [ctypes.c_void_p]
    winmm.waveInReset.restype = wintypes.DWORD
    winmm.waveInClose.argtypes = [ctypes.c_void_p]
    winmm.waveInClose.restype = wintypes.DWORD

    return winmm, kernel32


class WinMMQuadBufferListener:
    """Quad-buffered 16kHz mono PCM microphone capture via Windows WinMM."""

    def __init__(
        self,
        analyzer: DoubleClapAnalyzer,
        on_double_clap: Callable[[], None],
        sample_rate: int = 16000,
        chunk_ms: int = 40,
        num_buffers: int = 4,
    ) -> None:
        if sys.platform != "win32":
            raise RuntimeError("WinMMQuadBufferListener is only supported on Windows (win32).")
        self.analyzer = analyzer
        self.on_double_clap = on_double_clap
        self.sample_rate = sample_rate
        self.chunk_samples = max(160, int(sample_rate * chunk_ms / 1000))
        self.buffer_bytes = self.chunk_samples * 2
        self.num_buffers = max(4, int(num_buffers))
        self._stop_requested = False

    def stop(self) -> None:
        self._stop_requested = True

    def run_forever(self) -> None:
        winmm, kernel32 = _configure_winmm_apis()

        fmt = WAVEFORMATEX(
            wFormatTag=WAVE_FORMAT_PCM,
            nChannels=1,
            nSamplesPerSec=self.sample_rate,
            nAvgBytesPerSec=self.sample_rate * 2,
            nBlockAlign=2,
            wBitsPerSample=16,
            cbSize=0,
        )

        event_handle = kernel32.CreateEventW(None, False, False, None)
        if not event_handle:
            raise OSError("Failed to create Win32 event for WinMM audio capture.")

        h_wave_in = ctypes.c_void_p()
        rc = winmm.waveInOpen(
            ctypes.byref(h_wave_in),
            WAVE_MAPPER,
            ctypes.byref(fmt),
            ctypes.c_size_t(event_handle),
            0,
            CALLBACK_EVENT,
        )
        if rc != 0:
            kernel32.CloseHandle(event_handle)
            raise OSError(f"waveInOpen failed with MMRESULT={rc} (no default microphone?)")

        buffers: list[ctypes.Array[ctypes.c_char]] = []
        headers: list[WAVEHDR] = []
        try:
            for _ in range(self.num_buffers):
                buf = (ctypes.c_char * self.buffer_bytes)()
                hdr = WAVEHDR()
                hdr.lpData = ctypes.cast(buf, ctypes.c_void_p).value
                hdr.dwBufferLength = self.buffer_bytes
                hdr.dwFlags = 0
                hdr.dwLoops = 0
                if winmm.waveInPrepareHeader(h_wave_in, ctypes.byref(hdr), ctypes.sizeof(WAVEHDR)) != 0:
                    raise OSError("waveInPrepareHeader failed")
                if winmm.waveInAddBuffer(h_wave_in, ctypes.byref(hdr), ctypes.sizeof(WAVEHDR)) != 0:
                    raise OSError("waveInAddBuffer failed")
                buffers.append(buf)
                headers.append(hdr)

            if winmm.waveInStart(h_wave_in) != 0:
                raise OSError("waveInStart failed")

            while not self._stop_requested:
                wait_rc = kernel32.WaitForSingleObject(event_handle, 250)
                if wait_rc not in (WAIT_OBJECT_0, WAIT_TIMEOUT):
                    break

                for hdr in headers:
                    if hdr.dwFlags & WHDR_DONE:
                        recorded = int(hdr.dwBytesRecorded)
                        if recorded > 0 and hdr.lpData:
                            pcm_bytes = ctypes.string_at(hdr.lpData, recorded)
                            if self.analyzer.feed(pcm_bytes):
                                self.on_double_clap()
                        hdr.dwFlags &= ~WHDR_DONE
                        hdr.dwBytesRecorded = 0
                        winmm.waveInAddBuffer(h_wave_in, ctypes.byref(hdr), ctypes.sizeof(WAVEHDR))
        finally:
            try:
                winmm.waveInReset(h_wave_in)
            finally:
                for hdr in headers:
                    winmm.waveInUnprepareHeader(h_wave_in, ctypes.byref(hdr), ctypes.sizeof(WAVEHDR))
                winmm.waveInClose(h_wave_in)
                kernel32.CloseHandle(event_handle)


def probe_jarvis_api(api_url: str, timeout: float = 1.5) -> bool:
    """Best-effort check to see if the JARVIS Gateway is reachable."""
    health_url = f"{api_url.rstrip('/')}/health"
    req = urllib.request.Request(health_url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return 200 <= resp.status < 300
    except (urllib.error.URLError, TimeoutError, OSError):
        return False


def speak_windows_greeting(text: str = "JARVIS en línea. Te escucho.") -> None:
    """Speak a short greeting via Windows System.Speech when --speak is enabled."""
    if sys.platform != "win32":
        return
    safe_text = text.replace("'", "''")
    ps_script = (
        "Add-Type -AssemblyName System.Speech; "
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        f"$s.Speak('{safe_text}')"
    )
    try:
        subprocess.Popen(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        pass


def _build_synthetic_pcm(
    sample_rate: int,
    duration_ms: float,
    clap_offsets_ms: Sequence[float] = (),
    clap_amplitude: float = 0.78,
    noise_amplitude: float = 0.008,
) -> bytes:
    """Generate deterministic 16kHz mono PCM bytes with noise and transient claps."""
    total_samples = int(round(sample_rate * duration_ms / 1000.0))
    clap_indices = [int(round(sample_rate * offset / 1000.0)) for offset in clap_offsets_ms]
    clap_len = int(round(sample_rate * 0.016))  # 16ms transient burst

    samples = array.array("h")
    for idx in range(total_samples):
        # Deterministic low-level ambient hum
        val = noise_amplitude * math.sin(2.0 * math.pi * 110.0 * (idx / float(sample_rate)))
        for start in clap_indices:
            if start <= idx < start + clap_len:
                rel = (idx - start) / float(max(1, clap_len))
                envelope = math.exp(-4.5 * rel)
                carrier = math.sin(2.0 * math.pi * 1250.0 * (idx / float(sample_rate)))
                val += clap_amplitude * envelope * (1.0 if carrier >= 0 else -1.0)
        pcm_int = max(-32768, min(32767, int(round(val * 32767.0))))
        samples.append(pcm_int)

    if sys.byteorder != "little":
        samples.byteswap()
    return samples.tobytes()


def run_self_test(threshold: float = 0.22) -> int:
    """Verify DoubleClapAnalyzer against synthetic PCM buffers."""
    analyzer = DoubleClapAnalyzer(sample_rate=16000, threshold=threshold)

    # 1. Pure background noise -> must NOT trigger
    noise_pcm = _build_synthetic_pcm(16000, duration_ms=600.0)
    if analyzer.feed(noise_pcm):
        print("[SELF-TEST FAIL] Triggered on background noise alone.", file=sys.stderr)
        return 1

    # 2. Single clap followed by >900ms silence -> must NOT trigger
    single_clap_pcm = _build_synthetic_pcm(16000, duration_ms=1150.0, clap_offsets_ms=[80.0])
    if analyzer.feed(single_clap_pcm):
        print("[SELF-TEST FAIL] Triggered on a single clap.", file=sys.stderr)
        return 1

    # 3. Double clap 380ms apart -> MUST trigger
    double_clap_pcm = _build_synthetic_pcm(
        16000,
        duration_ms=800.0,
        clap_offsets_ms=[80.0, 460.0],
    )
    if not analyzer.feed(double_clap_pcm):
        print("[SELF-TEST FAIL] Failed to trigger on 380ms double clap.", file=sys.stderr)
        return 1

    if analyzer.triggers_detected != 1:
        print(
            f"[SELF-TEST FAIL] Expected triggers_detected == 1, got {analyzer.triggers_detected}",
            file=sys.stderr,
        )
        return 1

    # Verify struct packing helper availability
    _ = struct.calcsize("<h")
    print(
        f"[SELF-TEST PASS] noise=0, single_clap=0, double_clap_380ms=1 (threshold={analyzer.threshold:.2f})"
    )
    return 0


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="JARVIS IA standalone Windows acoustic double-clap sentinel."
    )
    parser.add_argument(
        "--api-url",
        default="http://127.0.0.1:8000",
        help="Base URL of the JARVIS API Gateway (default: http://127.0.0.1:8000)",
    )
    parser.add_argument(
        "--ui-url",
        default="http://127.0.0.1:3000/?mode=hud&autolisten=1",
        help="HUD URL opened when double clap is detected",
    )
    parser.add_argument(
        "--threshold",
        type=float,
        default=0.22,
        help="Normalized peak amplitude threshold 0.0-1.0 (default: 0.22)",
    )
    parser.add_argument(
        "--speak",
        action="store_true",
        help="Speak a short greeting via Windows System.Speech on activation",
    )
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="Run deterministic synthetic PCM self-test and exit",
    )
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    if args.self_test:
        return run_self_test(threshold=args.threshold)

    if sys.platform != "win32":
        print(
            "[CLAP-SENTINEL] Live WinMM microphone capture requires Windows (win32). "
            "Use --self-test on non-Windows platforms.",
            file=sys.stderr,
        )
        return 1

    analyzer = DoubleClapAnalyzer(sample_rate=16000, threshold=args.threshold)

    def handle_double_clap() -> None:
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        api_ok = probe_jarvis_api(args.api_url)
        print(
            f"[CLAP-SENTINEL {stamp}] Double clap detected! "
            f"(api_reachable={api_ok}) -> Opening {args.ui_url}"
        )
        if args.speak:
            speak_windows_greeting()
        webbrowser.open(args.ui_url)

    print(
        f"[CLAP-SENTINEL] Listening on default Windows microphone "
        f"(16kHz mono, threshold={analyzer.threshold:.2f}, gap=220-900ms)..."
    )
    listener = WinMMQuadBufferListener(analyzer=analyzer, on_double_clap=handle_double_clap)
    try:
        listener.run_forever()
    except KeyboardInterrupt:
        listener.stop()
        print("\n[CLAP-SENTINEL] Stopped by user.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
