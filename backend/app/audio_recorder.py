"""Windows loopback audio capture for Google Meet meetings."""
from __future__ import annotations

import threading
import subprocess
from typing import Callable

import numpy as np
try:
    import soundcard as sc
except ImportError:  # Only needed for native Windows audio capture.
    sc = None


def float32_to_pcm16_bytes(audio: np.ndarray) -> bytes:
    """Convert float32 audio samples (mono or multi-channel) to 16-bit mono PCM bytes."""
    arr = np.asarray(audio, dtype=np.float32)
    if arr.ndim == 2:
        if arr.shape[1] == 1:
            arr = arr[:, 0]
        else:
            arr = arr.mean(axis=1)
    elif arr.ndim > 2:
        arr = arr.reshape(-1)
    arr = np.clip(arr, -1.0, 1.0)
    pcm = (arr * 32767.0).astype("<i2")
    return pcm.tobytes()


class WindowsAudioRecorder:
    """Captures default Windows speaker loopback audio as 16-bit mono PCM chunks."""

    def __init__(
        self,
        on_audio: Callable[[bytes | None, str | None], None],
        sample_rate: int = 16000,
        chunk_duration: float = 0.2,
        log: Callable[[str], None] | None = None,
    ):
        self.on_audio = on_audio
        self.sample_rate = sample_rate
        self.chunk_duration = chunk_duration
        self._log = log

        self._running = False
        self._thread: threading.Thread | None = None

    def _emit_log(self, msg: str) -> None:
        if self._log:
            self._log(msg)
        else:
            print(msg)

    def _record(self) -> None:
        try:
            if sc is None:
                raise RuntimeError("Install soundcard to capture Windows meeting audio")
            speaker = sc.default_speaker()
            if speaker is None:
                raise RuntimeError("No default speaker device available for loopback capture")

            self._emit_log(f"Audio capture started: {speaker.name}")
            frames = max(1, int(self.sample_rate * self.chunk_duration))

            with sc.get_microphone(
                id=str(speaker.name),
                include_loopback=True,
            ).recorder(
                samplerate=self.sample_rate,
                channels=1,
            ) as recorder:
                while self._running:
                    audio = recorder.record(numframes=frames)
                    if not self._running:
                        break
                    pcm_bytes = float32_to_pcm16_bytes(audio)
                    if pcm_bytes:
                        # print(
                        #     f"[AUDIO CHUNK] captured={len(pcm_bytes)} bytes "
                        #     f"({len(pcm_bytes) // 2} samples)",
                        #     flush=True,
                        # )
                        self.on_audio(pcm_bytes, None)

        except Exception as exc:
            if self._running:
                self.on_audio(None, str(exc))
        finally:
            self._running = False

    def start(self) -> None:
        if self._running:
            return

        self._running = True
        self._thread = threading.Thread(
            target=self._record,
            daemon=True,
            name="windows-audio-recorder",
        )
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=5)
        self._thread = None


class PulseAudioRecorder:
    """Captures the Chrome meeting output sink inside a Linux container."""

    def __init__(self, on_audio, sample_rate=16000, chunk_duration=0.2, log=None):
        self.on_audio = on_audio
        self.sample_rate = sample_rate
        self.chunk_duration = chunk_duration
        self._log = log
        self._running = False
        self._thread = None
        self._process = None

    def start(self):
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._record, daemon=True, name="pulseaudio-audio-recorder")
        self._thread.start()

    def _record(self):
        try:
            self._process = subprocess.Popen(
                ["parec", "--device=meetbot_speakers.monitor", "--format=s16le",
                 f"--rate={self.sample_rate}", "--channels=1", "--raw"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            if self._log:
                self._log("Capturing meeting playback from PulseAudio")
            frames = max(1, int(self.sample_rate * self.chunk_duration))
            while self._running and self._process.stdout:
                chunk = self._process.stdout.read(frames * 2)
                if not chunk:
                    break
                self.on_audio(chunk, None)
            if self._running and self._process.poll() not in (None, 0):
                detail = (self._process.stderr.read(1000) if self._process.stderr else b"").decode(errors="replace")
                raise RuntimeError(detail or "parec stopped")
        except Exception as exc:
            if self._running:
                self.on_audio(None, str(exc))
        finally:
            self._running = False

    def stop(self):
        self._running = False
        if self._process and self._process.poll() is None:
            self._process.terminate()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=5)
        if self._process:
            try:
                self._process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self._process.kill()
                self._process.wait(timeout=2)
        self._thread = self._process = None


class PulseAudioSpeaker:
    """Plays generated speech into Chrome's virtual microphone source."""

    def __init__(self):
        self._process = None
        self._sample_rate = None
        self._lock = threading.Lock()

    def play(self, audio: bytes, sample_rate: int, channels: int = 1):
        if not audio:
            return
        with self._lock:
            if self._process is None or self._process.poll() is not None:
                self._sample_rate = sample_rate
                self._process = subprocess.Popen(
                    ["pacat", "--playback", "--device=meetbot_tts", "--format=s16le",
                     f"--rate={sample_rate}", f"--channels={channels}", "--raw"],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            if self._sample_rate != sample_rate:
                raise RuntimeError("Gemini Live changed its audio sample rate during a response")
            self._process.stdin.write(audio)
            self._process.stdin.flush()

    def stop(self):
        with self._lock:
            if self._process:
                if self._process.stdin:
                    self._process.stdin.close()
                if self._process.poll() is None:
                    self._process.wait(timeout=3)
                self._process = None
