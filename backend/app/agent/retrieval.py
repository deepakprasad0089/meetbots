"""Tenant-scoped embedding retrieval for PDFs attached to an agent."""
from __future__ import annotations

import asyncio
import math
import os
import re

from google import genai
from google.genai import types
from sqlalchemy import delete
from sqlalchemy.orm import Session

from ..db import Agent, PdfChunk


def chunks_by_page(pages: list[str], size: int = 900, overlap: int = 120) -> list[tuple[int, str]]:
    """Split page text while retaining source pages for grounded answers."""
    result: list[tuple[int, str]] = []
    for page_number, text in enumerate(pages, start=1):
        words = text.split()
        start = 0
        while start < len(words):
            end = min(len(words), start + size // 6)
            result.append((page_number, " ".join(words[start:end])))
            if end == len(words):
                break
            start = max(start + 1, end - overlap // 6)
    return result


def embed_texts(texts: list[str], task_type: str) -> list[list[float]]:
    if not texts:
        return []
    client = genai.Client(api_key=os.environ["GOOGLE_API_KEY"])
    model = os.environ["MR_EMBEDDING_MODEL"]
    vectors: list[list[float]] = []
    for start in range(0, len(texts), 50):
        response = client.models.embed_content(
            model=model,
            contents=texts[start : start + 50],
            config=types.EmbedContentConfig(task_type=task_type),
        )
        vectors.extend([list(item.values or []) for item in (response.embeddings or [])])
    if len(vectors) != len(texts) or any(not vector for vector in vectors):
        raise RuntimeError("The embedding service returned an incomplete result")
    return vectors


async def index_pdf(db: Session, user_id: int, agent_id: int, pages: list[str]) -> int:
    """Replace an agent's indexed PDF after all embeddings were created."""
    chunks = chunks_by_page(pages)
    vectors = await asyncio.to_thread(embed_texts, [text for _, text in chunks], "RETRIEVAL_DOCUMENT")
    db.execute(delete(PdfChunk).where(PdfChunk.user_id == user_id, PdfChunk.agent_id == agent_id))
    db.add_all(
        PdfChunk(user_id=user_id, agent_id=agent_id, page=page, text=text, embedding=vector)
        for (page, text), vector in zip(chunks, vectors)
    )
    return len(chunks)


def _cosine(left: list[float], right: list[float]) -> float:
    dot = sum(a * b for a, b in zip(left, right))
    norms = math.sqrt(sum(a * a for a in left)) * math.sqrt(sum(b * b for b in right))
    return dot / norms if norms else 0.0


def _legacy_keyword_search(text: str, query: str, limit: int) -> list[dict]:
    """Keep older, unindexed uploads usable until they are uploaded again."""
    terms = {token.lower() for token in re.findall(r"[\w'-]{3,}", query)}
    ranked = []
    for _, chunk in chunks_by_page([text]):
        words = set(re.findall(r"[\w'-]{3,}", chunk.lower()))
        score = len(terms & words)
        if score:
            ranked.append((score, chunk))
    ranked.sort(key=lambda item: item[0], reverse=True)
    return [{"page": None, "text": chunk, "score": score} for score, chunk in ranked[:limit]]


def search_pdf(
    db: Session,
    user_id: int,
    agent_id: int,
    query: str,
    query_embedding: list[float] | None = None,
    limit: int = 4,
) -> list[dict]:
    """Return semantic matches, always scoped to the user and their selected agent."""
    agent = db.query(Agent).filter(Agent.id == agent_id, Agent.user_id == user_id).first()
    if not agent or not agent.doc_text:
        return []

    chunks = db.query(PdfChunk).filter(
        PdfChunk.user_id == user_id,
        PdfChunk.agent_id == agent_id,
    ).all()
    if not chunks:
        return _legacy_keyword_search(agent.doc_text, query, limit)

    query_vector = query_embedding or embed_texts([query], "RETRIEVAL_QUERY")[0]
    min_score = float(os.environ["MR_RAG_MIN_SCORE"])
    ranked = sorted(
        ((_cosine(query_vector, row.embedding), row) for row in chunks),
        key=lambda item: item[0],
        reverse=True,
    )
    return [
        {"page": row.page, "text": row.text, "score": round(score, 4)}
        for score, row in ranked[:limit]
        if score >= min_score
    ]
