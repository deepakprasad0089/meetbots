"""Invocation-gated LangGraph response flow with MCP-backed PDF retrieval."""
from __future__ import annotations

import asyncio
import json
import os
import re
from typing import TypedDict

from google import genai
from google.genai import types
from langgraph.graph import END, START, StateGraph
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from ..db import SessionLocal
from .retrieval import embed_texts, search_pdf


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
    has_pdf: bool
    doc_name: str
    invoked: bool
    passages: list[dict]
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
    if not state.get("has_pdf"):
        return {"passages": []}
    query_embedding = await asyncio.to_thread(embed_texts, [state["question"]], "RETRIEVAL_QUERY")
    url = os.environ.get("MCP_SERVER_URL", "http://mcp:8001/mcp")
    try:
        async with streamablehttp_client(url) as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                result = await session.call_tool(
                    "search_agent_pdf",
                    {
                        "user_id": state["user_id"],
                        "agent_id": state["agent_id"],
                        "query": state["question"],
                        "query_embedding": query_embedding[0],
                    },
                )
        raw = "".join(item.text for item in result.content if getattr(item, "text", None))
        return {"passages": json.loads(raw) if raw else []}
    except Exception:
        # Keep local development usable without a separately running MCP container.
        with SessionLocal() as db:
            passages = search_pdf(
                db,
                state["user_id"],
                state["agent_id"],
                state["question"],
                query_embedding[0],
            )
        return {"passages": passages}


async def _respond(state: ReplyState) -> dict:
    client = genai.Client(api_key=os.environ["GOOGLE_API_KEY"])
    passages = state.get("passages", [])
    evidence = "\n\n".join(
        f"[PDF page {item['page']}] {item['text']}" if item.get("page") else item["text"]
        for item in passages
    ) or "No matching PDF passage was found."
    if state.get("mode") == "interviewer" and state.get("interview_active"):
        task = (
            "The candidate has just greeted you. Briefly introduce yourself and ask one clear first interview question."
            if state.get("interview_turn", 0) == 0
            else "Respond briefly to the candidate's latest answer, then ask exactly one relevant next interview question. "
                 "Keep the interview moving one question at a time."
        )
        task += (
            " Do not repeat a question already asked in the recent transcript. Use the attached PDF as the source "
            "for role requirements, candidate experience, and interview criteria when it contains relevant material. "
            "Ask questions grounded in that material; never claim the PDF says something absent from its passages."
        )
        task += " If the PDF has no relevant material, use the saved role and instructions to guide the interview."
    else:
        task = (
            "Give a concise, natural spoken answer (one to three sentences). The attached PDF is the primary source. "
            "When the answer uses a passage, cite its page number in a short spoken phrase. "
            "If it does not answer a question that is relevant to this business role, use Google Search for current "
            "information and name the source in your spoken answer. For unrelated questions, briefly say it is outside "
            "this assistant's business context. Never invent PDF content or present unsupported claims as fact."
        )

    prompt = f"""You are {state.get('agent_name', 'the meeting agent')}, a spoken participant in a live meeting.
Role: {state.get('role', '')}
Mode: {state.get('mode', 'interviewer')}
Agent instructions: {state.get('instructions', '')}
Meeting instructions: {state.get('meeting_instructions', '')}

The participant addressed you with this utterance: {state.get('question', '')}
Recent meeting transcript:
{state.get('transcript', '')}

PDF evidence retrieved for this specific user and agent:
Document: {state.get('doc_name', '')}
{evidence}

Task: {task}
Do not announce that you are an AI unless asked."""
    use_web = state.get("mode") == "business"
    config = None
    model = os.environ["MR_AGENT_MODEL"]
    if use_web:
        config = types.GenerateContentConfig(tools=[types.Tool(google_search=types.GoogleSearch())])
        model = os.environ["MR_WEB_MODEL"]
    try:
        response = await client.aio.models.generate_content(
            model=model,
            contents=prompt,
            config=config,
        )
    except Exception:
        if use_web:
            return {"answer": "I couldn't verify that from the PDF or a current web source just now. Please try again shortly."}
        raise
    answer = (response.text or "").strip()
    if use_web:
        candidate = (getattr(response, "candidates", None) or [None])[0]
        metadata = getattr(candidate, "grounding_metadata", None)
        sources = []
        for chunk in getattr(metadata, "grounding_chunks", None) or []:
            web = getattr(chunk, "web", None)
            title = getattr(web, "title", None)
            if title and title not in sources:
                sources.append(title)
        if sources:
            answer = f"{answer} Sources: {', '.join(sources[:3])}."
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
