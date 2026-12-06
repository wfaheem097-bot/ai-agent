"""Tests for the MCP servers (spawned as real stdio subprocesses) and hub failure handling."""
import os
import sys
import tempfile
from pathlib import Path

import pytest
from agents.mcp import MCPServerStdio

from tests.conftest import ROOT

pytestmark = pytest.mark.asyncio


def _server(module: str, tmp: str, **extra) -> MCPServerStdio:
    env = {"NEXUS_WORKSPACE": f"{tmp}/ws", "NEXUS_ANALYTICS_DB": f"{tmp}/a.db"}
    return MCPServerStdio(params={"command": sys.executable, "args": ["-m", f"nexus.mcp_servers.{module}"],
                                  "cwd": str(ROOT), "env": env}, client_session_timeout_seconds=30, **extra)


async def _text(srv, tool, **args) -> str:
    r = await srv.call_tool(tool, args)
    return r.content[0].text


async def test_filesystem_sandbox():
    tmp = tempfile.mkdtemp()
    async with _server("filesystem_server", tmp) as fs:
        assert "Wrote" in await _text(fs, "write_file", path="a/b.txt", content="hello")
        assert "1: hello" in await _text(fs, "read_file", path="a/b.txt")
        assert "escapes workspace" in await _text(fs, "read_file", path="../../etc/passwd")
        assert "escapes workspace" in await _text(fs, "write_file", path="/etc/evil", content="x")
        os.symlink("/etc", f"{tmp}/ws/link")
        assert "escapes workspace" in await _text(fs, "read_file", path="link/passwd")
        assert "Deleted" in await _text(fs, "delete_file", path="a/b.txt")


async def test_database_read_only_guard():
    tmp = tempfile.mkdtemp()
    async with _server("database_server", tmp) as db:
        assert "OK" in await _text(db, "execute_statement", sql="CREATE TABLE t(x INT)")
        assert "OK" in await _text(db, "execute_statement", sql="INSERT INTO t VALUES (7)")
        assert "7" in await _text(db, "query", sql="SELECT * FROM t")
        assert "Error" in await _text(db, "query", sql="DROP TABLE t")
        assert "Error" in await _text(db, "query", sql="SELECT 1; DROP TABLE t")
        assert "Error" in await _text(db, "execute_statement", sql="ATTACH DATABASE 'x' AS y")
        assert "7" in await _text(db, "query", sql="SELECT * FROM t")  # table still there


async def test_custom_server_calculator_and_sandbox(monkeypatch):
    tmp = tempfile.mkdtemp()
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret")
    async with _server("custom_server", tmp) as c:
        assert await _text(c, "calculator", expression="sqrt(16)+2**3") == "12.0"
        assert "Error" in await _text(c, "calculator", expression="__import__('os').system('id')")
        assert "Error" in await _text(c, "calculator", expression="9**9**9")
        out = await _text(c, "run_python", code="import os; print(os.environ.get('OPENAI_API_KEY'))")
        assert "sk-secret" not in out and "None" in out
        assert "exceeded" in await _text(c, "run_python", code="while True: pass", timeout_seconds=2)


async def test_web_fetch_blocks_ssrf():
    tmp = tempfile.mkdtemp()
    async with _server("web_search_server", tmp) as w:
        for url in ("http://127.0.0.1:9/", "http://localhost/", "http://169.254.169.254/latest/meta-data/",
                    "http://10.0.0.1/", "file:///etc/passwd", "ftp://example.com/"):
            assert "Fetch failed" in await _text(w, "fetch_page", url=url), url


async def test_hub_survives_a_broken_server(monkeypatch):
    """A server that cannot start must be dropped, not crash the system."""
    from nexus.config import settings as cfg
    from nexus.mcp_servers.hub import McpHub

    tmp = tempfile.mkdtemp()
    monkeypatch.setenv("NEXUS_WORKSPACE", f"{tmp}/ws")
    monkeypatch.setenv("NEXUS_DB_PATH", f"{tmp}/n.db")
    monkeypatch.setenv("NEXUS_MCP_TIMEOUT", "8")
    cfg.get_settings.cache_clear()
    hub = McpHub(cfg.get_settings())
    hub.servers["custom"] = MCPServerStdio(name="custom", params={"command": sys.executable, "args": ["-c", "raise SystemExit(3)"]},
                                           client_session_timeout_seconds=5)
    async with hub:
        assert "custom" not in hub.active_names
        assert "custom" in hub.failed_names
        assert {"filesystem", "database", "web_search"} <= set(hub.active_names)
    cfg.get_settings.cache_clear()
