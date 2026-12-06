"""Shared task context passed to every agent run (the SDK hands the same object to nested agent-tools)."""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from nexus.config.settings import Settings
from nexus.database.db import Database
from nexus.memory.vector_memory import VectorMemory


@dataclass
class TaskContext:
    """Mutable state shared by the orchestrator and all specialists during one task."""

    task_id: int
    session_id: str
    settings: Settings
    db: Database
    vector_memory: Optional[VectorMemory] = None
    notes: dict[str, str] = field(default_factory=dict)          # agent-to-agent shared notes
    plan_ids: dict[int, int] = field(default_factory=dict)       # plan item number -> subtask db id
    delegations: list[str] = field(default_factory=list)         # specialist agents used (in order)
    selected_agents: Optional[frozenset[str]] = None             # restrict orchestrator delegation when selected
    qa_reviewed: bool = False
    progress: Optional[Callable[[str], None]] = None             # UI callback (CLI prints, API can stream)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def emit(self, message: str) -> None:
        if self.progress:
            self.progress(message)

    def log(self, kind: str, agent: Optional[str] = None, detail: Any = None) -> None:
        self.db.log_event(self.task_id, kind, agent, detail)
