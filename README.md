# NexusAI – Autonomous Multi-Agent AI System

A command-line multi-agent system built with the **OpenAI Agents SDK** and the **official MCP Python SDK**.
An Orchestrator plans a task, delegates to specialist agents (in parallel where possible), the agents use
MCP tools, a QA agent reviews the result, and the Orchestrator returns one final answer.

## Architecture

```
                         ┌─────────────────────────┐
   user ──► CLI/API ───► │   NexusSystem           │  DB • memory • MCP hub • approvals • QA gate
                         └───────────┬─────────────┘
                                     ▼
                         ┌─────────────────────────┐   plan / monitor / aggregate
                         │   Orchestrator Agent    │   (parallel tool calls)
                         └─┬──────┬──────┬──────┬──┴──────┬───────────┐
          research_agent ◄─┘      │      │      │         │           └─► quality_assurance
          web_research_agent ◄────┘      │      │         │                 (structured QAReport)
          coding_agent ◄─────────────────┘      │         │
          data_analyst_agent ◄──────────────────┘         │
          content_writer_agent ◄──────────────────────────┘

   Specialists are exposed to the orchestrator as tools (delegation + parallelism).
   Inside a delegated run, specialists use handoffs to pass work on:
     Web Research ─► Research ─► Content Writer        Data Analyst ─► Content Writer
   All agents share one TaskContext (notes board, task id, DB) → agent-to-agent collaboration.
```

| Layer | What it does |
|---|---|
| `nexus/agents/` | 7 agents with distinct roles/instructions (+ shared base, retry settings, `QAReport` model) |
| `nexus/orchestrator/` | `NexusSystem`, shared `TaskContext`, run hooks (audit trail), human-approval loop, QA gate |
| `nexus/mcp_servers/` | 4 Python MCP servers (filesystem, web_search, database, custom), GitHub remote client, per-agent permissions, `McpHub` |
| `nexus/tools/` | Local function tools: data analysis (pandas/matplotlib), code analysis, shared notes, planning, memory |
| `nexus/memory/` | Conversation memory (SDK `SQLiteSession`), persistent task history, optional vector memory |
| `nexus/database/` | SQLite: tasks, subtasks, events, approvals audit, vector memories |
| `nexus/workflows/` | Built-in workflows (research-report, code-review, data-report, compare) + parallel batch runner |
| `nexus/config/` | Settings (pydantic-settings, env vars), logging |
| `tests/` | 12 offline tests, including an end-to-end run with a scripted fake LLM |

> The spec's folders live inside the `nexus/` package because a top-level `agents/` folder would
> shadow the OpenAI Agents SDK, whose import name is also `agents`.

## MCP servers

| Server | Transport | Tools | Notes |
|---|---|---|---|
| filesystem | stdio | list/read/write/append/search/info/mkdir/delete | Sandboxed to `NEXUS_WORKSPACE`; blocks `..` and symlink escapes |
| web_search | stdio | `web_search`, `fetch_page` | DuckDuckGo via `ddgs`; fetch blocks SSRF (private/loopback IPs, non-http, redirects re-checked) |
| database | stdio | list_tables, describe_table, `query`, `execute_statement` | SQLite `data/analytics.db`, separate from system state; reads use a read-only connection |
| custom | stdio | calculator, current_datetime, text_statistics, `run_python` | AST-safe calculator; `run_python` = resource-limited subprocess with scrubbed env |
| github | Streamable HTTP | GitHub's official remote MCP server | Enabled only if `GITHUB_PERSONAL_ACCESS_TOKEN` is set; every non-read-only tool needs approval |

**Permissions** (`nexus/mcp_servers/permissions.py`) are least-privilege per agent, enforced with the SDK's
dynamic tool filter on one shared connection per server (e.g. only the Web agents can search the web, only
the Writer/Data/Coding agents can write files, QA is read-only). **Failures**: servers connect with timeouts
in parallel; a server that fails is dropped and the rest keep working (`/servers` retries it).

## Human approval for sensitive actions

Paused for your approval: `run_python`, `delete_file`, `execute_statement` (SQL writes) and any GitHub write.
You answer `y` / `N` / `a` (always, this tool, this session). Every decision is stored in the `approvals` table.
Parallel agents asking at once are queued so prompts never interleave.

## Install

```bash
python3 -m venv .venv && source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                       # set provider key and model IDs in .env
python -m nexus doctor                                     # checks provider, models and MCP servers
```

Requires Python 3.10+ (tested on 3.12). Node is **not** needed.

The default provider is Groq (`openai/gpt-oss-120b` for the main model and `openai/gpt-oss-20b` for the fast model).
Set `GROQ_API_KEY` in your environment; on Railway, add it under the service's Variables, along with
`NEXUS_PROVIDER=groq`. Override `NEXUS_MODEL` and `NEXUS_FAST_MODEL` with model IDs available to your Groq account
if needed. The Groq provider uses its OpenAI-compatible Chat Completions API; requests go to Groq, not OpenAI.
No OpenAI key is needed with the default Groq configuration. Keep `NEXUS_VECTOR_MEMORY=false` (the default),
since the optional vector-memory feature uses OpenAI embeddings. To use OpenAI instead, set
`NEXUS_PROVIDER=openai` and configure `OPENAI_API_KEY`, `NEXUS_MODEL`, and `NEXUS_FAST_MODEL`. Optional vector
memory still requires `OPENAI_API_KEY` because embeddings are provided by OpenAI.

## Run

```bash
python -m nexus                                   # interactive session
python -m nexus run "Compare PostgreSQL and SQLite for a small SaaS, with sources"
python -m nexus workflow research-report "solid-state batteries"
python -m nexus workflow data-report sales.csv    # file must be inside ./workspace
python -m nexus history
python -m nexus --session projectA                # conversation memory persists per session id
uvicorn nexus.api:app --port 8000                 # optional API (no UI); sensitive actions are denied unless NEXUS_AUTO_APPROVE=true
```

Railway/Railpack uses `railpack.json` to start the API on the platform-provided `PORT`. The API has no
authentication, so add an authentication layer before exposing it publicly.

Interactive commands: `/help /workflows /workflow <name> <arg> /servers /history /session [id] /new /quit`.

Example tasks:
- *"Research the latest approaches to RAG evaluation, then write a 1-page brief to reports/rag.md"* → web + research + writer + QA
- *"Analyse sales.csv, clean it, chart revenue by region and write a summary"* → data analyst (→ writer) + QA
- *"Write a Python script that dedupes a CSV, test it, and save it to tools/dedupe.py"* → coding (run_python approval) + QA

Put your data/code files in `./workspace` (the agents' sandbox); outputs appear in `workspace/outputs`, `workspace/reports`.

## Memory

1. **Conversation memory** – SDK `SQLiteSession` per session id (survives restarts).
2. **Task history** – every task, plan item, event and result in SQLite; agents can call `recent_tasks`.
3. **Vector memory (optional)** – `NEXUS_VECTOR_MEMORY=true` stores task outcomes + facts as OpenAI embeddings in SQLite;
   agents use `recall_memory` / `remember_fact`. Brute-force cosine search is fine for thousands of entries; swap in pgvector/Chroma for more.

## Configuration

See `.env.example`. Key settings: `NEXUS_PROVIDER`, `OPENAI_API_KEY`, `GROQ_API_KEY`, `GROQ_BASE_URL`,
`NEXUS_MODEL`, `NEXUS_FAST_MODEL`, `NEXUS_MAX_TURNS`,
`NEXUS_MAX_RETRIES` (SDK-managed model retries with backoff on 429/5xx/network errors), `NEXUS_MCP_TIMEOUT`,
`NEXUS_TRACING`, `GITHUB_PERSONAL_ACCESS_TOKEN`. Logs: console + `logs/nexusai.log`; audit trail in the `events` table.

## Tests

```bash
pytest -q
```
The end-to-end tests run the real orchestration, real MCP subprocesses and real approval flow against a scripted
fake model (no API key or network needed): parallel delegation, nested approvals (approve/reject), per-agent tool
permissions, shared context, handoffs, the QA gate and revision loop.

## Known limits (please read)

- **Model APIs are not verified live by the offline test suite.** Run `python -m nexus doctor` first. Model IDs
  change quickly; `doctor` checks the configured provider and selected model IDs. Override via `NEXUS_MODEL` /
  `NEXUS_FAST_MODEL`.
- `run_python` limits CPU/memory/time/file size and hides your API keys, but it is **not a security boundary against
  hostile code** (it can still use the network and read files the OS user can). For untrusted code, run NexusAI inside a container.
- Web search uses the unofficial `ddgs` package (scrapes DuckDuckGo); it can be rate-limited. Swap `web_search` in
  `web_search_server.py` for Tavily/Brave/Bing if you need an SLA.
- The GitHub remote MCP connection could not be tested without a token; it follows GitHub's documented Streamable HTTP setup.
- Subtask records are written by the orchestrator via tools, so their quality depends on the model following instructions.
