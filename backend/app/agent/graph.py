"""Invocation-gated LangGraph response flow with MCP-backed PDF retrieval."""
from __future__ import annotations

import json
import os
import re
from typing import TypedDict

from google import genai
from langgraph.graph import END, START, StateGraph
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client


class ReplyState(TypedDict, total=False):
    user_id: int
    agent_id: int
    agent_name: str
    role: str
    mode: str
    instructions: str
    meeting_instructions: str
    question: str
    transcript: str
    interview_active: bool
    interview_turn: int
    invoked: bool
    passages: list[str]
    answer: str


def is_invoked(text: str, agent_name: str) -> bool:
    clean = (text or "").strip()
    if not clean:
        return False
    names = [agent_name, "bot", "assistant", "agent"]
    for name in names:
        name = name.strip()
        if not name:
            continue
        escaped = re.escape(name)
        # A greeting can invoke the agent on its own.
        if re.fullmatch(rf"(?:hey|hi|hello)\s+{escaped}[.!?]?", clean, re.I):
            return True
        # Otherwise require a direct address at the start, so mentioning "test"
        # or "agent" later in a sentence doesn't queue a response.
        if re.match(rf"^\s*(?:hey|hi|hello)\s+{escaped}\b\s*[,!:?]?\s+\S+", clean, re.I):
            return True
        if re.match(rf"^\s*{escaped}\s*[,!:?]\s*\S+", clean, re.I):
            return True
        if re.match(
            rf"^\s*{escaped}\s+(?:can|could|would|please|ask|tell|explain|give|start|begin|what|who|why|how|next|take|do|are|is|hello|hi)\b",
            clean,
            re.I,
        ):
            return True
    return False


def is_invocation_prefix(text: str, agent_name: str) -> bool:
    """Recognize a wake word that STT may emit as a separate final segment."""
    clean = re.sub(r"[\s,!:?.]+$", "", (text or "").strip()).lower()
    names = {agent_name.strip().lower(), "bot", "assistant", "agent"}
    return clean in names or any(clean == f"{greeting} {name}" for name in names for greeting in ("hey", "hi", "hello"))


async def _gate(state: ReplyState) -> dict:
    return {
        "invoked": state.get("interview_active", False)
        or is_invoked(state.get("question", ""), state.get("agent_name", "Agent"))
    }


async def _retrieve(state: ReplyState) -> dict:
    url = os.environ.get("MCP_SERVER_URL", "http://mcp:8001/mcp")
    async with streamablehttp_client(url) as (read_stream, write_stream, _):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            result = await session.call_tool(
                "search_agent_pdf",
                {
                    "user_id": state["user_id"],
                    "agent_id": state["agent_id"],
                    "query": state["question"],
                },
            )
    raw = "".join(item.text for item in result.content if getattr(item, "text", None))
    return {"passages": json.loads(raw) if raw else []}


async def _respond(state: ReplyState) -> dict:
    client = genai.Client(api_key=os.environ["GOOGLE_API_KEY"])
    evidence = "\n\n".join(state.get("passages", [])) or "No matching PDF passage was found."
    if state.get("mode") == "interviewer" and state.get("interview_active"):
        task = (
            "The candidate has just greeted you. Briefly introduce yourself and ask one clear first interview question."
            if state.get("interview_turn", 0) == 0
            else "Respond briefly to the candidate's latest answer, then ask exactly one relevant next interview question. "
                 "Keep the interview moving one question at a time."
        )
        task += " Do not repeat a question already asked in the recent transcript."
    else:
        task = "Give a concise, natural spoken answer (one to three sentences). Use the PDF when relevant."

    prompt = f"""You are {state.get('agent_name', 'the meeting agent')}, a spoken participant in a live meeting.
Role: {state.get('role', '')}
Mode: {state.get('mode', 'general')}
Agent instructions: {state.get('instructions', '')}
Meeting instructions: {state.get('meeting_instructions', '')}

The participant addressed you with this utterance: {state.get('question', '')}
Recent meeting transcript:
{state.get('transcript', '')}

PDF evidence retrieved for this agent:
{evidence}

Task: {task}
Use the PDF when relevant.
Do not invent facts from the PDF. If its evidence does not answer the question, say so briefly
and answer only from reliable general knowledge. Do not announce that you are an AI unless asked."""
    response = await client.aio.models.generate_content(
        model=os.environ.get("MR_AGENT_MODEL", "gemini-3.5-flash-lite"),
        contents=prompt,
    )
    answer = (response.text or "").strip()
    return {"answer": answer[:1500]}


def _build_graph():
    graph = StateGraph(ReplyState)
    graph.add_node("gate", _gate)
    graph.add_node("retrieve", _retrieve)
    graph.add_node("respond", _respond)
    graph.add_edge(START, "gate")
    graph.add_conditional_edges(
        "gate",
        lambda state: "retrieve" if state.get("invoked") else "end",
        {"retrieve": "retrieve", "end": END},
    )
    graph.add_edge("retrieve", "respond")
    graph.add_edge("respond", END)
    return graph.compile()


reply_graph = _build_graph()


async def create_reply(state: ReplyState) -> str:
    result = await reply_graph.ainvoke(state)
    return result.get("answer", "")
