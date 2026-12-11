import unittest
from unittest.mock import MagicMock, patch

from app.meeting_summarizer import (
    format_transcript,
    parse_summary_response,
    summarize_transcript,
)


class MeetingSummarizerTests(unittest.TestCase):
    def test_format_transcript_skips_empty_text(self):
        text = format_transcript([
            {"speaker": "Alice", "text": "We chose option A."},
            {"speaker": "Bob", "text": "  "},
            {"speaker": "Bob", "text": "I will send the notes."},
        ])
        self.assertEqual(text, "Alice: We chose option A.\nBob: I will send the notes.")

    def test_parse_summary_response_normalizes_lists(self):
        result = parse_summary_response(
            '{"summary":"The team aligned on option A.","decisions":["Chose option A."],'
            '"action_items":["Bob will send notes."]}'
        )
        self.assertEqual(result["summary"], "The team aligned on option A.")
        self.assertEqual(result["decisions"], ["Chose option A."])
        self.assertEqual(result["action_items"], ["Bob will send notes."])

    def test_empty_transcript_does_not_call_api(self):
        with patch("app.meeting_summarizer.genai.Client") as client:
            result = summarize_transcript([])

        self.assertEqual(result, {"summary": None, "decisions": [], "action_items": []})
        client.assert_not_called()

    def test_summarize_transcript_parses_model_response(self):
        response = MagicMock()
        response.text = (
            '{"summary":"Project launch was discussed.","decisions":["Launch Friday."],'
            '"action_items":["Alice to prepare the checklist."]}'
        )
        client = MagicMock()
        client.models.generate_content.return_value = response

        with patch.dict("os.environ", {"GOOGLE_API_KEY": "test-key"}), patch(
            "app.meeting_summarizer.genai.Client",
            return_value=client,
        ):
            result = summarize_transcript([
                {"speaker": "Alice", "text": "We will launch Friday."},
                {"speaker": "Bob", "text": "I can prepare the checklist."},
            ])

        self.assertEqual(result["summary"], "Project launch was discussed.")
        self.assertEqual(result["decisions"], ["Launch Friday."])
        self.assertEqual(result["action_items"], ["Alice to prepare the checklist."])


if __name__ == "__main__":
    unittest.main()
