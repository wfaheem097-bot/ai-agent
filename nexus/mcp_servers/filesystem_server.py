"""Filesystem MCP server (stdio), sandboxed to NEXUS_WORKSPACE.

Every path is resolved and verified to stay inside the workspace root, which
blocks '..' traversal and symlink escapes.
"""
from __future__ import annotations

import fnmatch
import functools
import os
from datetime import datetime
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

ROOT = Path(os.environ.get("NEXUS_WORKSPACE", "./workspace")).expanduser().resolve()
ROOT.mkdir(parents=True, exist_ok=True)
MAX_READ = 200_000        # characters returned by read_file
MAX_WRITE = 2_000_000     # characters accepted by write_file
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv"}

mcp = MCPServer("nexus-filesystem", instructions=f"Sandboxed filesystem rooted at {ROOT}. Use relative paths.")

READ = ToolAnnotations(readOnlyHint=True)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False)
DESTRUCTIVE = ToolAnnotations(readOnlyHint=False, destructiveHint=True)


def _safe(path: str) -> Path:
    p = (ROOT / path.lstrip("/\\")).resolve() if not Path(path).is_absolute() else Path(path).resolve()
    if p != ROOT and ROOT not in p.parents:
        raise ValueError(f"Path escapes workspace sandbox: {path}")
    return p


def _guard(fn):
    """Turn sandbox violations / OS errors into readable tool results instead of server tracebacks."""
    @functools.wraps(fn)
    def wrapper(*a, **kw):
        try:
            return fn(*a, **kw)
        except (ValueError, OSError) as e:
            return f"Error: {e}"
    return wrapper


def _rel(p: Path) -> str:
    return str(p.relative_to(ROOT)) or "."


@mcp.tool(annotations=READ)
@_guard
def list_directory(path: str = ".") -> str:
    """List files and folders in a workspace directory (relative path)."""
    p = _safe(path)
    if not p.is_dir():
        return f"Error: not a directory: {path}"
    out = []
    for child in sorted(p.iterdir(), key=lambda c: (c.is_file(), c.name.lower())):
        if child.name in SKIP_DIRS:
            continue
        kind = "DIR " if child.is_dir() else "FILE"
        size = "" if child.is_dir() else f" ({child.stat().st_size} bytes)"
        out.append(f"{kind} {child.name}{size}")
    return "\n".join(out) or "(empty directory)"


@mcp.tool(annotations=READ)
@_guard
def read_file(path: str, start_line: int = 1, max_lines: int = 2000) -> str:
    """Read a UTF-8 text file. Returns numbered lines starting at start_line."""
    p = _safe(path)
    if not p.is_file():
        return f"Error: file not found: {path}"
    try:
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as e:
        return f"Error reading file: {e}"
    chunk = lines[max(start_line - 1, 0): max(start_line - 1, 0) + max_lines]
    text = "\n".join(f"{i}: {l}" for i, l in enumerate(chunk, start=max(start_line, 1)))
    if len(text) > MAX_READ:
        text = text[:MAX_READ] + "\n...[truncated]"
    return text or "(empty file)"


@mcp.tool(annotations=WRITE)
@_guard
def write_file(path: str, content: str) -> str:
    """Create or overwrite a text file in the workspace."""
    if len(content) > MAX_WRITE:
        return "Error: content too large"
    p = _safe(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return f"Wrote {len(content)} characters to {_rel(p)}"


@mcp.tool(annotations=WRITE)
@_guard
def append_file(path: str, content: str) -> str:
    """Append text to a file (created if missing)."""
    p = _safe(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        f.write(content)
    return f"Appended {len(content)} characters to {_rel(p)}"


@mcp.tool(annotations=WRITE)
@_guard
def make_directory(path: str) -> str:
    """Create a directory (and parents)."""
    p = _safe(path)
    p.mkdir(parents=True, exist_ok=True)
    return f"Created {_rel(p)}"


@mcp.tool(annotations=DESTRUCTIVE)
@_guard
def delete_file(path: str) -> str:
    """Delete a single file (directories are not deleted)."""
    p = _safe(path)
    if not p.is_file():
        return f"Error: not a file: {path}"
    p.unlink()
    return f"Deleted {_rel(p)}"


@mcp.tool(annotations=READ)
@_guard
def file_info(path: str) -> str:
    """Return size and modification time for a file or directory."""
    p = _safe(path)
    if not p.exists():
        return f"Error: not found: {path}"
    st = p.stat()
    return f"{_rel(p)} | {'directory' if p.is_dir() else 'file'} | {st.st_size} bytes | modified {datetime.fromtimestamp(st.st_mtime).isoformat(timespec='seconds')}"


@mcp.tool(annotations=READ)
@_guard
def search_files(pattern: str = "*", query: str = "", path: str = ".", max_results: int = 50) -> str:
    """Find files by glob pattern (e.g. '*.py') and optionally grep for text inside them."""
    base = _safe(path)
    results: list[str] = []
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            if not fnmatch.fnmatch(name, pattern):
                continue
            fp = Path(dirpath) / name
            if query:
                try:
                    for n, line in enumerate(fp.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                        if query.lower() in line.lower():
                            results.append(f"{_rel(fp)}:{n}: {line.strip()[:160]}")
                            if len(results) >= max_results:
                                return "\n".join(results)
                except OSError:
                    continue
            else:
                results.append(_rel(fp))
                if len(results) >= max_results:
                    return "\n".join(results)
    return "\n".join(results) or "No matches."


if __name__ == "__main__":
    mcp.run(transport="stdio")
