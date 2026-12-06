"""Tests for local function tools (invoked through the SDK's tool interface)."""
import json
import tempfile
from pathlib import Path

import pytest
from agents import RunContextWrapper
from agents.tool_context import ToolContext

pytestmark = pytest.mark.asyncio


@pytest.fixture
def ws(monkeypatch):
    tmp = tempfile.mkdtemp()
    monkeypatch.setenv("NEXUS_WORKSPACE", f"{tmp}/ws")
    monkeypatch.setenv("NEXUS_DB_PATH", f"{tmp}/n.db")
    from nexus.config import settings as cfg
    cfg.get_settings.cache_clear()
    root = cfg.get_settings().workspace
    yield root
    cfg.get_settings.cache_clear()


async def invoke(tool, **args) -> str:
    ctx = ToolContext(context=None, tool_name=tool.name, tool_call_id="c1", tool_arguments=json.dumps(args))
    return str(await tool.on_invoke_tool(ctx, json.dumps(args)))


async def test_data_tools_end_to_end(ws):
    from nexus.tools import data_tools as d

    (ws / "sales.csv").write_text("region,units,price\nN,10,2.5\nN,10,2.5\nS,5,\nS,7,3.0\nE, ,1.0\n")
    prof = await invoke(d.profile_dataset, path="sales.csv")
    assert "Rows: 5" in prof and "Duplicate rows: 1" in prof

    rep = await invoke(d.clean_dataset, path="sales.csv", output_path="outputs/clean.csv", numeric_fill="median")
    assert "Removed 1 duplicate" in rep and (ws / "outputs/clean.csv").exists()

    agg = await invoke(d.aggregate_dataset, path="outputs/clean.csv", group_by=["region"], metrics=["units"], agg="sum")
    assert "N" in agg and "S" in agg

    chart = await invoke(d.create_chart, path="outputs/clean.csv", kind="bar", x="region", y="units", output_path="outputs/c.png")
    assert "saved" in chart and (ws / "outputs/c.png").stat().st_size > 1000

    assert "escapes" in await invoke(d.profile_dataset, path="../../etc/passwd")
    assert "Error" in await invoke(d.profile_dataset, path="missing.csv")


async def test_code_tools(ws):
    from nexus.tools import code_tools as c

    (ws / "proj").mkdir()
    (ws / "proj/app.py").write_text("import os\nimport sys\n\ndef f():\n    try:\n        return sys.argv\n    except:\n        pass\n# TODO fix\n")
    (ws / "proj/bad.py").write_text("def broken(:\n")
    out = await invoke(c.analyze_project, path="proj")
    assert "function f" in out and "SYNTAX ERROR" in out and "TODO" in out
    lint = await invoke(c.check_python_syntax, path="proj/app.py")
    assert "unused import 'os'" in lint and "bare 'except:'" in lint
    assert "SyntaxError" in await invoke(c.check_python_syntax, path="proj/bad.py")


async def test_task_history_and_memory_db(ws):
    from nexus.database.db import Database
    from nexus.memory.task_history import TaskHistory
    from nexus.memory.vector_memory import VectorMemory, _cosine

    db = Database(ws.parent / "t.db")
    h = TaskHistory(db)
    t = h.start("s1", "do a thing")
    h.complete(t.id, "done it")
    assert "done it" in h.summary_for_prompt("s1")
    assert _cosine([1, 0], [1, 0]) == pytest.approx(1.0) and _cosine([1, 0], [0, 1]) == 0

    class FakeEmb:  # deterministic stand-in for the embeddings API
        class embeddings:
            @staticmethod
            async def create(model, input):
                vec = [1.0, 0.0] if "cat" in input else [0.0, 1.0]
                return type("R", (), {"data": [type("D", (), {"embedding": vec})]})
    vm = VectorMemory(db, client=FakeEmb())
    await vm.remember("the cat sat", "s1")
    await vm.remember("stock prices rose", "s1")
    hits = await vm.recall("my cat")
    assert hits and "cat" in hits[0]["text"] and len(hits) == 1
