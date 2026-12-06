"""Offline end-to-end test: real MCP servers + real SDK orchestration, scripted (fake) LLM."""
import json
import os
import tempfile

import pytest

from nexus.agents import base as base_mod
from nexus.agents import orchestrator_agent as orch_mod
from nexus.agents import specialists as spec_mod
from nexus.mcp_servers import permissions as P
from tests.fake_model import ScriptedModel, call, say

pytestmark = pytest.mark.asyncio


@pytest.fixture
def system_factory(monkeypatch):
    tmp = tempfile.mkdtemp()
    monkeypatch.setenv("NEXUS_WORKSPACE", f"{tmp}/ws")
    monkeypatch.setenv("NEXUS_DB_PATH", f"{tmp}/nexus.db")
    from nexus.config import settings as cfg
    cfg.get_settings.cache_clear()
    real = base_mod.make_agent

    def fake_make_agent(name, role, **kw):
        kw["model"] = ScriptedModel.registry.get(name) or ScriptedModel(name)
        return real(name, role, **kw)

    monkeypatch.setattr(spec_mod, "make_agent", fake_make_agent)
    monkeypatch.setattr(orch_mod, "make_agent", fake_make_agent)
    ScriptedModel.registry.clear()
    yield cfg.get_settings()
    cfg.get_settings.cache_clear()


async def test_full_delegation_flow(system_factory):
    from nexus.orchestrator.approvals import ApprovalRequest
    from nexus.orchestrator.system import NexusSystem

    # pre-register scripted models (make_agent picks them up by agent name)
    orch = ScriptedModel(P.ORCHESTRATOR, [
        lambda _: [call("create_plan", items=[{"title": "analyse data", "agent": "data_analyst_agent"},
                                               {"title": "run code", "agent": "coding_agent"}])],
        # two specialists in ONE turn -> parallel delegation
        lambda _: [call("data_analyst_agent", input="analyse"), call("coding_agent", input="compute 6*7")],
        lambda _: [call("update_subtask", number=1, status="done", summary="ok"),
                   call("quality_assurance", input="review everything")],
        lambda _: [call("get_plan_status"), call("read_shared_notes")],
        "FINAL: answer is 42 and the data looks fine.",
    ])
    data = ScriptedModel(P.DATA, [
        lambda _: [call("write_shared_note", key="analysis_results", value="rows=3")],
        lambda _: [call("list_tables")],                      # MCP database tool (allowed)
        "Analysis done: 3 rows.",
    ])
    coding = ScriptedModel(P.CODING, [
        lambda _: [call("run_python", code="print(6*7)")],    # sensitive -> needs human approval
        lambda inp: "Code printed: " + json.dumps(inp)[:0] + "42",
    ])
    qa = ScriptedModel(P.QA, [json.dumps({"verdict": "APPROVED", "confidence": 0.9, "summary": "fine",
                                          "verified": ["ran code"], "issues": []})])
    ScriptedModel(P.WRITER); ScriptedModel(P.RESEARCH); ScriptedModel(P.WEB)

    approvals: list[ApprovalRequest] = []

    async def approve(req):
        approvals.append(req)
        return True

    progress: list[str] = []
    async with NexusSystem(system_factory, approval=approve, progress=progress.append) as nx:
        res = await nx.run_task("Analyse the data and compute 6*7", session_id="t1")

        assert res.ok, res.output
        assert res.output.startswith("FINAL: answer is 42")
        assert set(res.delegations) >= {"data_analyst_agent", "coding_agent", "quality_assurance"}
        assert res.qa_verdict and "APPROVED" in res.qa_verdict

        # human approval was requested for run_python and only for it, inside a NESTED agent run
        assert [a.tool for a in approvals] == ["run_python"]
        assert approvals[0].agent == P.CODING

        # shared context: a note written inside the nested analyst run is visible to the orchestrator
        assert "rows=3" in json.dumps(orch.inputs[-1], default=str)

        # persistence: task, subtasks, audit trail
        t = nx.db.get_task(res.task_id)
        assert t.status == "completed" and t.final_output.startswith("FINAL")
        assert len(nx.db.list_subtasks(res.task_id)) == 2
        kinds = {e["kind"] for e in nx.db.list_events(res.task_id)}
        assert {"task_started", "plan_created", "tool_start", "task_completed"} <= kinds

        # least-privilege MCP permissions as actually seen by each model
        orch_tools = set().union(*orch.seen_tools)
        assert "web_search" not in orch_tools and "run_python" not in orch_tools and "read_file" in orch_tools
        assert "research_agent" in orch_tools and "quality_assurance" in orch_tools
        data_tools = set().union(*data.seen_tools)
        assert {"query", "execute_statement", "profile_dataset", "read_file"} <= data_tools and "delete_file" not in data_tools
        code_tools = set().union(*coding.seen_tools)
        assert {"run_python", "delete_file", "analyze_project"} <= code_tools and "web_search" not in code_tools
        writer_tools = set().union(*ScriptedModel.registry[P.WRITER].seen_tools)
        assert writer_tools == set() or ("run_python" not in writer_tools and "execute_statement" not in writer_tools)
        qa_tools = set().union(*qa.seen_tools)
        assert "execute_statement" not in qa_tools and "write_file" not in qa_tools and "query" in qa_tools
        # audit of approvals
        rows = nx.db._conn.execute("select tool, decision from approvals").fetchall()
        assert [(r["tool"], r["decision"]) for r in rows] == [("run_python", "approved")]


async def test_selected_agents_filter_orchestrator_tools(system_factory):
    from nexus.orchestrator.system import NexusSystem

    orch = ScriptedModel(P.ORCHESTRATOR, ["I can handle this request directly."])
    ScriptedModel(P.CODING); ScriptedModel(P.RESEARCH); ScriptedModel(P.DATA)
    ScriptedModel(P.WEB); ScriptedModel(P.WRITER); ScriptedModel(P.QA)

    async with NexusSystem(system_factory) as nx:
        res = await nx.run_task(
            "Give a short greeting",
            session_id="selected-agents",
            selected_agents=frozenset({"coding_agent", "research_agent", "data_analyst_agent"}),
        )

    assert res.ok
    available = set().union(*orch.seen_tools)
    assert {"coding_agent", "research_agent", "data_analyst_agent", "quality_assurance"} <= available
    assert {"web_research_agent", "content_writer_agent"}.isdisjoint(available)

async def test_rejected_approval_is_respected(system_factory):
    from nexus.orchestrator.system import NexusSystem

    ScriptedModel(P.ORCHESTRATOR, [
        lambda _: [call("coding_agent", input="run something")],
        lambda _: [call("quality_assurance", input="review")],
        "Could not run the code (not permitted).",
    ])
    coding = ScriptedModel(P.CODING, [
        lambda _: [call("run_python", code="print(1)")],
        lambda _: "The human rejected running code.",
    ])
    ScriptedModel(P.QA, [json.dumps({"verdict": "APPROVED", "confidence": 0.5, "summary": "ok"})])

    async def deny(req):
        return False

    async with NexusSystem(system_factory, approval=deny) as nx:
        res = await nx.run_task("run code", session_id="t2")
        assert res.ok
        rows = nx.db._conn.execute("select decision from approvals").fetchall()
        assert [r["decision"] for r in rows] == ["rejected"]
        # the model was told the action was rejected
        assert "rejected" in json.dumps(coding.inputs[-1], default=str).lower()


async def test_qa_gate_forces_review_and_revision(system_factory):
    """Orchestrator skips QA -> system runs it; NEEDS_REVISION sends work back to the orchestrator."""
    from nexus.orchestrator.system import NexusSystem

    orch = ScriptedModel(P.ORCHESTRATOR, [
        lambda _: [call("web_research_agent", input="find x")],
        "DRAFT answer",                                       # no QA call by the orchestrator
        "REVISED answer",                                     # after the gate's NEEDS_REVISION
    ])
    ScriptedModel(P.WEB, ["web summary"])
    ScriptedModel(P.QA, [json.dumps({"verdict": "NEEDS_REVISION", "confidence": 0.8, "summary": "bad",
                                     "issues": [{"severity": "major", "description": "no sources", "suggested_fix": "add"}]})])

    async with NexusSystem(system_factory, approval=lambda r: None) as nx:
        res = await nx.run_task("find x", session_id="t3")
        assert res.output == "REVISED answer"
        assert res.qa_verdict == "REVISED after QA"


async def test_handoff_inside_delegated_run(system_factory):
    """Data Analyst hands off to Content Writer; the writer's text becomes the tool result."""
    from nexus.orchestrator.system import NexusSystem

    ScriptedModel(P.ORCHESTRATOR, [
        lambda _: [call("data_analyst_agent", input="analyse and write a report")],
        lambda _: [call("quality_assurance", input="review")],
        "Done.",
    ])
    ScriptedModel(P.DATA, [lambda _: [call("transfer_to_content_writing_agent")]])
    writer = ScriptedModel(P.WRITER, ["# Report written by the writer"])
    ScriptedModel(P.QA, [json.dumps({"verdict": "APPROVED", "confidence": 1, "summary": "ok"})])

    async with NexusSystem(system_factory, approval=lambda r: None) as nx:
        res = await nx.run_task("report please", session_id="t4")
        assert res.ok and res.output == "Done."
        kinds = [(e["kind"], e["detail"]) for e in nx.db.list_events(res.task_id)]
        assert any(k == "handoff" and "Content Writing Agent" in (d or "") for k, d in kinds)
        assert writer.steps == []
