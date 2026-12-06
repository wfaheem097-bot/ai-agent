"""Conversation memory: per-session history persisted via the SDK's SQLiteSession."""
from __future__ import annotations

from agents import SQLiteSession

from nexus.config.settings import get_settings


def get_session(session_id: str) -> SQLiteSession:
    """Return a persistent conversation session (history survives restarts)."""
    return SQLiteSession(session_id=session_id, db_path=str(get_settings().db_path))
