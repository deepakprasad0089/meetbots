"""Pipecat + Gemini Live integration for real-time Google Meet transcription."""
from __future__ import annotations

import asyncio
from collections import deque
from datetime import datetime, timezone
import os
import threading
from typing import Any, Callable
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.frames.frames import (
    EndFrame,
    ErrorFrame,
    Frame,
    InputAudioRawFrame,
    InterimTranscriptionFrame,
    InterruptionFrame,
        TranscriptionFrame,
)
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.runner import PipelineRunner
from pipecat.pipeline.task import PipelineParams, PipelineTask
from pipecat.processors.audio.vad_processor import VADProcessor
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.services.google.gemini_live.stt import GeminiSTTService

PASSIVE_TRANSCRIPTION_INSTRUCTION = (
    "You are a passive meeting transcription observer. Listen to the meeting audio "
    "and do not speak or generate audio responses unless explicitly instructed."
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def ensure_pcm16_bytes(audio_bytes: bytes) -> bytes:
    """Ensure raw audio buffer is aligned to 16-bit PCM sample boundaries."""
    if not audio_bytes:
        return b""
    remainder = len(audio_bytes) % 2
    if remainder:
        return audio_bytes[:-remainder]
    return audio_bytes


class _TranscriptSink(FrameProcessor):
    """Last processor in the pipeline: hands STT results to the transcriber.

    Transcription frames are pushed *downstream* by the STT service. PipelineTask's
    ``on_frame_reached_*`` events only fire for frame types registered through
    ``set_reached_downstream_filter`` (empty by default), so they never see them.
    A processor placed inside the pipeline always does.
    """

    def __init__(self, on_frame, **kwargs):
        super().__init__(**kwargs)
        self._on_frame = on_frame

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, (InterimTranscriptionFrame, TranscriptionFrame)):
            try:
                await self._on_frame(frame)
            except Exception as exc:  # never break the pipeline from a callback
                print(f"[TRANSCRIPT SINK] error: {exc!r}", flush=True)
        await self.push_frame(frame, direction)


class GeminiLiveTranscriber:
    """Streams 16-bit mono PCM audio through Pipecat to Gemini Live STT."""

    def __init__(
        self,
        on_transcript: Callable[[dict[str, Any]], None],
        model: str | None = None,
        *,
        meeting_id: int | str | None = None,
        sample_rate: int = 16000,
        num_channels: int = 1,
        system_instruction: str | None = None,
        enable_audio_output: bool = False,
        on_audio_output: Callable[[bytes, int, int], None] | None = None,
        max_queue_size: int = 100,
    ):
        self.api_key = os.environ["GOOGLE_API_KEY"]
        self.model = (model or "").strip() or None
        self._model_warning = None

        self.on_transcript = on_transcript
        self.meeting_id = meeting_id
        self.sample_rate = sample_rate
        self.num_channels = num_channels
        self.system_instruction = system_instruction or PASSIVE_TRANSCRIPTION_INSTRUCTION
        self.enable_audio_output = enable_audio_output
        self.on_audio_output = on_audio_output
        self.max_queue_size = max_queue_size

        self._running = False
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._error: str | None = None

        self._loop: asyncio.AbstractEventLoop | None = None
        self._audio_queue: asyncio.Queue[bytes | None] | None = None
        self._task: PipelineTask | None = None
        self._stt: GeminiSTTService | None = None

        # Bounded deduplication buffers to prevent duplicate events and unbounded memory growth.
        self._seen_frame_ids: deque[int] = deque(maxlen=500)
        self._seen_frame_id_set: set[int] = set()
        self._last_final_key: tuple[str, str] | None = None
        self._queue_full_warnings = 0
        self._submitted_chunk_count = 0

    def _emit(self, event: dict[str, Any]) -> None:
        payload = {
            "meeting_id": self.meeting_id,
            "timestamp": event.get("timestamp") or _utc_now_iso(),
            **event,
        }
        try:
            self.on_transcript(payload)
        except Exception as exc:
            print(f"[TRANSCRIBER] on_transcript callback failed: {exc!r}", flush=True)

    def _remember_frame(self, frame: Frame) -> bool:
        """Return True if this frame has not been processed yet."""
        frame_id = getattr(frame, "id", None)
        if frame_id is None:
            return True
        if frame_id in self._seen_frame_id_set:
            return False
        if len(self._seen_frame_ids) == self._seen_frame_ids.maxlen:
            evicted = self._seen_frame_ids[0]
            self._seen_frame_id_set.discard(evicted)
        self._seen_frame_ids.append(frame_id)
        self._seen_frame_id_set.add(frame_id)
        return True

    def _enqueue_audio_on_loop(self, pcm_bytes: bytes) -> None:
        if not self._running or self._audio_queue is None:
            return
        try:
            self._audio_queue.put_nowait(pcm_bytes)
        except asyncio.QueueFull:
            # Drop the oldest buffered chunk under backpressure so memory stays bounded
            # and the newest live speech is preserved.
            try:
                self._audio_queue.get_nowait()
                self._audio_queue.put_nowait(pcm_bytes)
            except (asyncio.QueueEmpty, asyncio.QueueFull):
                pass
            self._queue_full_warnings += 1
            if self._queue_full_warnings == 1 or self._queue_full_warnings % 25 == 0:
                self._emit({
                    "type": "warning",
                    "text": "Audio queue full; dropping oldest audio chunk",
                })

    def submit_audio(self, audio_bytes: bytes | None) -> None:
        """Thread-safe entry point for submitting 16-bit mono PCM audio chunks."""
        if not self._running or not audio_bytes or self._loop is None:
            return
        pcm_bytes = ensure_pcm16_bytes(audio_bytes)
        if not pcm_bytes:
            return
        # print(
        #     f"[AUDIO CHUNK] submitted={len(pcm_bytes)} bytes "
        #     f"({len(pcm_bytes) // 2} samples)",
        #     flush=True,
        # )
        try:
            self._loop.call_soon_threadsafe(self._enqueue_audio_on_loop, pcm_bytes)
        except RuntimeError:
            # Event loop already closed during shutdown.
            pass

    def handle_interruption(self) -> None:
        """Flush buffered audio and notify the Pipecat pipeline of an interruption."""
        if not self._running or self._loop is None:
            return

        def _interrupt() -> None:
            if self._audio_queue is not None:
                while not self._audio_queue.empty():
                    try:
                        self._audio_queue.get_nowait()
                    except asyncio.QueueEmpty:
                        break
            if self._task is not None:
                self._loop.create_task(self._task.queue_frame(InterruptionFrame()))

        try:
            self._loop.call_soon_threadsafe(_interrupt)
        except RuntimeError:
            pass

    async def _handle_transcription_frame(self, frame: Frame) -> None:
        if isinstance(frame, InterimTranscriptionFrame):
            text = (frame.text or "").strip()
            if text:
                self._emit({
                    "type": "interim",
                    "speaker": "Participant",
                    "text": text,
                    "is_final": False,
                    "timestamp": frame.timestamp or _utc_now_iso(),
                })
        elif isinstance(frame, TranscriptionFrame):
            text = (frame.text or "").strip()
            if not text:
                return
            print(f"[TEXT]: {text}", flush=True)
            self._emit({
                "type": "final",
                "speaker": "Participant",
                "text": text,
                "is_final": True,
                "timestamp": frame.timestamp or _utc_now_iso(),
            })

    def _build_stt_service(self) -> GeminiSTTService:
        return GeminiSTTService(
            api_key=self.api_key,
            sample_rate=self.sample_rate,
            settings=GeminiSTTService.Settings(model=os.environ["MR_STT_MODEL"]),
        )

    async def _audio_feeder(self) -> None:
        assert self._audio_queue is not None
        assert self._task is not None
        assert self._stt is not None

        deadline = asyncio.get_running_loop().time() + 20
        while self._running and getattr(self._stt, "_session", None) is None:
            if self._error:
                self._ready.set()
                return
            if asyncio.get_running_loop().time() >= deadline:
                self._error = "Gemini STT connection timed out"
                self._ready.set()
                return
            await asyncio.sleep(0.05)

        if self._running and not self._error:
            self._ready.set()
            self._emit({
                "type": "status",
                "text": "Pipecat Gemini Live STT connected",
            })

        while self._running:
            chunk = await self._audio_queue.get()
            if chunk is None or not self._running:
                break
            self._submitted_chunk_count += 1
            if self._submitted_chunk_count == 1 or self._submitted_chunk_count % 25 == 0:
                print(
                    f"[PIPELINE AUDIO] queued chunk #{self._submitted_chunk_count}",
                    flush=True,
                )
            await self._task.queue_frame(
                InputAudioRawFrame(
                    audio=chunk,
                    sample_rate=self.sample_rate,
                    num_channels=self.num_channels,
                )
            )

    async def _run_pipeline(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._audio_queue = asyncio.Queue(maxsize=self.max_queue_size)

        if self._model_warning:
            self._emit({"type": "warning", "text": self._model_warning})

        stt = self._build_stt_service()
        self._stt = stt
        vad = VADProcessor(vad_analyzer=SileroVADAnalyzer())

        pipeline = Pipeline([vad, stt, _TranscriptSink(self._handle_transcription_frame)])
        task = PipelineTask(
            pipeline,
            params=PipelineParams(
                audio_in_sample_rate=self.sample_rate,
                enable_metrics=False,
                enable_usage_metrics=False,
            ),
        )
        self._task = task

        @task.event_handler("on_pipeline_error")
        async def on_pipeline_error(_task: PipelineTask, frame: ErrorFrame) -> None:
            err_text = str(getattr(frame, "error", frame))
            if not self._ready.is_set() and not self._error:
                self._error = err_text
                self._ready.set()
            self._emit({
                "type": "error",
                "text": err_text,
            })

        @task.event_handler("on_pipeline_finished")
        async def on_pipeline_finished(_task: PipelineTask, _frame: Frame) -> None:
            self._emit({
                "type": "status",
                "text": "Pipecat Gemini Live pipeline finished",
            })

        runner = PipelineRunner(handle_sigint=False)
        feeder_task = asyncio.create_task(self._audio_feeder(), name="pipecat-audio-feeder")
        try:
            await runner.run(task)
        finally:
            self._running = False
            if not feeder_task.done():
                if self._audio_queue is not None:
                    try:
                        self._audio_queue.put_nowait(None)
                    except asyncio.QueueFull:
                        pass
                feeder_task.cancel()
            await asyncio.gather(feeder_task, return_exceptions=True)

    def _worker(self) -> None:
        try:
            asyncio.run(self._run_pipeline())
        except Exception as exc:
            self._error = str(exc)
            self._emit({
                "type": "error",
                "text": str(exc),
            })
        finally:
            self._running = False
            self._ready.set()
            self._loop = None
            self._task = None
            self._stt = None
            self._audio_queue = None

    def start(self) -> None:
        if self._running:
            return

        self._running = True
        self._error = None
        self._ready.clear()

        self._thread = threading.Thread(
            target=self._worker,
            daemon=True,
            name="pipecat-gemini-live",
        )
        self._thread.start()

        if not self._ready.wait(timeout=20):
            self.stop()
            raise RuntimeError("Pipecat Gemini Live connection timed out")

        if self._error:
            self.stop()
            raise RuntimeError(f"Pipecat Gemini Live connection failed: {self._error}")

    def stop(self) -> None:
        self._running = False
        loop = self._loop
        task = self._task
        audio_queue = self._audio_queue

        if loop and not loop.is_closed():
            def _shutdown() -> None:
                if audio_queue is not None:
                    while not audio_queue.empty():
                        try:
                            audio_queue.get_nowait()
                        except asyncio.QueueEmpty:
                            break
                    try:
                        audio_queue.put_nowait(None)
                    except asyncio.QueueFull:
                        pass
                if task is not None:
                    loop.create_task(task.queue_frame(EndFrame()))

            try:
                loop.call_soon_threadsafe(_shutdown)
            except RuntimeError:
                pass

        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=10)
            if self._thread.is_alive() and loop and not loop.is_closed() and task is not None:
                try:
                    fut = asyncio.run_coroutine_threadsafe(task.cancel(), loop)
                    fut.result(timeout=3)
                except Exception:
                    pass
                self._thread.join(timeout=3)

        self._thread = None
        self._seen_frame_ids.clear()
        self._seen_frame_id_set.clear()
        self._last_final_key = None
