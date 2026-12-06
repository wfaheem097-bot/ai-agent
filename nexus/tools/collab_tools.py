"""Collaboration tools: shared notes (agent-to-agent), planning/monitoring (orchestrator), memory."""
from __future__ import annotations

import json
from typing import Literal

from agents import RunContextWrapper, function_tool
from pydantic import BaseModel

from nexus.orchestrator.context import TaskContext

Ctx = RunContextWrapper[TaskContext]


# --------------------------------------------------------- shared notes
@function_tool
def write_shared_note(ctx: Ctx, key: str, value: str) -> str:
    """Publish a finding/artifact to the shared task board so other agents can use it.

    Args:
        key: Short identifier, e.g. 'research_summary' or 'cleaned_data_path'.
        value: The content (keep it concise; reference file paths for large artifacts).
    """
    ctx.context.notes[key] = value[:6000]
    ctx.context.log("note_written", None, f"{key}: {value[:200]}")
    return f"Saved shared note '{key}'."


@function_tool
def read_shared_notes(ctx: Ctx, include_all: bool = True) -> str:
    """Read everything other agents have published to the shared task board."""
    notes = ctx.context.notes
    if not notes:
        return "(no shared notes yet)"
    return "\n\n".join(f"## {k}\n{v}" for k, v in notes.items())


# --------------------------------------------------------- planning (orchestrator)
class PlanItem(BaseModel):
    title: str
    agent: str  # e.g. research_agent, coding_agent


@function_tool
def create_plan(ctx: Ctx, items: list[PlanItem]) -> str:
    """Record the task breakdown. Call once after analysing the request, before delegating.

    Args:
        items: Ordered subtasks, each with a title and the specialist agent assigned.
    """
    c = ctx.context
    lines = []
    for i, item in enumerate(items, 1):
        rec = c.db.add_subtask(c.task_id, item.title, item.agent)
        c.plan_ids[i] = rec.id
        lines.append(f"{i}. [{item.agent}] {item.title}")
    c.emit("📋 plan:\n   " + "\n   ".join(lines))
    c.log("plan_created", "orchestrator", lines)
    return "Plan recorded:\n" + "\n".join(lines)


@function_tool
def update_subtask(ctx: Ctx, number: int, status: Literal["in_progress", "done", "failed", "needs_revision"],
                   summary: str = "") -> str:
    """Update a plan item's status as work progresses.

    Args:
        number: Plan item number (1-based) as shown by create_plan.
        status: in_progress, done, failed or needs_revision.
        summary: One-line result summary.
    """
    c = ctx.context
    db_id = c.plan_ids.get(number)
    if db_id is None:
        return f"No plan item #{number}."
    c.db.update_subtask(db_id, status, summary or None)
    return f"Item {number} -> {status}"


@function_tool
def get_plan_status(ctx: Ctx, include_all: bool = True) -> str:
    """Show every plan item with its status (use to confirm everything is complete before the final answer)."""
    c = ctx.context
    rows = c.db.list_subtasks(c.task_id)
    if not rows:
        return "No plan recorded."
    return json.dumps(
        [{"n": n, "title": r.title, "agent": r.assigned_agent, "status": r.status, "summary": r.result_summary}
         for n, r in enumerate(rows, 1)], indent=2)


# --------------------------------------------------------- memory
@function_tool
async def recall_memory(ctx: Ctx, query: str) -> str:
    """Semantic search over long-term memory of earlier tasks and saved facts.

    Args:
        query: What to look for.
    """
    vm = ctx.context.vector_memory
    if vm is None:
        return "Long-term vector memory is disabled."
    hits = await vm.recall(query)
    return "\n".join(f"[{h['score']}] {h['text']}" for h in hits) or "No relevant memories."


@function_tool
async def remember_fact(ctx: Ctx, fact: str) -> str:
    """Store an important fact or user preference in long-term memory for future tasks.

    Args:
        fact: A self-contained statement worth remembering.
    """
    vm = ctx.context.vector_memory
    if vm is None:
        return "Long-term vector memory is disabled."
    await vm.remember(fact, session_id=ctx.context.session_id)
    return "Remembered."


@function_tool
def recent_tasks(ctx: Ctx, limit: int = 5) -> str:
    """List recent tasks from persistent history (this session first) with their outcomes.

    Args:
        limit: Number of tasks to show (max 15).
    """
    c = ctx.context
    rows = [t for t in c.db.list_tasks(c.session_id, min(limit, 15) + 1) if t.id != c.task_id][:limit]
    if not rows:
        return "No earlier tasks in this session."
    return "\n".join(f"#{t.id} [{t.status}] {t.request[:100]!r} -> {(t.final_output or t.error or '')[:240]!r}" for t in rows)


COLLAB_TOOLS = [write_shared_note, read_shared_notes]
PLANNING_TOOLS = [create_plan, update_subtask, get_plan_status]
MEMORY_TOOLS = [recall_memory, remember_fact, recent_tasks]
