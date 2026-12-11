import asyncio
import os
import queue
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from pipecat.frames.frames import TTSAudioRawFrame, TTSSpeakFrame, TTSStoppedFrame
from pipecat.processors.frame_processor import FrameDirection

from app.agent import graph, voice


class AgentGraphTests(unittest.TestCase):
    def test_graph_does_not_generate_a_reply_without_invocation(self):
        result = asyncio.run(
            graph.reply_graph.ainvoke(
                {
                    "agent_name": "Test",
                    "question": "We are testing the agent today.",
                    "mode": "general",
                }
            )
        )

        self.assertFalse(result["invoked"])
        self.assertNotIn("answer", result)

    def test_invoked_graph_generates_text_without_live_api_call(self):
        generated_text = "Hello. Please introduce yourself."
        generate_content = AsyncMock(return_value=SimpleNamespace(text=generated_text))
        client = SimpleNamespace(
            aio=SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))
        )
        state = {
            "agent_name": "Test",
            "role": "Python interviewer",
            "mode": "interviewer",
            "question": "Hello Test",
            "interview_active": True,
            "interview_turn": 0,
            "passages": [],
        }

        with patch.dict(os.environ, {"GOOGLE_API_KEY": "test-key"}), patch.object(
            graph.genai, "Client", return_value=client
        ):
            result = asyncio.run(graph._respond(state))

        self.assertEqual(result["answer"], generated_text)
        self.assertEqual(generate_content.await_count, 1)
        self.assertEqual(generate_content.await_args.kwargs["contents"].splitlines()[0], "You are Test, a spoken participant in a live meeting.")


class PipecatVoiceTests(unittest.TestCase):
    def test_speaker_uses_verbatim_gemini_tts_model(self):
        speaker = voice.GeminiTTSSpeaker()
        real_tts_service = voice.GeminiTTSService
        mocked_service_class = Mock()
        mocked_service_class.Settings = real_tts_service.Settings
        with patch.dict(
            os.environ,
            {
                "GOOGLE_API_KEY": "test-key",
                "MR_TTS_MODEL": "gemini-3.8-flash-lite-tts",
                "MR_TTS_VOICE": "Kore",
            },
        ), patch.object(voice, "GeminiTTSService", mocked_service_class):
            speaker._build_service()

        kwargs = mocked_service_class.call_args.kwargs
        self.assertTrue(kwargs["use_genai"])
        self.assertEqual(kwargs["api_key"], "test-key")
        self.assertEqual(kwargs["settings"].model, "gemini-3.8-flash-lite-tts")
        self.assertEqual(kwargs["settings"].voice, "Kore")

    def test_graph_text_is_queued_for_the_pipecat_speaker(self):
        generate_content = AsyncMock(return_value=SimpleNamespace(text="Welcome to the interview."))
        client = SimpleNamespace(
            aio=SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))
        )
        speaker = voice.GeminiTTSSpeaker()
        speaker._running = True  # Exercise the queue contract without opening a Gemini connection.

        with patch.dict(os.environ, {"GOOGLE_API_KEY": "test-key"}), patch.object(
            graph.genai, "Client", return_value=client
        ):
            result = asyncio.run(
                graph._respond(
                    {
                        "agent_name": "Test",
                        "mode": "interviewer",
                        "question": "Hello Test",
                        "interview_active": True,
                        "interview_turn": 0,
                    }
                )
            )

        self.assertTrue(speaker.speak(result["answer"]))
        self.assertEqual(speaker._texts.get_nowait(), "Welcome to the interview.")

    def test_pipecat_audio_frame_is_played_and_completion_reported(self):
        playback = Mock()
        on_audio = Mock()
        on_done = Mock()
        sink = voice._AudioSink(playback, on_audio, on_done)

        async def discard_frame(_frame, _direction):
            return None

        sink.push_frame = discard_frame

        async def process_frames():
            await sink.process_frame(
                TTSAudioRawFrame(audio=b"\x01\x00\x02\x00", sample_rate=24000, num_channels=1),
                FrameDirection.DOWNSTREAM,
            )
            await sink.process_frame(TTSStoppedFrame(), FrameDirection.DOWNSTREAM)

        asyncio.run(process_frames())

        playback.play.assert_called_once_with(b"\x01\x00\x02\x00", 24000, 1)
        on_audio.assert_called_once_with(4, 24000)
        on_done.assert_called_once_with()

    def test_speaker_feeds_the_exact_graph_text_to_gemini_tts(self):
        speaker = voice.GeminiTTSSpeaker()
        speaker._running = True
        speaker._task = SimpleNamespace(queue_frame=AsyncMock())
        exact_text = "Could you explain what LangChain does?"
        speaker._texts.put_nowait(exact_text)
        speaker._texts.put_nowait(None)

        asyncio.run(speaker._feed())

        speaker._task.queue_frame.assert_awaited_once()
        frame = speaker._task.queue_frame.await_args.args[0]
        self.assertIsInstance(frame, TTSSpeakFrame)
        self.assertEqual(frame.text, exact_text)

    def test_speech_queue_is_bounded_and_reports_overflow(self):
        errors = []
        speaker = voice.GeminiTTSSpeaker(on_error=errors.append)
        speaker._running = True
        speaker._texts = queue.Queue(maxsize=1)

        self.assertTrue(speaker.speak("first"))
        self.assertFalse(speaker.speak("second"))
        self.assertEqual(speaker._texts.get_nowait(), "first")
        self.assertEqual(errors, ["Speech queue full; response was skipped"])

    def test_audio_log_reports_total_bytes_for_the_spoken_response(self):
        audio_reports = []
        speaker = voice.GeminiTTSSpeaker(on_audio=lambda size, rate: audio_reports.append((size, rate)))

        speaker._report_audio(2, 24000)
        speaker._report_audio(4096, 24000)
        speaker._report_done()

        self.assertEqual(audio_reports, [(4098, 24000)])


if __name__ == "__main__":
    unittest.main()
