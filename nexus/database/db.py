"""SQLite persistence layer (tasks, subtasks, events, approvals, vector memories).

Uses the stdlib sqlite3 module with a process-wide lock; operations are tiny so
this is simple and robust. Swap this class for a PostgreSQL implementation
(e.g. asyncpg/SQLAlchemy) if you need multi-process concurrency.
"""
from __future__ import annotations

import json
import logging
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Optional

from nexus.database.models import SubtaskRecord, TaskRecord, utcnow

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id    TEXT NOT NULL,
    request       TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'pending',
    final_output  TEXT,
    error         TEXT,
    created_at    TEXT NOT NULL,
    completed_at  TEXT
);
CREATE INDEX IF NOT EXISTS idx_tasks_session ON tasks(session_id);

CREATE TABLE IF NOT EXISTS subtasks (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id         INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    title           TEXT NOT NULL,
    assigned_agent  TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'pending',
    result_summary  TEXT,
    updated_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_subtasks_task ON subtasks(task_id);

CREATE TABLE IF NOT EXISTS events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id    INTEGER REFERENCES tasks(id) ON DELETE CASCADE,
    ts         TEXT NOT NULL,
    kind       TEXT NOT NULL,
    agent      TEXT,
    detail     TEXT
);
CREATE INDEX IF NOT EXISTS idx_events_task ON events(task_id);

CREATE TABLE IF NOT EXISTS approvals (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id    INTEGER,
    ts         TEXT NOT NULL,
    agent      TEXT,
    tool       TEXT NOT NULL,
    arguments  TEXT,
    decision   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS memories (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT,
    ts         TEXT NOT NULL,
    text       TEXT NOT NULL,
    metadata   TEXT,
    embedding  TEXT NOT NULL
);
"""


class Database:
    def __init__(self, path: Path | str):
        self.path = str(path)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        with self._tx() as c:
            c.executescript(SCHEMA)

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            try:
                yield self._conn
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ---- tasks -----------------------------------------------------------
    def create_task(self, session_id: str, request: str) -> TaskRecord:
        with self._tx() as c:
            cur = c.execute(
                "INSERT INTO tasks(session_id, request, status, created_at) VALUES (?,?,?,?)",
                (session_id, request, "running", utcnow()),
            )
            row = c.execute("SELECT * FROM tasks WHERE id=?", (cur.lastrowid,)).fetchone()
        return TaskRecord(**dict(row))

    def finish_task(self, task_id: int, *, output: Optional[str] = None, error: Optional[str] = None) -> None:
        status = "failed" if error else "completed"
        with self._tx() as c:
            c.execute(
                "UPDATE tasks SET status=?, final_output=?, error=?, completed_at=? WHERE id=?",
                (status, output, error, utcnow(), task_id),
            )

    def get_task(self, task_id: int) -> Optional[TaskRecord]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        return TaskRecord(**dict(row)) if row else None

    def list_tasks(self, session_id: Optional[str] = None, limit: int = 20) -> list[TaskRecord]:
        q, args = "SELECT * FROM tasks", []
        if session_id:
            q += " WHERE session_id=?"
            args.append(session_id)
        q += " ORDER BY id DESC LIMIT ?"
        args.append(limit)
        with self._lock:
            rows = self._conn.execute(q, args).fetchall()
        return [TaskRecord(**dict(r)) for r in rows]

    # ---- subtasks --------------------------------------------------------
    def add_subtask(self, task_id: int, title: str, assigned_agent: str) -> SubtaskRecord:
        with self._tx() as c:
            cur = c.execute(
                "INSERT INTO subtasks(task_id, title, assigned_agent, status, updated_at) VALUES (?,?,?,?,?)",
                (task_id, title, assigned_agent, "pending", utcnow()),
            )
            row = c.execute("SELECT * FROM subtasks WHERE id=?", (cur.lastrowid,)).fetchone()
        return SubtaskRecord(**dict(row))

    def update_subtask(self, subtask_id: int, status: str, result_summary: Optional[str] = None) -> None:
        with self._tx() as c:
            c.execute(
                "UPDATE subtasks SET status=?, result_summary=COALESCE(?, result_summary), updated_at=? WHERE id=?",
                (status, result_summary, utcnow(), subtask_id),
            )

    def list_subtasks(self, task_id: int) -> list[SubtaskRecord]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM subtasks WHERE task_id=? ORDER BY id", (task_id,)).fetchall()
        return [SubtaskRecord(**dict(r)) for r in rows]

    # ---- events / approvals ---------------------------------------------
    def log_event(self, task_id: Optional[int], kind: str, agent: Optional[str] = None, detail: Any = None) -> None:
        text = detail if isinstance(detail, str) or detail is None else json.dumps(detail, default=str)
        with self._tx() as c:
            c.execute(
                "INSERT INTO events(task_id, ts, kind, agent, detail) VALUES (?,?,?,?,?)",
                (task_id, utcnow(), kind, agent, (text or "")[:4000]),
            )

    def list_events(self, task_id: int) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM events WHERE task_id=? ORDER BY id", (task_id,)).fetchall()
        return [dict(r) for r in rows]

    def log_approval(self, task_id: Optional[int], agent: Optional[str], tool: str, arguments: str, decision: str) -> None:
        with self._tx() as c:
            c.execute(
                "INSERT INTO approvals(task_id, ts, agent, tool, arguments, decision) VALUES (?,?,?,?,?,?)",
                (task_id, utcnow(), agent, tool, arguments[:4000], decision),
            )

    # ---- vector memories -------------------------------------------------
    def add_memory(self, session_id: Optional[str], text: str, embedding: list[float], metadata: Optional[dict] = None) -> int:
        with self._tx() as c:
            cur = c.execute(
                "INSERT INTO memories(session_id, ts, text, metadata, embedding) VALUES (?,?,?,?,?)",
                (session_id, utcnow(), text, json.dumps(metadata or {}), json.dumps(embedding)),
            )
            return int(cur.lastrowid)

    def all_memories(self) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute("SELECT * FROM memories").fetchall()
