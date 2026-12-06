"""Pydantic models for persisted records."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal, Optional

from pydantic import BaseModel, Field

TaskStatus = Literal["pending", "running", "completed", "failed", "cancelled"]
SubtaskStatus = Literal["pending", "in_progress", "done", "failed", "needs_revision"]


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class TaskRecord(BaseModel):
    id: int
    session_id: str
    request: str
    status: TaskStatus = "pending"
    final_output: Optional[str] = None
    error: Optional[str] = None
    created_at: str = Field(default_factory=utcnow)
    completed_at: Optional[str] = None


class SubtaskRecord(BaseModel):
    id: int
    task_id: int
    title: str
    assigned_agent: str
    status: SubtaskStatus = "pending"
    result_summary: Optional[str] = None
    updated_at: str = Field(default_factory=utcnow)
