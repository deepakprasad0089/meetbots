import asyncio
import os
import unittest
from unittest.mock import MagicMock, Mock, patch
from pipecat.frames.frames import TextType
import numpy as np
from pipecat.frames.frames import (
    EndFrame,
    InputAudioRawFrame,
    InterimTranscriptionFrame,
    TTSAudioRawFrame,
    TTSTextFrame,
    TranscriptionFrame,
)
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.task import PipelineTask

from app import joiner, scheduler
from app.audio_recorder import float32_to_pcm16_bytes
from app.store import Session
from app.transcription.gemini_live import (
    DEFAULT_GEMINI_LIVE_MODEL,
    GeminiLiveTranscriber,
    _resolve_live_model,
    ensure_pcm16_bytes,
)


class AudioConversionTests(unittest.TestCase):
    def test_float32_mono_and_stereo_to_pcm16(self):
        mono = np.array([[0.0], [0.5], [-1.0]], dtype=np.float32)
        pcm_mono = float32_to_pcm16_bytes(mono)
        self.assertEqual(len(pcm_mono), 6)
        samples = np.frombuffer(pcm_mono, dtype="<i2")
        self.assertEqual(samples.tolist(), [0, 16383, -32767])

        stereo = np.array([[1.0, -1.0], [0.5, 0.5]], dtype=np.float32)
        pcm_stereo = float32_to_pcm16_bytes(stereo)
        self.assertEqual(len(pcm_stereo), 4)
        self.assertEqual(np.frombuffer(pcm_stereo, dtype="<i2").tolist(), [0, 16383])

    def test_ensure_pcm16_bytes_aligns_odd_length(self):
        self.assertEqual(ensure_pcm16_bytes(b"\x01\x02\x03"), b"\x01\x02")
        self.assertEqual(ensure_pcm16_bytes(b""), b"")


class ModelResolutionTests(unittest.TestCase):
    def test_transcribe_only_model_falls_back_to_live_llm_model(self):
        model, warning = _resolve_live_model("gemini-3.5-transcribe-live")
        self.assertEqual(model, DEFAULT_GEMINI_LIVE_MODEL)
        self.assertIsNotNone(warning)

    def test_multimodal_live_model_is_preserved(self):
        model, warning = _resolve_live_model("models/gemini-3.8-live")
        self.assertEqual(model, "models/gemini-3.8-live")
        self.assertIsNone(warning)


class PipecatTranscriberTests(unittest.TestCase):
    def setUp(self):
        self._orig_key = os.environ.get("GOOGLE_API_KEY")
        os.environ["GOOGLE_API_KEY"] = "test-key"

    def tearDown(self):
        if self._orig_key is None:
            os.environ.pop("GOOGLE_API_KEY", None)
        else:
            os.environ["GOOGLE_API_KEY"] = self._orig_key

    def test_upstream_and_downstream_transcription_events_deduplicated(self):
        events = []
        audio_out = []
        t = GeminiLiveTranscriber(
            on_transcript=events.append,
            model="models/gemini-3.8-live",
            meeting_id=42,
            enable_audio_output=True,
            on_audio_output=lambda a, sr, ch: audio_out.append((a, sr, ch)),
        )

        async def exercise():
            interim = InterimTranscriptionFrame(text="hel", user_id="", timestamp="2026-12-11T00:00:00Z")
            final1 = TranscriptionFrame(text="hello team", user_id="", timestamp="2026-12-11T00:00:01Z")
            final_dup_text = TranscriptionFrame(text="hello team", user_id="", timestamp="2026-12-11T00:00:02Z")
            tts = TTSTextFrame(
    text="Hi everyone",
    text_type=TextType.SENTENCE,
)
            tts_audio = TTSAudioRawFrame(audio=b"\x01\x00", sample_rate=24000, num_channels=1)

            await t._handle_upstream_frame(interim)
            await t._handle_upstream_frame(final1)
            await t._handle_upstream_frame(final1)  # duplicate frame id
            await t._handle_upstream_frame(final_dup_text)  # duplicate adjacent text
            await t._handle_downstream_frame(tts)
            await t._handle_downstream_frame(tts)  # duplicate frame id
            await t._handle_downstream_frame(tts_audio)

        asyncio.run(exercise())

        self.assertEqual([e["type"] for e in events], ["interim", "final", "assistant"])
        self.assertEqual(events[0]["meeting_id"], 42)
        self.assertFalse(events[0]["is_final"])
        self.assertEqual(events[1]["text"], "hello team")
        self.assertTrue(events[1]["is_final"])
        self.assertEqual(events[2]["speaker"], "Agent")
        self.assertEqual(audio_out, [(b"\x01\x00", 24000, 1)])

    def test_queue_backpressure_drops_oldest_and_bounds_memory(self):
        events = []
        t = GeminiLiveTranscriber(on_transcript=events.append, max_queue_size=2)

        async def exercise():
            t._running = True
            t._audio_queue = asyncio.Queue(maxsize=2)
            t._enqueue_audio_on_loop(b"aa")
            t._enqueue_audio_on_loop(b"bb")
            t._enqueue_audio_on_loop(b"cc")
            items = [t._audio_queue.get_nowait(), t._audio_queue.get_nowait()]
            return items

        items = asyncio.run(exercise())
        self.assertEqual(items, [b"bb", b"cc"])
        self.assertTrue(any(e["type"] == "warning" for e in events))

    def test_pipecat_pipeline_processes_input_audio_raw_frame_and_shuts_down(self):
        events = []
        t = GeminiLiveTranscriber(on_transcript=events.append, model="models/gemini-3.8-live", meeting_id=7)

        fake_llm = MagicMock()
        fake_llm._ready_for_realtime_input = True

        queued_frames = []

        class FakeTask:
            def __init__(self, pipeline, params):
                self.pipeline = pipeline
                self.params = params
                self.handlers = {}

            def event_handler(self, name):
                def wrap(fn):
                    self.handlers[name] = fn
                    return fn
                return wrap

            async def queue_frame(self, frame):
                queued_frames.append(frame)

            async def cancel(self):
                pass

        async def exercise():
            t._loop = asyncio.get_running_loop()
            t._audio_queue = asyncio.Queue(maxsize=10)
            t._llm = fake_llm
            t._task = FakeTask(Pipeline([]), None)
            t._running = True

            feeder = asyncio.create_task(t._audio_feeder())
            t._enqueue_audio_on_loop(b"\x01\x00\x02\x00")
            await asyncio.sleep(0.1)
            t._running = False
            t._enqueue_audio_on_loop  # loop closing
            t._audio_queue.put_nowait(None)
            await feeder

        asyncio.run(exercise())
        audio_frames = [f for f in queued_frames if isinstance(f, InputAudioRawFrame)]
        self.assertEqual(len(audio_frames), 1)
        self.assertEqual(audio_frames[0].audio, b"\x01\x00\x02\x00")
        self.assertEqual(audio_frames[0].sample_rate, 16000)
        self.assertEqual(audio_frames[0].num_channels, 1)

    def test_build_llm_service_configures_context_compression_and_pipeline(self):
        t = GeminiLiveTranscriber(on_transcript=lambda _: None, model="models/gemini-3.8-live")
        llm = t._build_llm_service()
        pipeline = Pipeline([llm])
        task = PipelineTask(pipeline)
        self.assertIsNotNone(llm)
        self.assertTrue(task is not None)
        self.assertTrue(llm._settings.context_window_compression.enabled)


class StoreAndLifecycleTests(unittest.TestCase):
    def test_session_transcript_dedup_bounds_and_report(self):
        s = Session(
            meeting_url="https://meet.google.com/abc-defg-hij",
            display_name="Agent",
            lobby_timeout_s=60,
            max_duration_s=60,
            headless=True,
            meeting_id=99,
        )
        self.assertTrue(s.add_transcript("hel", is_final=False))
        self.assertIsNotNone(s.to_dict()["interim_transcript"])
        self.assertTrue(s.add_transcript("hello world", is_final=True))
        self.assertFalse(s.add_transcript("hello world", is_final=True))
        self.assertIsNone(s.to_dict()["interim_transcript"])

        for i in range(10):
            s.add_transcript(f"line {i}", is_final=True, max_segments=5)
        self.assertEqual(len(s.transcript), 5)
        report = s.build_report()
        self.assertEqual(len(report["transcript"]), 5)
        self.assertEqual(s.transcript[-1]["meeting_id"], 99)

    def test_watch_starts_and_stops_pipecat_and_recorder_cleanly(self):
        s = Session(
            meeting_url="https://meet.google.com/abc-defg-hij",
            display_name="Agent",
            lobby_timeout_s=60,
            max_duration_s=60,
            headless=True,
            meeting_id=123,
        )

        leave_btn = Mock()
        # First poll: in_call=True; second poll: s.stop is set -> returns left_by_user
        leave_counts = [1, 1]

        def count_side_effect():
            if len(leave_counts) == 1:
                s.stop.set()
            return leave_counts.pop(0) if leave_counts else 0

        leave_btn.count.side_effect = count_side_effect
        leave_btn.first = leave_btn

        page = Mock()
        page.get_by_role.return_value = leave_btn
        page.screenshot.return_value = b"jpg"
        page.locator.return_value.inner_text.return_value = ""

        created = {}

        class FakeTranscriber:
            def __init__(self, on_transcript, meeting_id=None, sample_rate=16000):
                self.on_transcript = on_transcript
                self.meeting_id = meeting_id
                self.started = False
                self.stopped = False
                self.submitted = []
                self.interrupted = 0
                created["transcriber"] = self

            def start(self):
                self.started = True
                self.on_transcript({"type": "status", "text": "Pipecat Gemini Live connected"})
                self.on_transcript({"type": "interim", "text": "hi", "speaker": "Participant"})
                self.on_transcript({"type": "final", "text": "hi everyone", "speaker": "Participant"})

            def submit_audio(self, data):
                self.submitted.append(data)

            def handle_interruption(self):
                self.interrupted += 1

            def stop(self):
                self.stopped = True

        class FakeRecorder:
            def __init__(self, on_audio, sample_rate=16000, chunk_duration=0.2, log=None):
                self.on_audio = on_audio
                self.started = False
                self.stopped = False
                created["recorder"] = self

            def start(self):
                self.started = True
                self.on_audio(b"\x01\x00\x02\x00", None)
                self.on_audio(None, "device reset")

            def stop(self):
                self.stopped = True

        tracker = Mock()
        tracker.current_speaker = None
        tracker.poll = Mock()
        tracker.poll_active_speaker = Mock()
        tracker.start = Mock()
        tracker.stop = Mock()

        with patch.object(joiner, "GeminiLiveTranscriber", FakeTranscriber), \
             patch.object(joiner, "WindowsAudioRecorder", FakeRecorder), \
             patch.object(joiner, "ParticipantTracker", return_value=tracker) as tracker_cls, \
             patch.object(joiner.time, "sleep", lambda *_: None):
            reason = joiner._watch(page, s)

        self.assertEqual(reason, "left_by_user")
        self.assertTrue(created["transcriber"].started)
        self.assertTrue(created["transcriber"].stopped)
        self.assertEqual(created["transcriber"].meeting_id, 123)
        self.assertEqual(created["transcriber"].submitted, [b"\x01\x00\x02\x00"])
        self.assertEqual(created["transcriber"].interrupted, 1)
        self.assertTrue(created["recorder"].started)
        self.assertTrue(created["recorder"].stopped)
        tracker_cls.return_value.stop.assert_called_once()
        self.assertEqual(len(s.transcript), 1)
        self.assertEqual(s.transcript[0]["text"], "hi everyone")
        self.assertEqual(s.transcript[0]["meeting_id"], 123)


if __name__ == "__main__":
    unittest.main()
