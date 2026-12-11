"""Pipecat Gemini TTS renderer for LangGraph response text."""
from __future__ import annotations

import asyncio
import os
import queue
import threading

from pipecat.frames.frames import (
    EndFrame,
    ErrorFrame,
    Frame,
    TTSAudioRawFrame,
    TTSSpeakFrame,
    TTSStoppedFrame,
)
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.runner import PipelineRunner
from pipecat.pipeline.task import PipelineParams, PipelineTask
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.services.google.tts import GeminiTTSService

from ..audio_recorder import PulseAudioSpeaker


class _AudioSink(FrameProcessor):
    def __init__(self, speaker: PulseAudioSpeaker, on_audio, on_done, **kwargs):
        super().__init__(**kwargs)
        self.speaker = speaker
        self.on_audio = on_audio
        self.on_done = on_done

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, TTSAudioRawFrame):
            await asyncio.to_thread(self.speaker.play, frame.audio, frame.sample_rate, frame.num_channels)
            self.on_audio(len(frame.audio), frame.sample_rate)
        elif isinstance(frame, TTSStoppedFrame):
            self.on_done()
        await self.push_frame(frame, direction)


class GeminiTTSSpeaker:
    """One bounded Pipecat TTS pipeline per meeting."""

    def __init__(self, on_error=None, on_done=None, on_audio=None):
        self._texts: queue.Queue[str | None] = queue.Queue(maxsize=8)
        self._ready = threading.Event()
        self._thread = None
        self._loop = None
        self._task = None
        self._service = None
        self._running = False
        self._error = None
        self._on_error = on_error
        self._on_done = on_done
        self._on_audio = on_audio
        self._audio_bytes = 0
        self._audio_sample_rate = None
        self._audio_lock = threading.Lock()
        self._speaker = PulseAudioSpeaker()

    def _report_error(self, exc):
        if self._on_error:
            self._on_error(str(exc))

    def _report_done(self):
        with self._audio_lock:
            audio_bytes = self._audio_bytes
            sample_rate = self._audio_sample_rate
            self._audio_bytes = 0
            self._audio_sample_rate = None
        if self._on_audio and audio_bytes:
            self._on_audio(audio_bytes, sample_rate)
        if self._on_done:
            self._on_done()

    def _report_audio(self, size: int, sample_rate: int):
        with self._audio_lock:
            self._audio_bytes += size
            self._audio_sample_rate = sample_rate

    def _build_service(self):
        return GeminiTTSService(
            api_key=os.environ["GOOGLE_API_KEY"],
            settings=GeminiTTSService.Settings(
                model=os.environ.get("MR_TTS_MODEL", "gemini-3.8-flash-lite-tts"),
                voice=os.environ.get("MR_TTS_VOICE", "Kore"),
            ),
            use_genai=True,
        )

    async def _feed(self):
        while self._running:
            try:
                text = self._texts.get_nowait()
            except queue.Empty:
                await asyncio.sleep(0.05)
                continue
            if text is None or not self._running:
                break
            await self._task.queue_frame(TTSSpeakFrame(text=text))

    async def _run(self):
        self._loop = asyncio.get_running_loop()
        self._service = self._build_service()
        pipeline = Pipeline([
            self._service,
            _AudioSink(self._speaker, self._report_audio, self._report_done),
        ])
        task = PipelineTask(pipeline, params=PipelineParams(enable_metrics=False, enable_usage_metrics=False))
        self._task = task

        @task.event_handler("on_pipeline_error")
        async def on_pipeline_error(_task: PipelineTask, frame: ErrorFrame):
            message = str(getattr(frame, "error", frame))
            self._error = message
            self._report_error(message)
            self._report_done()

        runner = PipelineRunner(handle_sigint=False)
        await runner.add_workers(task)

        @runner.event_handler("on_ready")
        async def on_runner_ready(_runner):
            self._ready.set()

        feeder = asyncio.create_task(self._feed())
        try:
            await runner.run()
        finally:
            self._running = False
            feeder.cancel()
            await asyncio.gather(feeder, return_exceptions=True)

    def _worker(self):
        try:
            asyncio.run(self._run())
        except Exception as exc:
            self._error = str(exc)
            self._ready.set()
            self._report_error(exc)
        finally:
            self._speaker.stop()
            self._running = False

    def start(self):
        if self._running:
            return
        if not os.environ.get("GOOGLE_API_KEY"):
            raise RuntimeError("Set GOOGLE_API_KEY to enable Gemini TTS speech")
        self._running = True
        self._error = None
        self._ready.clear()
        self._thread = threading.Thread(target=self._worker, daemon=True, name="gemini-tts-speaker")
        self._thread.start()
        if not self._ready.wait(timeout=30):
            self.stop()
            raise RuntimeError("Gemini TTS pipeline startup timed out")
        if self._error:
            self.stop()
            raise RuntimeError(self._error)

    def speak(self, text: str) -> bool:
        if self._running and text.strip():
            with self._audio_lock:
                self._audio_bytes = 0
                self._audio_sample_rate = None
            try:
                self._texts.put_nowait(text.strip())
                return True
            except queue.Full:
                self._report_error("Speech queue full; response was skipped")
        return False

    def stop(self):
        self._running = False
        try:
            self._texts.put_nowait(None)
        except queue.Full:
            pass
        if self._loop and not self._loop.is_closed() and self._task:
            self._loop.call_soon_threadsafe(lambda: asyncio.create_task(self._task.queue_frame(EndFrame())))
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=10)
        self._thread = None
