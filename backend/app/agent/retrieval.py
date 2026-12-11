"""Small, tenant-scoped text retrieval for an agent's uploaded PDF."""
from __future__ import annotations

import re

from sqlalchemy.orm import Session

from ..db import Agent


def _chunks(text: str, size: int = 900, overlap: int = 120) -> list[str]:
    words = text.split()
    chunks: list[str] = []
    start = 0
    while start < len(words):
        end = min(len(words), start + size // 6)
        chunks.append(" ".join(words[start:end]))
        if end == len(words):
            break
        start = max(start + 1, end - overlap // 6)
    return chunks


def search_pdf(db: Session, user_id: int, agent_id: int, query: str, limit: int = 4) -> list[str]:
    """Return the best matching passages, checking both owner and agent IDs."""
    agent = db.query(Agent).filter(Agent.id == agent_id, Agent.user_id == user_id).first()
    if not agent or not agent.doc_text:
        return []

    terms = {
        token.lower()
        for token in re.findall(r"[\w'-]{3,}", query)
        if token.lower() not in {"what", "when", "where", "which", "would", "could", "please", "tell", "about"}
    }
    scored = []
    for position, chunk in enumerate(_chunks(agent.doc_text)):
        words = set(re.findall(r"[\w'-]{3,}", chunk.lower()))
        score = len(terms & words)
        if score:
            scored.append((score, position, chunk))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [chunk for _, _, chunk in scored[:limit]]
