"""Command-line interface for NexusAI."""
from __future__ import annotations

import argparse
import asyncio
import logging
import sys
import uuid

from nexus.config.logging_config import setup_logging
from nexus.config.settings import get_settings
from nexus.orchestrator.approvals import CliApprovalHandler
from nexus.orchestrator.system import NexusSystem
from nexus.workflows.templates import WORKFLOWS, run_workflow

DIM, BOLD, GREEN, RED, RESET = "\033[2m", "\033[1m", "\033[32m", "\033[31m", "\033[0m"
HELP = f"""{BOLD}NexusAI commands{RESET}
  /help               this help
  /workflows          list built-in workflows
  /workflow <name> <arg>   run a workflow (e.g. /workflow research-report solid-state batteries)
  /servers            show MCP server status
  /history            recent tasks (persistent)
  /session [id]       show or switch the conversation session
  /new                start a fresh session
  /quit               exit
Anything else is sent to the orchestrator as a task."""


def _progress(msg: str) -> None:
    print(f"{DIM}{msg}{RESET}", flush=True)


def _print_result(res) -> None:
    color = GREEN if res.ok else RED
    print(f"\n{color}{BOLD}━━ Result (task #{res.task_id}) ━━{RESET}\n{res.output}")
    meta = []
    if res.delegations:
        meta.append("agents: " + ", ".join(res.delegations))
    if res.qa_verdict:
        meta.append(f"QA: {res.qa_verdict}")
    if meta:
        print(f"{DIM}[{' | '.join(meta)}]{RESET}")
    print()


async def _repl(nx: NexusSystem, session_id: str) -> None:
    print(f"{BOLD}NexusAI{RESET} multi-agent system ready. Session '{session_id}'. Type /help for commands.\n")
    while True:
        try:
            line = (await asyncio.to_thread(input, f"{BOLD}nexus>{RESET} ")).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if not line:
            continue
        if line.startswith("/"):
            cmd, _, rest = line.partition(" ")
            if cmd in ("/quit", "/exit"):
                return
            elif cmd == "/help":
                print(HELP)
            elif cmd == "/workflows":
                for w in WORKFLOWS.values():
                    print(f"  {w.name} {w.arg_hint} - {w.description}")
            elif cmd == "/servers":
                print("active:", ", ".join(nx.hub.active_names) or "none")
                for k, v in nx.hub.failed_names.items():
                    print(f"{RED}failed:{RESET} {k}: {v}")
                if nx.hub.failed_names:
                    print("retrying…", ", ".join(await nx.hub.reconnect()))
            elif cmd == "/history":
                for t in nx.history.recent(limit=10):
                    print(f"  #{t.id} [{t.status}] ({t.session_id}) {t.request[:80]}")
            elif cmd == "/session":
                if rest:
                    session_id = rest.strip()
                print("session:", session_id)
            elif cmd == "/new":
                session_id = uuid.uuid4().hex[:8]
                print("new session:", session_id)
            elif cmd == "/workflow":
                name, _, arg = rest.partition(" ")
                if name not in WORKFLOWS or not arg.strip():
                    print("usage: /workflow <name> <argument>   (see /workflows)")
                    continue
                _print_result(await run_workflow(nx, name, arg.strip(), session_id))
            else:
                print("unknown command; /help")
            continue
        try:
            _print_result(await nx.run_task(line, session_id=session_id))
        except KeyboardInterrupt:
            print("\n(interrupted)")


async def _main_async(args: argparse.Namespace) -> int:
    setup_logging()
    settings = get_settings()
    if args.command == "doctor":
        from nexus.doctor import run_doctor
        return await run_doctor(settings)

    if args.auto_approve:
        settings.auto_approve = True
    try:
        async with NexusSystem(settings, approval=CliApprovalHandler(), progress=_progress) as nx:
            session = args.session or "default"
            if args.command == "run":
                res = await nx.run_task(" ".join(args.task), session_id=session)
                _print_result(res)
                return 0 if res.ok else 1
            if args.command == "workflow":
                res = await run_workflow(nx, args.name, " ".join(args.arg), session)
                _print_result(res)
                return 0 if res.ok else 1
            if args.command == "history":
                for t in nx.history.recent(limit=args.limit):
                    print(f"#{t.id} [{t.status}] ({t.session_id}) {t.created_at} {t.request[:90]}")
                return 0
            await _repl(nx, session)
            return 0
    except RuntimeError as e:
        print(f"{RED}Error:{RESET} {e}", file=sys.stderr)
        return 2


def main() -> None:
    p = argparse.ArgumentParser(prog="nexus", description="NexusAI - autonomous multi-agent system")
    p.add_argument("--session", help="conversation session id (memory persists per session)")
    p.add_argument("--auto-approve", action="store_true", help="approve sensitive actions automatically (use with care)")
    sub = p.add_subparsers(dest="command")
    r = sub.add_parser("run", help="run one task and exit"); r.add_argument("task", nargs="+")
    w = sub.add_parser("workflow", help="run a built-in workflow"); w.add_argument("name", choices=list(WORKFLOWS)); w.add_argument("arg", nargs="+")
    h = sub.add_parser("history", help="show recent tasks"); h.add_argument("--limit", type=int, default=15)
    sub.add_parser("doctor", help="check configuration, models and MCP servers")
    args = p.parse_args()
    try:
        sys.exit(asyncio.run(_main_async(args)))
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == "__main__":
    main()
