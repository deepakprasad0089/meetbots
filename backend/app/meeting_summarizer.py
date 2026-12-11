"""Generate meeting notes from a finalized transcript."""
from __future__ import annotations

import json
import os
from typing import Any

from google import genai
from google.genai import types


DEFAULT_SUMMARY_MODEL = "gemini-3.5-flash-lite"
MAX_TRANSCRIPT_CHARS = 60_000

JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "decisions": {
            "type": "array",
            "items": {"type": "string"},
        },
        "action_items": {
            "type": "array",
            "items": {"type": "string"},
        },
    },
    "required": ["summary", "decisions", "action_items"],
}


def format_transcript(transcript: list[dict[str, Any]]) -> str:
    """Convert report transcript entries into text for the summarizer."""
    lines = []
    for entry in transcript:
        speaker = str(entry.get("speaker") or "Participant").strip()
        text = str(entry.get("text") or "").strip()
        if text:
            lines.append(f"{speaker}: {text}")
    return "\n".join(lines)[-MAX_TRANSCRIPT_CHARS:]


def summarize_transcript(
    transcript: list[dict[str, Any]],
    *,
    model: str | None = None,
) -> dict[str, Any]:
    """Summarize a transcript into a summary, decisions, and action items."""
    formatted = format_transcript(transcript)
    if not formatted:
        return {"summary": None, "decisions": [], "action_items": []}

    api_key = os.environ.get("GOOGLE_API_KEY")
    if not api_key:
        raise RuntimeError("GOOGLE_API_KEY is not set")

    client = genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(timeout=90_000),
    )
    prompt = (
        "Create accurate meeting notes from this transcript.\n"
        "- Use only information present in the transcript.\n"
        "- Do not invent speakers, decisions, owners, or deadlines.\n"
        "- Keep the summary concise and useful.\n"
        "- Put agreed decisions in decisions.\n"
        "- Put concrete follow-up tasks in action_items.\n"
        "- Return valid JSON only.\n\n"
        f"Transcript:\n{formatted}"
    )

    response = client.models.generate_content(
        model=model or os.environ.get("MEETING_SUMMARY_MODEL") or DEFAULT_SUMMARY_MODEL,
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_json_schema=JSON_SCHEMA,
        ),
    )

    return parse_summary_response(response.text)


def parse_summary_response(text: str | None) -> dict[str, Any]:
    """Parse and normalize Gemini's JSON response."""
    if not text:
        raise ValueError("Gemini returned an empty summary response")

    data = json.loads(text)
    summary = data.get("summary")
    decisions = data.get("decisions")
    action_items = data.get("action_items")

    if not isinstance(summary, str) or not summary.strip():
        raise ValueError("Gemini summary was missing")
    if not isinstance(decisions, list) or not all(isinstance(item, str) for item in decisions):
        raise ValueError("Gemini decisions were invalid")
    if not isinstance(action_items, list) or not all(isinstance(item, str) for item in action_items):
        raise ValueError("Gemini action items were invalid")

    return {
        "summary": summary.strip(),
        "decisions": [item.strip() for item in decisions if item.strip()],
        "action_items": [item.strip() for item in action_items if item.strip()],
    }