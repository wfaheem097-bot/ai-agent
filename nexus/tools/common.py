"""Shared helpers for local function tools."""
from __future__ import annotations

from pathlib import Path

from nexus.config.settings import get_settings


def workspace_path(relative: str, *, must_exist: bool = False) -> Path:
    """Resolve a path inside the workspace sandbox; raises ValueError on escape."""
    root = get_settings().workspace.resolve()
    p = (root / relative.lstrip("/\\")).resolve() if not Path(relative).is_absolute() else Path(relative).resolve()
    if p != root and root not in p.parents:
        raise ValueError(f"Path escapes workspace sandbox: {relative}")
    if must_exist and not p.exists():
        raise FileNotFoundError(f"File not found in workspace: {relative}")
    return p


def rel(p: Path) -> str:
    return str(p.relative_to(get_settings().workspace.resolve()))
