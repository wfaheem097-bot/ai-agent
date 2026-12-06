"""Custom Python MCP server (stdio): utilities every agent can rely on.

Tools: calculator (AST-safe), current_datetime, text_statistics, run_python
(resource-limited subprocess). Also exposes a resource and a prompt so the
server demonstrates the three MCP primitives.
"""
from __future__ import annotations

import ast
import math
import operator as op
import os
import re
try:
    import resource
except ImportError:
    resource = None
import subprocess
import sys
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

WORKSPACE = Path(os.environ.get("NEXUS_WORKSPACE", "./workspace")).expanduser().resolve()
SANDBOX = WORKSPACE / ".sandbox"
SANDBOX.mkdir(parents=True, exist_ok=True)

mcp = MCPServer("nexus-custom", instructions="Utility tools: calculator, time, text stats, sandboxed Python.")

# ---------------------------------------------------------------- calculator
_BIN = {ast.Add: op.add, ast.Sub: op.sub, ast.Mult: op.mul, ast.Div: op.truediv,
        ast.FloorDiv: op.floordiv, ast.Mod: op.mod, ast.Pow: op.pow}
_UN = {ast.UAdd: op.pos, ast.USub: op.neg}
_FUNCS = {k: getattr(math, k) for k in ("sqrt", "log", "log10", "sin", "cos", "tan", "exp", "floor", "ceil", "fabs")}
_FUNCS.update({"abs": abs, "round": round, "min": min, "max": max})
_CONSTS = {"pi": math.pi, "e": math.e}


def _eval(node: ast.AST):
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN:
        l, r = _eval(node.left), _eval(node.right)
        if isinstance(node.op, ast.Pow) and abs(r) > 1000:
            raise ValueError("exponent too large")
        return _BIN[type(node.op)](l, r)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UN:
        return _UN[type(node.op)](_eval(node.operand))
    if isinstance(node, ast.Name) and node.id in _CONSTS:
        return _CONSTS[node.id]
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCS and not node.keywords:
        return _FUNCS[node.func.id](*[_eval(a) for a in node.args])
    raise ValueError(f"unsupported expression element: {type(node).__name__}")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def calculator(expression: str) -> str:
    """Evaluate a math expression safely (+ - * / // % **, sqrt, log, sin, cos, min, max, pi, e)."""
    try:
        return str(_eval(ast.parse(expression.strip(), mode="eval").body))
    except Exception as e:
        return f"Error: {e}"


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def current_datetime() -> str:
    """Current UTC date and time (ISO 8601)."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def text_statistics(text: str) -> str:
    """Word/sentence/character counts, average sentence length, and top words."""
    words = re.findall(r"[A-Za-z0-9']+", text)
    sentences = [s for s in re.split(r"[.!?]+\s", text) if s.strip()]
    stop = {"the", "a", "an", "and", "or", "of", "to", "in", "is", "it", "that", "for", "on", "with", "as", "are", "was"}
    top = Counter(w.lower() for w in words if w.lower() not in stop and len(w) > 2).most_common(8)
    avg = len(words) / max(len(sentences), 1)
    return (f"characters={len(text)} words={len(words)} sentences={len(sentences)} "
            f"avg_sentence_words={avg:.1f}\ntop_words={top}")


# ---------------------------------------------------------------- run_python
def _limits() -> None:  # runs in the child before exec (POSIX only)
    if resource is None:
        return
    resource.setrlimit(resource.RLIMIT_CPU, (20, 20))
    resource.setrlimit(resource.RLIMIT_AS, (1024 * 1024 * 1024, 1024 * 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_FSIZE, (20 * 1024 * 1024, 20 * 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_NPROC, (64, 64))
    os.setsid()


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False))
def run_python(code: str, timeout_seconds: int = 20) -> str:
    """Execute Python code in an isolated, resource-limited subprocess (CPU/memory/file-size/time capped).

    Runs with a scrubbed environment (no API keys) in a scratch directory under the workspace.
    Returns stdout, stderr and the exit code. Not a security boundary against hostile code:
    for untrusted code use a container. Requires human approval before running.
    """
    timeout = max(1, min(int(timeout_seconds), 60))
    env = {"PATH": "/usr/bin:/bin", "PYTHONIOENCODING": "utf-8", "HOME": str(SANDBOX), "MPLBACKEND": "Agg"}
    with tempfile.TemporaryDirectory(dir=SANDBOX) as tmp:
        script = Path(tmp) / "main.py"
        script.write_text(code, encoding="utf-8")
        try:
            proc = subprocess.run([sys.executable, "-I", str(script)], cwd=tmp, env=env, capture_output=True,
                                  text=True, timeout=timeout, preexec_fn=_limits if os.name == "posix" else None)
        except subprocess.TimeoutExpired:
            return f"Error: execution exceeded {timeout}s and was killed"
        out = (proc.stdout or "")[:8000]
        err = (proc.stderr or "")[-4000:]
        return f"exit_code={proc.returncode}\n--- stdout ---\n{out}\n--- stderr ---\n{err}"


# ------------------------------------------------- resource + prompt examples
@mcp.resource("nexus://about")
def about() -> str:
    """Short description of this server."""
    return "NexusAI custom MCP server: calculator, datetime, text statistics, sandboxed Python."


@mcp.prompt()
def code_review(code: str) -> str:
    """Prompt template for a structured code review."""
    return f"Review the following code for bugs, security issues and style. Be specific.\n\n```\n{code}\n```"


if __name__ == "__main__":
    mcp.run(transport="stdio")
