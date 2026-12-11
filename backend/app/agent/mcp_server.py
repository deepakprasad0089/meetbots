"""Private MCP tools for reading an agent's own uploaded knowledge."""
from __future__ import annotations

import json

from mcp.server.fastmcp import FastMCP

from ..db import SessionLocal
from .retrieval import search_pdf

mcp = FastMCP("MeetBots knowledge", host="0.0.0.0", port=8001)


@mcp.tool()
def search_agent_pdf(user_id: int, agent_id: int, query: str) -> str:
    """Search the PDF attached to this user's agent and return relevant passages."""
    with SessionLocal() as db:
        passages = search_pdf(db, user_id, agent_id, query)
    return json.dumps(passages, ensure_ascii=False)


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
