"""Logging setup: console (concise) + rotating file (detailed)."""
from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler

from nexus.config.settings import ROOT, get_settings


def setup_logging() -> None:
    level = getattr(logging, get_settings().log_level.upper(), logging.INFO)
    root = logging.getLogger()
    if getattr(root, "_nexus_configured", False):
        return
    root.setLevel(logging.DEBUG)

    console = logging.StreamHandler()
    console.setLevel(level)
    console.setFormatter(logging.Formatter("%(asctime)s | %(levelname)-7s | %(name)s | %(message)s", "%H:%M:%S"))
    root.addHandler(console)

    (ROOT / "logs").mkdir(exist_ok=True)
    fh = RotatingFileHandler(ROOT / "logs" / "nexusai.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(logging.Formatter("%(asctime)s | %(levelname)s | %(name)s | %(message)s"))
    root.addHandler(fh)

    for noisy in ("httpx", "httpcore", "openai", "mcp", "asyncio"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    root._nexus_configured = True  # type: ignore[attr-defined]
