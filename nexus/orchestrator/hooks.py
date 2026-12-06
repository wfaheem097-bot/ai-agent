"""Run hooks: persist an audit trail and surface live progress."""
from __future__ import annotations

import logging
from typing import Any

from agents import RunHooks

from nexus.orchestrator.context import TaskContext

log = logging.getLogger(__name__)

QA_TOOL_NAME = "quality_assurance"
# Tool-name -> display name for the specialist agents exposed to the orchestrator.
SPECIALIST_TOOL_NAMES = {
    "research_agent", "coding_agent", "data_analyst_agent",
    "content_writer_agent", "web_research_agent", QA_TOOL_NAME,
}


class NexusHooks(RunHooks[TaskContext]):
    async def on_agent_start(self, context, agent) -> None:
        ctx: TaskContext = context.context
        ctx.log("agent_start", agent.name)
        log.debug("agent start: %s", agent.name)

    async def on_handoff(self, context, from_agent, to_agent) -> None:
        ctx: TaskContext = context.context
        ctx.log("handoff", from_agent.name, f"-> {to_agent.name}")
        ctx.emit(f"↪ handoff: {from_agent.name} → {to_agent.name}")

    async def on_tool_start(self, context, agent, tool) -> None:
        ctx: TaskContext = context.context
        name = getattr(tool, "name", str(tool))
        ctx.log("tool_start", agent.name, name)
        if name in SPECIALIST_TOOL_NAMES:
            ctx.delegations.append(name)
            ctx.emit(f"→ delegating to {name}")
        else:
            ctx.emit(f"   [{agent.name}] tool: {name}")

    async def on_tool_end(self, context, agent, tool, result: Any) -> None:
        ctx: TaskContext = context.context
        name = getattr(tool, "name", str(tool))
        ctx.log("tool_end", agent.name, f"{name}: {str(result)[:300]}")
        if name == QA_TOOL_NAME:
            ctx.qa_reviewed = True
        if name in SPECIALIST_TOOL_NAMES:
            ctx.emit(f"✓ {name} finished")
