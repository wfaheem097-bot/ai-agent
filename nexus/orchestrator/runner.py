"""Run an agent to completion, resolving human-approval interruptions along the way."""
from __future__ import annotations

import logging
from typing import Any, Optional

from agents import Agent, Runner, RunResult, Session

from nexus.orchestrator.approvals import ApprovalHandler, ApprovalRequest
from nexus.orchestrator.context import TaskContext
from nexus.orchestrator.hooks import NexusHooks

log = logging.getLogger(__name__)
MAX_APPROVAL_ROUNDS = 40


async def run_with_approvals(agent: Agent[TaskContext], input: Any, *, ctx: TaskContext, approval: ApprovalHandler,
                             hooks: NexusHooks, session: Optional[Session] = None, max_turns: int = 25) -> RunResult:
    """Runner.run loop: whenever the SDK pauses for approval (even inside nested agent-tools),
    ask the human, record the decision in the audit table, then resume."""
    result = await Runner.run(agent, input, context=ctx, hooks=hooks, session=session, max_turns=max_turns)
    for _ in range(MAX_APPROVAL_ROUNDS):
        if not result.interruptions:
            return result
        state = result.to_state()
        for item in result.interruptions:
            agent_name = getattr(getattr(item, "agent", None), "name", "unknown")
            req = ApprovalRequest(agent=agent_name, tool=item.tool_name or "?", arguments=str(item.arguments or ""))
            if ctx.settings.auto_approve:
                ok = True
            else:
                ok = await approval(req)
            ctx.db.log_approval(ctx.task_id, agent_name, req.tool, req.arguments, "approved" if ok else "rejected")
            ctx.emit(f"{'✔ approved' if ok else '✘ rejected'}: {agent_name} → {req.tool}")
            if ok:
                state.approve(item)
            else:
                state.reject(item, rejection_message="A human reviewer rejected this action. Do not retry it; "
                                                      "choose a different approach or report that it was not permitted.")
        result = await Runner.run(agent, state, hooks=hooks, session=session, max_turns=max_turns)
    raise RuntimeError("Too many approval rounds in a single run")
