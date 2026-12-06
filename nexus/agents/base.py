"""Shared helpers for building agents."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable, Literal, Optional

from agents import (Agent, ModelRetryBackoffSettings, ModelRetrySettings, ModelSettings, RunContextWrapper,
                    retry_policies)
from agents.models.openai_chatcompletions import OpenAIChatCompletionsModel
from openai import AsyncOpenAI

from nexus.config.settings import get_settings
from pydantic import BaseModel, Field

from nexus.orchestrator.context import TaskContext

COMMON_RULES = """
Operating rules (apply to every agent):
- Be accurate. Never invent facts, URLs, citations, file contents or tool results. If you do not know, say so.
- Use your tools instead of guessing. If a tool you need is unavailable or fails, try a reasonable alternative; if you still cannot proceed, say exactly what is missing.
- Work only inside the workspace. Save deliverables as files when they are substantial and mention the relative path.
- Publish key results for teammates with write_shared_note; check read_shared_notes at the start when your task may depend on earlier work.
- Sensitive actions (deleting files, SQL writes, running code, GitHub writes) pause for human approval; if refused, adapt without them and report it.
- Final output: concise, structured, and directly usable by the agent that called you. Lead with the result, then supporting detail, then caveats.
""".strip()


def dynamic_instructions(role_instructions: str) -> Callable[[RunContextWrapper[TaskContext], Agent[TaskContext]], str]:
    def _build(ctx: RunContextWrapper[TaskContext], agent: Agent[TaskContext]) -> str:
        now = datetime.now(timezone.utc).strftime("%A, %d %B %Y %H:%M UTC")
        return f"You are {agent.name}.\nCurrent date/time: {now}.\n\n{role_instructions.strip()}\n\n{COMMON_RULES}"

    return _build


class QAIssue(BaseModel):
    severity: Literal["critical", "major", "minor"]
    description: str
    suggested_fix: str


class QAReport(BaseModel):
    verdict: Literal["APPROVED", "NEEDS_REVISION"]
    confidence: float = Field(ge=0, le=1, description="0-1 confidence in this verdict")
    summary: str
    verified: list[str] = Field(default_factory=list, description="Checks that were actually performed and passed")
    issues: list[QAIssue] = Field(default_factory=list)

    def render(self) -> str:
        lines = [f"VERDICT: {self.verdict} (confidence {self.confidence:.0%})", f"Summary: {self.summary}"]
        if self.verified:
            lines += ["Verified:"] + [f"  + {v}" for v in self.verified]
        if self.issues:
            lines += ["Issues:"] + [f"  - [{i.severity}] {i.description} -> fix: {i.suggested_fix}" for i in self.issues]
        return "\n".join(lines)


async def extract_output(run_result: Any) -> str:
    """Convert a nested agent run into text for the calling agent (handles structured QA output)."""
    out = run_result.final_output
    if isinstance(out, QAReport):
        return out.render()
    return str(out)


def model_settings(parallel_tools: bool = False) -> ModelSettings:
    """Model settings with runner-managed retries for transient API failures (rate limits, 5xx, network)."""
    retry = ModelRetrySettings(
        max_retries=get_settings().max_retries,
        backoff=ModelRetryBackoffSettings(initial_delay=1.0, max_delay=30.0, multiplier=2.0, jitter=True),
        policy=retry_policies.any(
            retry_policies.provider_suggested(),
            retry_policies.network_error(),
            retry_policies.http_status([408, 409, 429, 500, 502, 503, 504]),
        ),
    )
    return ModelSettings(parallel_tool_calls=True, retry=retry) if parallel_tools else ModelSettings(retry=retry)


def make_agent(name: str, role_instructions: str, *, model: str, tools: list, mcp_servers: list,
               handoffs: Optional[list] = None, handoff_description: str = "", parallel_tools: bool = False,
               output_type: Optional[type] = None) -> Agent[TaskContext]:
    settings = get_settings()
    resolved_model: str | OpenAIChatCompletionsModel = model
    if settings.provider == "groq":
        resolved_model = OpenAIChatCompletionsModel(
            model=model,
            openai_client=AsyncOpenAI(
                api_key=settings.groq_api_key,
                base_url=settings.groq_base_url,
            ),
        )
    kwargs: dict[str, Any] = dict(
        name=name,
        handoff_description=handoff_description or None,
        instructions=dynamic_instructions(role_instructions),
        model=resolved_model,
        tools=tools,
        mcp_servers=mcp_servers,
        handoffs=handoffs or [],
        model_settings=model_settings(parallel_tools),
    )
    if output_type is not None:
        kwargs["output_type"] = output_type
    return Agent[TaskContext](**kwargs)
