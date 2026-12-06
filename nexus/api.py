"""NexusAI web API + UI. Run: uvicorn nexus.api:app --port 8000  ->  http://localhost:8000

Live progress is streamed over SSE (/api/events); sensitive actions are approved from the browser.
Bind to localhost only and add authentication before exposing it.
"""
from __future__ import annotations

import asyncio
import json
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from nexus.config.logging_config import setup_logging
from nexus.config.settings import get_settings
from nexus.mcp_servers import permissions as P
from nexus.orchestrator.approvals import ApprovalRequest
from nexus.orchestrator.system import NexusSystem
from nexus.workflows.templates import WORKFLOWS

ROLES = {
    P.ORCHESTRATOR: ("orchestrator", "Plans, delegates in parallel, monitors and aggregates the final answer."),
    P.RESEARCH: ("research_agent", "Deep multi-source research with cited reports."),
    P.WEB: ("web_research_agent", "Live web lookups, fact extraction and source comparison."),
    P.CODING: ("coding_agent", "Writes, debugs, reviews and runs code; GitHub workflows."),
    P.DATA: ("data_analyst_agent", "Cleans, analyses and visualises CSV/Excel/JSON and SQL."),
    P.WRITER: ("content_writer_agent", "Reports, emails, summaries and documentation."),
    P.QA: ("quality_assurance", "Independent review and verification of every result."),
}
FREE_TASK_AGENTS = {"coding_agent", "research_agent", "data_analyst_agent"}


class Bus:
    def __init__(self) -> None:
        self.subs: set[asyncio.Queue] = set()
        self.loop: Optional[asyncio.AbstractEventLoop] = None

    def publish(self, ev: dict) -> None:
        if self.loop:
            for q in list(self.subs):
                self.loop.call_soon_threadsafe(q.put_nowait, ev)


bus = Bus()
pending: dict[str, tuple[ApprovalRequest, asyncio.Future]] = {}
always: set[str] = set()
run_lock = asyncio.Lock()
current = {"run_id": None}
background: set[asyncio.Task] = set()


async def ask_approval(req: ApprovalRequest) -> bool:
    if req.tool in always:
        return True
    aid, fut = uuid.uuid4().hex[:8], asyncio.get_running_loop().create_future()
    pending[aid] = (req, fut)
    bus.publish({"type": "approval", "id": aid, "agent": req.agent, "tool": req.tool, "args": req.pretty()})
    try:
        return await asyncio.wait_for(fut, 600)
    except asyncio.TimeoutError:
        return False
    finally:
        pending.pop(aid, None)
        bus.publish({"type": "approval_closed", "id": aid})


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging()
    bus.loop = asyncio.get_running_loop()
    s = get_settings()
    progress = lambda m: bus.publish({"type": "log", "run_id": current["run_id"], "msg": m})
    app.state.nexus = await NexusSystem(s, approval=ask_approval, progress=progress).start()
    yield
    await app.state.nexus.stop()


app = FastAPI(title="NexusAI", version="1.1", lifespan=lifespan)


class TaskIn(BaseModel):
    request: str = Field(min_length=1, max_length=20000)
    session_id: str = "default"
    workflow: Optional[str] = None  # if set, `request` is the workflow argument
    selected_agents: Optional[list[str]] = Field(default=None, max_length=3)


class Decision(BaseModel):
    decision: str  # approve | reject | always


async def _run(run_id: str, prompt: str, session_id: str,
               selected_agents: Optional[frozenset[str]] = None) -> None:
    nx: NexusSystem = app.state.nexus
    bus.publish({"type": "queued", "run_id": run_id})
    async with run_lock:
        current["run_id"] = run_id
        bus.publish({"type": "start", "run_id": run_id})
        res = await nx.run_task(prompt, session_id, selected_agents=selected_agents)
        bus.publish({"type": "done", "run_id": run_id, "task_id": res.task_id, "ok": res.ok, "output": res.output,
                     "agents": res.delegations, "qa_verdict": res.qa_verdict})
        current["run_id"] = None


@app.get("/api/health")
async def health():
    nx: NexusSystem = app.state.nexus
    return {"mcp_active": nx.hub.active_names, "mcp_failed": nx.hub.failed_names,
            "provider": nx.settings.provider, "model": nx.settings.model,
            "fast_model": nx.settings.fast_model, "auto_approve": nx.settings.auto_approve}


@app.post("/api/servers/reconnect")
async def reconnect():
    nx: NexusSystem = app.state.nexus
    await nx.hub.reconnect()
    return await health()


@app.get("/api/agents")
async def agents():
    return [{"name": n, "key": k, "role": r, "servers": sorted(P.PERMISSIONS.get(n, {}))} for n, (k, r) in ROLES.items()]


@app.get("/api/workflows")
async def workflows():
    return [{"name": w.name, "description": w.description, "arg_hint": w.arg_hint} for w in WORKFLOWS.values()]


@app.post("/api/tasks", status_code=202)
async def create_task(body: TaskIn):
    prompt = body.request
    if body.workflow and body.selected_agents is not None:
        raise HTTPException(400, "Agent selection is available for free tasks only")
    if body.selected_agents is not None:
        unknown = set(body.selected_agents) - FREE_TASK_AGENTS
        if unknown:
            raise HTTPException(400, f"Unknown selected agent(s): {', '.join(sorted(unknown))}")
    if body.workflow:
        wf = WORKFLOWS.get(body.workflow)
        if not wf:
            raise HTTPException(400, f"Unknown workflow '{body.workflow}'")
        prompt = wf.prompt(body.request)
    run_id = uuid.uuid4().hex[:8]
    selected_agents = frozenset(body.selected_agents) if body.selected_agents is not None else None
    t = asyncio.create_task(_run(run_id, prompt, body.session_id, selected_agents))
    background.add(t)
    t.add_done_callback(background.discard)
    return {"run_id": run_id}


@app.get("/api/tasks")
async def list_tasks(session_id: Optional[str] = None, limit: int = 30):
    return [t.model_dump() for t in app.state.nexus.history.recent(session_id, limit)]


@app.get("/api/tasks/{task_id}")
async def get_task(task_id: int):
    nx: NexusSystem = app.state.nexus
    t = nx.db.get_task(task_id)
    if not t:
        raise HTTPException(404, "task not found")
    return {**t.model_dump(), "subtasks": [s.model_dump() for s in nx.db.list_subtasks(task_id)],
            "events": nx.db.list_events(task_id)}


@app.get("/api/approvals")
async def approvals():
    return [{"id": i, "agent": r.agent, "tool": r.tool, "args": r.pretty()} for i, (r, _) in pending.items()]


@app.post("/api/approvals/{aid}")
async def decide(aid: str, body: Decision):
    item = pending.get(aid)
    if not item:
        raise HTTPException(404, "approval not pending")
    req, fut = item
    if body.decision == "always":
        always.add(req.tool)
    if not fut.done():
        fut.set_result(body.decision in ("approve", "always"))
    return {"ok": True}


@app.get("/api/events")
async def events():
    q: asyncio.Queue = asyncio.Queue()
    bus.subs.add(q)

    async def gen():
        try:
            yield "retry: 3000\n\n"
            while True:
                try:
                    ev = await asyncio.wait_for(q.get(), 15)
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
                    continue
                yield f"data: {json.dumps(ev)}\n\n"
        finally:
            bus.subs.discard(q)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


FRONTEND = Path(__file__).resolve().parents[1] / "frontend"
app.mount("/", StaticFiles(directory=FRONTEND, html=True), name="ui")
