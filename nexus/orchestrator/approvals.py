"""Human-in-the-loop approval for sensitive actions.

Sensitive tools are declared in SENSITIVE_MCP_TOOLS (plus any non-read-only GitHub tool).
The SDK pauses the run with an 'interruption'; the runner asks the ApprovalHandler,
records the decision in the audit table, then resumes the run.
"""
from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from typing import Awaitable, Callable

SENSITIVE_MCP_TOOLS: dict[str, set[str]] = {
    "filesystem": {"delete_file"},
    "database": {"execute_statement"},
    "custom": {"run_python"},
}


@dataclass
class ApprovalRequest:
    agent: str
    tool: str
    arguments: str

    def pretty(self) -> str:
        try:
            args = json.dumps(json.loads(self.arguments or "{}"), indent=2)
        except (ValueError, TypeError):
            args = self.arguments
        if len(args) > 1500:
            args = args[:1500] + "\n...[truncated]"
        return f"Agent '{self.agent}' wants to call tool '{self.tool}' with:\n{args}"


ApprovalHandler = Callable[[ApprovalRequest], Awaitable[bool]]


async def deny_all(_: ApprovalRequest) -> bool:
    return False


async def approve_all(_: ApprovalRequest) -> bool:
    return True


class CliApprovalHandler:
    """Prompts on the terminal. Answer y / n / a (approve this tool for the rest of the session)."""

    def __init__(self) -> None:
        self.always: set[str] = set()
        # Parallel agents can request approval simultaneously; ask one question at a time.
        self._lock = asyncio.Lock()

    async def __call__(self, req: ApprovalRequest) -> bool:
        async with self._lock:
            if req.tool in self.always:
                return True
            print("\n\033[33m=== APPROVAL REQUIRED ===\033[0m")
            print(req.pretty())
            try:
                answer = await asyncio.to_thread(input, "Approve? [y]es / [N]o / [a]lways for this tool this session: ")
            except EOFError:  # non-interactive stdin: fail closed
                return False
            answer = answer.strip().lower()
            if answer in ("a", "always"):
                self.always.add(req.tool)
                return True
            return answer in ("y", "yes")
