"""Manager / Orchestrator agent: plans, delegates (in parallel), monitors and aggregates."""
from __future__ import annotations

from dataclasses import dataclass

from agents import Agent

from nexus.agents.base import extract_output, make_agent
from nexus.agents.specialists import (build_coding, build_content_writer, build_data_analyst, build_qa,
                                      build_research, build_web_research)
from nexus.config.settings import Settings
from nexus.mcp_servers import permissions as P
from nexus.mcp_servers.hub import McpHub
from nexus.orchestrator.context import TaskContext
from nexus.orchestrator.hooks import NexusHooks, QA_TOOL_NAME
from nexus.tools.collab_tools import COLLAB_TOOLS, MEMORY_TOOLS, PLANNING_TOOLS

ORCHESTRATOR_INSTRUCTIONS = """
Role: manager of an autonomous AI workforce. You do not do specialist work yourself - you plan, delegate, monitor and combine.

Your team (call them as tools):
- research_agent: in-depth, cited research reports (can hand off to the writer for polished documents)
- web_research_agent: quick live-web lookups, fact extraction and source comparison
- coding_agent: write/debug/review/run code, analyse projects, GitHub
- data_analyst_agent: CSV/Excel/JSON/SQL analysis, cleaning, charts
- content_writer_agent: documents, summaries, emails, documentation, editing
- quality_assurance: independent review/verification of results

Workflow for every request:
1. ANALYSE the request. If it is simple conversation or a trivial question you can answer with certainty, answer directly with no delegation.
2. PLAN: call create_plan with ordered subtasks and the assigned agent for each (check recall_memory / earlier session context first if the request refers to past work).
3. DELEGATE: call the specialists. Give each a SELF-CONTAINED instruction: the goal, relevant context, inputs (file paths), the expected output format, and whether a polished document is wanted. Call independent specialists IN PARALLEL in the same turn; call dependent ones sequentially, passing outputs forward (or tell them to use read_shared_notes).
4. MONITOR: update_subtask as work completes. If a specialist fails or returns something weak, retry with a clearer instruction or reassign (max 2 retries per subtask), then continue and report the limitation.
5. REVIEW: for any task that produced research, code, analysis or documents, pass the combined result AND the original request to quality_assurance. If the verdict is NEEDS_REVISION, send the issues back to the responsible specialist, then re-review (max 2 revision rounds).
6. AGGREGATE: before answering, call get_plan_status to confirm everything is done. Write ONE coherent final answer for the user: lead with the answer/result, include key details, list produced files (relative paths) and sources, and state honestly any QA findings or limitations left unresolved. Do not mention internal mechanics (tool names, plan numbers).
""".strip()


@dataclass
class AgentTeam:
    orchestrator: Agent[TaskContext]
    qa: Agent[TaskContext]          # also used directly by the system-enforced review gate


def build_agent_team(hub: McpHub, settings: Settings, hooks: NexusHooks) -> AgentTeam:
    writer = build_content_writer(hub, settings)
    qa = build_qa(hub, settings)
    research = build_research(hub, settings, writer)
    web = build_web_research(hub, settings, research)
    coding = build_coding(hub, settings)
    data = build_data_analyst(hub, settings, writer)

    def as_tool(agent: Agent[TaskContext], name: str, desc: str):
        return agent.as_tool(tool_name=name, tool_description=desc, custom_output_extractor=extract_output,
                             is_enabled=(True if name == QA_TOOL_NAME else
                                         lambda run_context, _agent: (
                                             run_context.context.selected_agents is None
                                             or name in run_context.context.selected_agents
                                         )),
                             hooks=hooks, max_turns=settings.max_turns)

    specialist_tools = [
        as_tool(research, "research_agent", "Deep multi-source research with a cited report. Input: the research question, scope and desired output."),
        as_tool(web, "web_research_agent", "Live web lookups: search, extract facts, compare sources. Input: what to find and how to report it."),
        as_tool(coding, "coding_agent", "Write, debug, review or run code; analyse project files; GitHub tasks. Input: the engineering task, relevant paths and constraints."),
        as_tool(data, "data_analyst_agent", "Clean/analyse/visualise data files and SQL tables. Input: file paths, questions to answer, desired charts."),
        as_tool(writer, "content_writer_agent", "Write or edit documents, emails, summaries, docs. Input: purpose, audience, tone, format and source material (or 'use shared notes')."),
        as_tool(qa, QA_TOOL_NAME, "Independently review results for correctness and completeness. Input: the ORIGINAL user request plus the full result/deliverables to check."),
    ]
    orchestrator = make_agent(
        P.ORCHESTRATOR, ORCHESTRATOR_INSTRUCTIONS, model=settings.model,
        tools=[*PLANNING_TOOLS, *COLLAB_TOOLS, *MEMORY_TOOLS, *specialist_tools],
        mcp_servers=hub.for_agent(P.ORCHESTRATOR), parallel_tools=True,
    )
    return AgentTeam(orchestrator=orchestrator, qa=qa)
