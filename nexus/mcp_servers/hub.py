"""MCP hub: starts/connects all MCP servers once, shares the connections, and enforces
per-agent tool permissions and human-approval policy.

* stdio servers (filesystem, web_search, database, custom) are launched as Python subprocesses
  with a minimal environment (the OpenAI key is never passed to them).
* The GitHub server is GitHub's official remote MCP server over Streamable HTTP and is only
  enabled when GITHUB_PERSONAL_ACCESS_TOKEN is set.
* Connection failures and timeouts never crash the system: failed servers are dropped (and
  retried on demand with `reconnect`), and agents simply lose those tools.
"""
from __future__ import annotations

import logging
import sys
from typing import Any

from agents.mcp import (MCPServer, MCPServerManager, MCPServerStdio, MCPServerStreamableHttp,
                        ToolFilterContext)

from nexus.config.settings import ROOT, Settings
from nexus.mcp_servers.permissions import PERMISSIONS
from nexus.orchestrator.approvals import SENSITIVE_MCP_TOOLS

log = logging.getLogger(__name__)

LOCAL_SERVERS = {
    "filesystem": "nexus.mcp_servers.filesystem_server",
    "web_search": "nexus.mcp_servers.web_search_server",
    "database": "nexus.mcp_servers.database_server",
    "custom": "nexus.mcp_servers.custom_server",
}


def _is_readonly(tool: Any) -> bool:
    ann = getattr(tool, "annotations", None)
    return bool(ann and getattr(ann, "readOnlyHint", False))


def _make_tool_filter(server_name: str):
    """Dynamic filter: decides per requesting agent which of the server's tools it may see."""

    def _filter(ctx: ToolFilterContext, tool: Any) -> bool:
        allowed = PERMISSIONS.get(ctx.agent.name, {}).get(server_name)
        if allowed is None:
            return False
        if allowed == "*":
            return True
        if allowed == "readonly":
            return _is_readonly(tool)
        return tool.name in allowed  # type: ignore[operator]

    return _filter


def _make_approval_policy(server_name: str):
    """True => the SDK pauses the run and asks a human before executing the tool."""
    sensitive = SENSITIVE_MCP_TOOLS.get(server_name, set())

    def _needs_approval(_run_ctx: Any, _agent: Any, tool: Any) -> bool:
        if tool.name in sensitive:
            return True
        if server_name == "github":
            return not _is_readonly(tool)  # any GitHub write requires approval
        return False

    return _needs_approval


class McpHub:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.servers: dict[str, MCPServer] = {}
        self._manager: MCPServerManager | None = None
        self._build()

    # -------------------------------------------------------------- build
    def _build(self) -> None:
        s = self.settings
        timeout = s.mcp_timeout
        env = {
            "NEXUS_WORKSPACE": str(s.workspace),
            "NEXUS_ANALYTICS_DB": str(s.db_path.parent / "analytics.db"),
        }
        for name, module in LOCAL_SERVERS.items():
            self.servers[name] = MCPServerStdio(
                name=name,
                params={"command": sys.executable, "args": ["-m", module], "cwd": str(ROOT), "env": env},
                cache_tools_list=True,
                client_session_timeout_seconds=timeout,
                max_retry_attempts=2,
                tool_filter=_make_tool_filter(name),
                require_approval=_make_approval_policy(name),
            )
        if s.github_token:
            self.servers["github"] = MCPServerStreamableHttp(
                name="github",
                params={
                    "url": s.github_mcp_url,
                    "headers": {"Authorization": f"Bearer {s.github_token}"},
                    "timeout": timeout,
                    "sse_read_timeout": 300,
                },
                cache_tools_list=True,
                client_session_timeout_seconds=timeout,
                max_retry_attempts=2,
                tool_filter=_make_tool_filter("github"),
                require_approval=_make_approval_policy("github"),
            )
        else:
            log.info("GitHub MCP disabled (set GITHUB_PERSONAL_ACCESS_TOKEN to enable)")

    # ---------------------------------------------------------- lifecycle
    async def start(self) -> "McpHub":
        self._manager = MCPServerManager(
            list(self.servers.values()),
            connect_timeout_seconds=self.settings.mcp_timeout,
            cleanup_timeout_seconds=10,
            drop_failed_servers=True,
            connect_in_parallel=True,
        )
        await self._manager.connect_all()
        for srv, err in list(self._manager.errors.items()):
            log.error("MCP server %s failed to connect: %s", getattr(srv, "name", srv), err)
        log.info("MCP servers active: %s", ", ".join(s.name for s in self._manager.active_servers) or "none")
        return self

    async def stop(self) -> None:
        if self._manager:
            await self._manager.cleanup_all()

    async def reconnect(self) -> list[str]:
        """Retry servers that failed to connect; returns the names now active."""
        if self._manager:
            await self._manager.reconnect(failed_only=True)
        return self.active_names

    async def __aenter__(self) -> "McpHub":
        return await self.start()

    async def __aexit__(self, *exc: Any) -> None:
        await self.stop()

    # -------------------------------------------------------------- query
    @property
    def active_names(self) -> list[str]:
        return [s.name for s in (self._manager.active_servers if self._manager else [])]

    @property
    def failed_names(self) -> dict[str, str]:
        if not self._manager:
            return {}
        return {getattr(s, "name", str(s)): str(e) for s, e in self._manager.errors.items()}

    def for_agent(self, agent_name: str) -> list[MCPServer]:
        """Connected servers this agent has at least some permission on."""
        perms = PERMISSIONS.get(agent_name, {})
        active = self._manager.active_servers if self._manager else []
        return [s for s in active if s.name in perms]
