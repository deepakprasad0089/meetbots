import hashlib
import hmac
import os
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Depends, Header, HTTPException
from sqlalchemy.orm import Session as DB

from .db import SessionLocal, User

SECRET = os.environ.get("MR_SECRET", "dev-secret-change-me-use-a-long-random-value-in-production")
ALGO = "HS256"


def hash_password(pw: str) -> str:
    salt = os.urandom(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"{salt.hex()}:{h.hex()}"


def verify_password(pw: str, stored: str) -> bool:
    try:
        salt_hex, h_hex = stored.split(":")
        h = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt_hex), n=2**14, r=8, p=1)
        return hmac.compare_digest(h.hex(), h_hex)
    except Exception:
        return False


def make_token(user_id: int) -> str:
    exp = datetime.now(timezone.utc) + timedelta(days=7)
    return jwt.encode({"sub": str(user_id), "typ": "access", "exp": exp}, SECRET, algorithm=ALGO)


def make_browser_ticket(user_id: int) -> str:
    """Short-lived credential for the signed-in user's Google sign-in browser only."""
    exp = datetime.now(timezone.utc) + timedelta(minutes=20)
    return jwt.encode(
        {"sub": str(user_id), "typ": "browser_ticket", "exp": exp},
        SECRET,
        algorithm=ALGO,
    )


def browser_ticket_user_id(ticket: str) -> int | None:
    try:
        data = jwt.decode(ticket, SECRET, algorithms=[ALGO])
        if data.get("typ") != "browser_ticket":
            return None
        return int(data["sub"])
    except Exception:
        return None


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def current_user(authorization: str | None = Header(None), db: DB = Depends(get_db)) -> User:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(401, "Sign in to continue")
    try:
        data = jwt.decode(authorization[7:], SECRET, algorithms=[ALGO])
        if data.get("typ", "access") != "access":
            raise ValueError("Wrong token type")
        user = db.get(User, int(data["sub"]))
    except Exception:
        user = None
    if not user:
        raise HTTPException(401, "Your session expired. Sign in again")
    return user
