"""Windows loopback audio capture for Google Meet meetings."""
from __future__ import annotations

import threading
from typing import Callable

import numpy as np
import soundcard as sc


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
