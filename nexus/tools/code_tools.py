"""Static code-analysis tools for the Coding Agent (execution goes through the sandboxed MCP run_python tool)."""
from __future__ import annotations

import ast
import os
from collections import Counter
from typing import Optional

from agents import function_tool

from nexus.tools.common import rel, workspace_path

SKIP = {".git", "node_modules", "__pycache__", ".venv", "venv", ".sandbox"}


@function_tool
def analyze_project(path: str = ".", max_files: int = 400) -> str:
    """Summarize a project folder: languages by file count/lines, Python classes/functions, entry points, TODOs.

    Args:
        path: Workspace-relative project directory.
        max_files: Cap on files scanned.
    """
    try:
        base = workspace_path(path, must_exist=True)
    except Exception as e:
        return f"Error: {e}"
    ext_count: Counter[str] = Counter()
    ext_lines: Counter[str] = Counter()
    todos, entry, symbols = [], [], []
    scanned = 0
    for dirpath, dirnames, files in os.walk(base):
        dirnames[:] = [d for d in dirnames if d not in SKIP]
        for f in files:
            if scanned >= max_files:
                break
            fp = workspace_path(os.path.join(dirpath, f))
            ext = fp.suffix.lower() or "(none)"
            try:
                text = fp.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            scanned += 1
            ext_count[ext] += 1
            ext_lines[ext] += text.count("\n") + 1
            for n, line in enumerate(text.splitlines(), 1):
                if "TODO" in line or "FIXME" in line:
                    todos.append(f"{rel(fp)}:{n}: {line.strip()[:100]}")
            if f in ("main.py", "app.py", "__main__.py", "manage.py", "index.js", "package.json", "pyproject.toml", "requirements.txt"):
                entry.append(rel(fp))
            if ext == ".py":
                try:
                    tree = ast.parse(text)
                    for node in tree.body:
                        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                            symbols.append(f"{rel(fp)}: {type(node).__name__.replace('Def', '').lower()} {node.name}")
                except SyntaxError as e:
                    symbols.append(f"{rel(fp)}: SYNTAX ERROR line {e.lineno}: {e.msg}")
    out = [f"Scanned {scanned} files under {rel(base) or '.'}", "", "By extension (files / lines):"]
    out += [f"  {e}: {ext_count[e]} / {ext_lines[e]}" for e, _ in ext_count.most_common(10)]
    out += ["", "Entry points / manifests: " + (", ".join(entry) or "none")]
    out += ["", "Python symbols (top-level):"] + (symbols[:60] or ["  none"])
    if todos:
        out += ["", "TODO/FIXME:"] + todos[:20]
    return "\n".join(out)


@function_tool
def check_python_syntax(path: str) -> str:
    """Parse a Python file and report syntax errors, unused imports and bare excepts (lightweight lint).

    Args:
        path: Workspace-relative path to a .py file.
    """
    try:
        text = workspace_path(path, must_exist=True).read_text(encoding="utf-8")
        tree = ast.parse(text)
    except SyntaxError as e:
        return f"SyntaxError at line {e.lineno}: {e.msg}"
    except Exception as e:
        return f"Error: {e}"
    imported: dict[str, int] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                imported[(a.asname or a.name).split(".")[0]] = node.lineno
        elif isinstance(node, ast.ImportFrom):
            for a in node.names:
                imported[a.asname or a.name] = node.lineno
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | {
        n.value.id for n in ast.walk(tree) if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)}
    issues = [f"line {ln}: unused import '{n}'" for n, ln in imported.items() if n not in names and n != "*"]
    issues += [f"line {n.lineno}: bare 'except:'" for n in ast.walk(tree) if isinstance(n, ast.ExceptHandler) and n.type is None]
    return "Syntax OK." + ("\nPotential issues:\n" + "\n".join(issues) if issues else " No lint issues found.")


CODE_TOOLS = [analyze_project, check_python_syntax]
