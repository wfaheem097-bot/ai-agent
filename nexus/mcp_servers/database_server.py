"""Database MCP server (stdio) over a SQLite analytics database.

This is deliberately a *separate* database from NexusAI's own task history, so
agents cannot tamper with system state. Reads go through a read-only SQLite
connection (mode=ro) and are additionally restricted to SELECT/WITH/EXPLAIN.
"""
from __future__ import annotations

import os
import re
import sqlite3
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

DB_PATH = Path(os.environ.get("NEXUS_ANALYTICS_DB", "./data/analytics.db")).expanduser().resolve()
DB_PATH.parent.mkdir(parents=True, exist_ok=True)
MAX_ROWS = 200

mcp = MCPServer("nexus-database", instructions=f"SQLite analytics database at {DB_PATH.name}.")
READ = ToolAnnotations(readOnlyHint=True)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=True)

_READ_RE = re.compile(r"^\s*(select|with|explain|pragma\s+table_info)\b", re.I)
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _ro() -> sqlite3.Connection:
    # create file lazily so mode=ro works on a fresh install
    sqlite3.connect(DB_PATH).close()
    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _format(rows: list[sqlite3.Row], cols: list[str]) -> str:
    if not rows:
        return "(0 rows)"
    out = [" | ".join(cols), " | ".join("---" for _ in cols)]
    for r in rows[:MAX_ROWS]:
        out.append(" | ".join("" if v is None else str(v)[:80] for v in tuple(r)))
    suffix = f"\n(showing {MAX_ROWS} of more rows)" if len(rows) > MAX_ROWS else f"\n({len(rows)} rows)"
    return "\n".join(out) + suffix


@mcp.tool(annotations=READ)
def list_tables() -> str:
    """List all tables in the analytics database."""
    with _ro() as c:
        rows = c.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall()
    return "\n".join(r["name"] for r in rows) or "(no tables yet)"


@mcp.tool(annotations=READ)
def describe_table(table: str) -> str:
    """Show columns and row count for a table."""
    if not _IDENT.match(table):
        return "Error: invalid table name"
    with _ro() as c:
        cols = c.execute(f'PRAGMA table_info("{table}")').fetchall()
        if not cols:
            return f"Error: table not found: {table}"
        n = c.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
    desc = "\n".join(f"- {r['name']} ({r['type'] or 'TEXT'}){' PRIMARY KEY' if r['pk'] else ''}" for r in cols)
    return f"{table}: {n} rows\n{desc}"


@mcp.tool(annotations=READ)
def query(sql: str) -> str:
    """Run a read-only SQL query (SELECT / WITH / EXPLAIN). Returns up to 200 rows as a table."""
    if not _READ_RE.match(sql) or ";" in sql.strip().rstrip(";"):
        return "Error: only a single read-only SELECT/WITH/EXPLAIN statement is allowed. Use execute_statement for writes."
    try:
        with _ro() as c:
            cur = c.execute(sql)
            rows = cur.fetchmany(MAX_ROWS + 1)
            cols = [d[0] for d in cur.description or []]
        return _format(rows, cols)
    except sqlite3.Error as e:
        return f"SQL error: {e}"


@mcp.tool(annotations=WRITE)
def execute_statement(sql: str) -> str:
    """Run a single write statement (CREATE/INSERT/UPDATE/DELETE). Sensitive: requires human approval."""
    if ";" in sql.strip().rstrip(";"):
        return "Error: one statement at a time"
    if re.match(r"^\s*(attach|detach|pragma|vacuum)\b", sql, re.I):
        return "Error: statement type not allowed"
    try:
        with sqlite3.connect(DB_PATH) as c:
            cur = c.execute(sql)
            return f"OK. Rows affected: {cur.rowcount}"
    except sqlite3.Error as e:
        return f"SQL error: {e}"


if __name__ == "__main__":
    mcp.run(transport="stdio")
