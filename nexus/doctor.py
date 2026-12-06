"""`python -m nexus doctor`: verify configuration, OpenAI models and MCP servers."""
from __future__ import annotations

import sys

from nexus.config.settings import Settings
from nexus.mcp_servers.hub import McpHub

OK, BAD, WARN = "\033[32m✔\033[0m", "\033[31m✘\033[0m", "\033[33m!\033[0m"


async def run_doctor(s: Settings) -> int:
    problems = 0
    print(f"Python {sys.version.split()[0]}   workspace={s.workspace}   db={s.db_path}")

    # ---- Provider key + models
    api_key = s.groq_api_key if s.provider == "groq" else s.openai_api_key
    if not api_key:
        key_name = "GROQ_API_KEY" if s.provider == "groq" else "OPENAI_API_KEY"
        print(f"{BAD} {key_name} not set (copy .env.example to .env)")
        problems += 1
    else:
        try:
            from openai import AsyncOpenAI

            client_options = {"api_key": api_key}
            if s.provider == "groq":
                client_options["base_url"] = s.groq_base_url
            client = AsyncOpenAI(**client_options)
            models = {m.id: m async for m in client.models.list()}
            print(f"{OK} {s.provider.title()} API reachable ({len(models)} models visible)")
            for label, mid in (("NEXUS_MODEL", s.model), ("NEXUS_FAST_MODEL", s.fast_model)):
                m = models.get(mid)
                if m is None:
                    print(f"{BAD} {label}={mid} is NOT available to this key. Pick another ID from the list below.")
                    problems += 1
                else:
                    shutdown = getattr(m, "shutdown_date", None) or (getattr(m, "model_extra", None) or {}).get("shutdown_date")
                    print(f"{WARN if shutdown else OK} {label}={mid}" + (f"  (scheduled shutdown: {shutdown})" if shutdown else ""))
            if any(m not in models for m in (s.model, s.fast_model)):
                print("   available:", ", ".join(sorted(models)[:60]), "…")
        except Exception as e:
            print(f"{BAD} OpenAI check failed: {type(e).__name__}: {e}")
            problems += 1

    # ---- MCP servers
    async with McpHub(s) as hub:
        for name in hub.servers:
            if name in hub.active_names:
                srv = next(x for x in hub.servers.values() if x.name == name)
                # raw session listing: the SDK-level list_tools() applies per-agent permission filters
                tools = (await srv.session.list_tools()).tools  # type: ignore[attr-defined]
                print(f"{OK} MCP '{name}': {len(tools)} tools ({', '.join(t.name for t in tools)})")
            else:
                err = hub.failed_names.get(name, "not connected")
                print(f"{BAD} MCP '{name}': {err}")
                problems += 1
        if "github" not in hub.servers:
            print(f"{WARN} MCP 'github' disabled (no GITHUB_PERSONAL_ACCESS_TOKEN)")
    print("\nAll good." if not problems else f"\n{problems} problem(s) found.")
    return 1 if problems else 0
