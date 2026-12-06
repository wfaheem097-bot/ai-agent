"""Persistent task history: who did what, with what outcome."""
from __future__ import annotations

from nexus.database.db import Database
from nexus.database.models import TaskRecord


class TaskHistory:
    def __init__(self, db: Database):
        self.db = db

    def start(self, session_id: str, request: str) -> TaskRecord:
        task = self.db.create_task(session_id, request)
        self.db.log_event(task.id, "task_started", "orchestrator", request)
        return task

    def complete(self, task_id: int, output: str) -> None:
        self.db.finish_task(task_id, output=output)
        self.db.log_event(task_id, "task_completed", "orchestrator")

    def fail(self, task_id: int, error: str) -> None:
        self.db.finish_task(task_id, error=error)
        self.db.log_event(task_id, "task_failed", "orchestrator", error)

    def recent(self, session_id: str | None = None, limit: int = 10) -> list[TaskRecord]:
        return self.db.list_tasks(session_id, limit)

    def summary_for_prompt(self, session_id: str, limit: int = 5) -> str:
        """Compact digest of recent completed tasks, injected into the orchestrator's instructions."""
        rows = [t for t in self.db.list_tasks(session_id, limit * 2) if t.status == "completed"][:limit]
        if not rows:
            return "No previous tasks in this session."
        lines = []
        for t in reversed(rows):
            out = (t.final_output or "").replace("\n", " ")
            lines.append(f"- Task #{t.id}: {t.request[:120]!r} -> {out[:200]}")
        return "\n".join(lines)
