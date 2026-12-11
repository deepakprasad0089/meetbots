from __future__ import annotations

import os
from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Index, Integer, String, Text, create_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

database_url = os.environ.get("MR_DATABASE_URL", "sqlite:///./data.db")
engine = create_engine(database_url, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(engine, expire_on_commit=False)


def utcnow() -> datetime:
    """Naive UTC. SQLite has no tz support, so everything in the DB is UTC."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(100))
    account_type: Mapped[str] = mapped_column(String(20))  # person | organisation
    org_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    password_hash: Mapped[str] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Agent(Base):
    __tablename__ = "agents"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    name: Mapped[str] = mapped_column(String(80))
    mode: Mapped[str] = mapped_column(String(20))  # interviewer | business; general is legacy
    role: Mapped[str] = mapped_column(String(200))
    # Kept internally for old SQLite databases; these settings are no longer exposed or used.
    avatar: Mapped[str] = mapped_column(Text, default="preset:0")
    instructions: Mapped[str] = mapped_column(Text, default="")
    can_speak: Mapped[bool] = mapped_column(Boolean, default=True)
    disclosure: Mapped[str] = mapped_column(Text, default="")
    doc_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    doc_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class PdfChunk(Base):
    __tablename__ = "agent_pdf_chunks"
    __table_args__ = (Index("ix_agent_pdf_chunks_owner_agent", "user_id", "agent_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    agent_id: Mapped[int] = mapped_column(ForeignKey("agents.id"), index=True)
    page: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Meeting(Base):
    __tablename__ = "meetings"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    agent_id: Mapped[int] = mapped_column(ForeignKey("agents.id"), index=True)
    title: Mapped[str] = mapped_column(String(120))
    meeting_url: Mapped[str] = mapped_column(String(300))
    start_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    duration_minutes: Mapped[int] = mapped_column(Integer)
    specific_instructions: Mapped[str] = mapped_column(Text, default="")
    behavior: Mapped[str] = mapped_column(String(20), default="active")  # active | listen_only
    # scheduled | running | completed | failed | missed | cancelled
    status: Mapped[str] = mapped_column(String(20), default="scheduled", index=True)
    session_id: Mapped[str | None] = mapped_column(String(20), nullable=True)
    exit_reason: Mapped[str | None] = mapped_column(String(40), nullable=True)
    log: Mapped[list | None] = mapped_column(JSON, nullable=True)
    report: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # filled from Phase 4 on
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


def init_db() -> None:
    Base.metadata.create_all(engine)
    with engine.begin() as conn:  # preserve older databases created before avatar support
        cols = [row[1] for row in conn.exec_driver_sql("PRAGMA table_info(agents)")]
        if "avatar" not in cols:
            conn.exec_driver_sql("ALTER TABLE agents ADD COLUMN avatar TEXT DEFAULT 'preset:0'")
