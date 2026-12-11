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
        if re.match(rf"^\s*{escaped}\b", clean, re.I):
            return True
        if re.search(rf"\b(?:hey|hi|hello|okay|ok)\s+{escaped}\b", clean, re.I):
            return True
        if re.search(rf"\b{escaped}\s*[,!:?]", clean, re.I):
            return True
    return False


async def _gate(state: ReplyState) -> dict:
    return {"invoked": is_invoked(state.get("question", ""), state.get("agent_name", "Agent"))}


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

Give a concise, natural spoken answer (one to three sentences). Use the PDF when relevant.
Do not invent facts from the PDF. If its evidence does not answer the question, say so briefly
and answer only from reliable general knowledge. Do not announce that you are an AI unless asked."""
    response = await client.aio.models.generate_content(
        model=os.environ.get("MR_AGENT_MODEL", "gemini-3.5-flash"),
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
