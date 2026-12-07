"""NexusSystem: owns the long-lived resources (DB, MCP connections, agent team) and runs tasks."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Callable, Optional

from agents import (
    set_default_openai_api,
    set_default_openai_client,
    set_default_openai_key,
    set_tracing_disabled,
)
from openai import AsyncOpenAI
from agents.exceptions import MaxTurnsExceeded

from nexus.agents.base import QAReport
from nexus.agents.orchestrator_agent import AgentTeam, build_agent_team
from nexus.config.settings import Settings, get_settings
from nexus.database.db import Database
from nexus.mcp_servers.hub import McpHub
from nexus.memory.session_memory import get_session
from nexus.memory.task_history import TaskHistory
from nexus.memory.vector_memory import VectorMemory
from nexus.orchestrator.approvals import ApprovalHandler, deny_all
from nexus.orchestrator.context import TaskContext
from nexus.orchestrator.hooks import NexusHooks
from nexus.orchestrator.runner import run_with_approvals

log = logging.getLogger(__name__)


def _provider_error_message(error: Exception) -> Optional[str]:
    status_code = getattr(error, "status_code", None)
    if status_code is None:
        response = getattr(error, "response", None)
        status_code = getattr(response, "status_code", None)

    if status_code == 413:
        return (
            "The model provider rejected this request as too large (HTTP 413). "
            "Start a new session, split the task into smaller requests, or reduce accumulated session history. "
            "If the limit continues, switch to a smaller model or upgrade the provider account."
        )
    if status_code == 429:
        return (
            "The model provider is temporarily rate-limited (HTTP 429). "
            "Wait a moment and retry, or check the provider account rate-limit and billing settings."
        )
    return None


@dataclass
class TaskResult:
    task_id: int
    output: str
    delegations: list[str] = field(default_factory=list)
    qa_verdict: Optional[str] = None
    ok: bool = True


class NexusSystem:
    def __init__(self, settings: Optional[Settings] = None, approval: ApprovalHandler = deny_all,
                 progress: Optional[Callable[[str], None]] = None):
        self.settings = settings or get_settings()
        self.approval = approval
        self.progress = progress
        self.db = Database(self.settings.db_path)
        self.history = TaskHistory(self.db)
        self.vector = VectorMemory(self.db) if self.settings.vector_memory else None
        self.hooks = NexusHooks()
        self.hub = McpHub(self.settings)
        self.team: Optional[AgentTeam] = None

    async def start(self) -> "NexusSystem":
        if self.settings.provider == "groq":
            if not self.settings.groq_api_key:
                raise RuntimeError("GROQ_API_KEY is not set. Add your Groq API key to .env.")
            if self.settings.vector_memory and not self.settings.openai_api_key:
                raise RuntimeError("OPENAI_API_KEY is required when vector memory is enabled with the Groq provider.")
            client = AsyncOpenAI(api_key=self.settings.groq_api_key, base_url=self.settings.groq_base_url)
            set_default_openai_client(client, use_for_tracing=False)
            set_default_openai_api("chat_completions")
            set_tracing_disabled(True)
        else:
            if not self.settings.openai_api_key:
                raise RuntimeError("OPENAI_API_KEY is not set. Copy .env.example to .env and add your key.")
            set_default_openai_key(self.settings.openai_api_key)
            set_default_openai_api("responses")
            set_tracing_disabled(not self.settings.tracing)
        await self.hub.start()
        self.team = build_agent_team(self.hub, self.settings, self.hooks)
        return self

    async def stop(self) -> None:
        await self.hub.stop()
        self.db.close()

    async def __aenter__(self) -> "NexusSystem":
        return await self.start()

    async def __aexit__(self, *exc) -> None:
        await self.stop()

    # ---------------------------------------------------------------- run
    async def run_task(self, request: str, session_id: str = "default",
                       selected_agents: Optional[frozenset[str]] = None) -> TaskResult:
        assert self.team is not None, "call start() first"
        task = self.history.start(session_id, request)
        ctx = TaskContext(task_id=task.id, session_id=session_id, settings=self.settings, db=self.db,
                          vector_memory=self.vector, progress=self.progress, selected_agents=selected_agents)
        session = get_session(session_id)
        max_turns = self.settings.max_turns
        try:
            result = await run_with_approvals(self.team.orchestrator, request, ctx=ctx, approval=self.approval,
                                              hooks=self.hooks, session=session, max_turns=max_turns)
            output = str(result.final_output)

            # System-enforced review gate: the orchestrator is instructed to call QA, but if it
            # delegated work and skipped the review, we run it here so no result ships unchecked.
            verdict: Optional[str] = "APPROVED (by orchestrator QA call)" if ctx.qa_reviewed else None
            if ctx.delegations and not ctx.qa_reviewed:
                ctx.emit("🔎 running QA review gate")
                qa_in = f"ORIGINAL USER REQUEST:\n{request}\n\nRESULT TO REVIEW:\n{output}\n\nSHARED NOTES:\n{ctx.notes or '(none)'}"
                qa_res = await run_with_approvals(self.team.qa, qa_in, ctx=ctx, approval=self.approval,
                                                  hooks=self.hooks, max_turns=max_turns)
                report = qa_res.final_output
                if isinstance(report, QAReport):
                    verdict = report.verdict
                    ctx.log("qa_gate", "Quality Assurance Agent", report.render())
                    if report.verdict == "NEEDS_REVISION":
                        ctx.emit("↻ QA requested revisions; sending back to the orchestrator")
                        fix = ("The independent QA review found problems with your answer. Fix them (re-delegate if needed) "
                               f"and give the corrected FINAL answer.\n\n{report.render()}")
                        result = await run_with_approvals(self.team.orchestrator, fix, ctx=ctx, approval=self.approval,
                                                          hooks=self.hooks, session=session, max_turns=max_turns)
                        output = str(result.final_output)
                        verdict = "REVISED after QA"

            self.history.complete(task.id, output)
            if self.vector:
                try:
                    await self.vector.remember(f"Task: {request}\nOutcome: {output[:1500]}", session_id=session_id)
                except Exception as e:  # memory is best-effort
                    log.warning("vector memory write failed: %s", e)
            return TaskResult(task.id, output, list(dict.fromkeys(ctx.delegations)), verdict)

        except MaxTurnsExceeded:
            msg = f"The task needed more than {max_turns} reasoning turns. Try splitting it into smaller requests or raise NEXUS_MAX_TURNS."
            self.history.fail(task.id, msg)
            return TaskResult(task.id, msg, ok=False)
        except Exception as e:
            log.exception("task %s failed", task.id)
            provider_message = _provider_error_message(e)
            msg = provider_message or f"{type(e).__name__}: {e}"
            self.history.fail(task.id, msg)
            return TaskResult(task.id, f"Task failed: {msg}", ok=False)
