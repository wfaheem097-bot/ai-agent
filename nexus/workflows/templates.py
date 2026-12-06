"""Reusable workflows: parameterised task prompts executed by the orchestrator, plus parallel batching."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass

from nexus.orchestrator.system import NexusSystem, TaskResult


@dataclass(frozen=True)
class Workflow:
    name: str
    description: str
    template: str
    arg_hint: str

    def prompt(self, arg: str) -> str:
        return self.template.format(arg=arg)


WORKFLOWS: dict[str, Workflow] = {w.name: w for w in [
    Workflow(
        "research-report", "Research a topic on the web and deliver a polished, cited report (saved to reports/).",
        "Research the following topic thoroughly using multiple web sources, then produce a polished, well-structured report "
        "with an executive summary, findings, analysis, limitations and a numbered source list. Save it as "
        "reports/<short-name>.md. Topic: {arg}", "<topic>"),
    Workflow(
        "code-review", "Review a project/file in the workspace for bugs, security and quality; verify by running where safe.",
        "Review the code at workspace path '{arg}'. Analyse the structure, find bugs, security issues and quality problems, "
        "verify suspected bugs by running code where safe, propose concrete fixes (do not modify files unless clearly "
        "trivial and necessary), and write a prioritised review to reviews/code-review.md.", "<workspace path>"),
    Workflow(
        "data-report", "Profile, clean and analyse a data file; produce charts and a written report.",
        "Analyse the data file '{arg}' in the workspace: profile it, clean it (save cleaned copy under outputs/), find the "
        "most important insights with concrete numbers, create 2-3 suitable charts under outputs/, and write a clear "
        "report to reports/data-report.md summarising method, insights and data-quality caveats.", "<data file path>"),
    Workflow(
        "compare", "Compare options on the live web (separate with ' vs ').",
        "Compare the following using current information from multiple web sources: {arg}. Deliver a side-by-side comparison "
        "table, strengths/weaknesses of each, a clear recommendation with reasoning, and sources.", "<A vs B [vs C]>"),
]}


async def run_workflow(system: NexusSystem, name: str, arg: str, session_id: str = "default") -> TaskResult:
    wf = WORKFLOWS.get(name)
    if wf is None:
        raise KeyError(f"Unknown workflow '{name}'. Available: {', '.join(WORKFLOWS)}")
    return await system.run_task(wf.prompt(arg), session_id=session_id)


async def run_parallel(system: NexusSystem, requests: list[str], session_prefix: str = "batch",
                       concurrency: int = 3) -> list[TaskResult]:
    """Run several independent tasks concurrently (each in its own session) with bounded concurrency."""
    sem = asyncio.Semaphore(concurrency)

    async def one(i: int, req: str) -> TaskResult:
        async with sem:
            return await system.run_task(req, session_id=f"{session_prefix}-{i}")

    return list(await asyncio.gather(*(one(i, r) for i, r in enumerate(requests, 1))))
