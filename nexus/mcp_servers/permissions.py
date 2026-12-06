"""Per-agent MCP tool permissions (least privilege).

Each entry maps agent name -> server name -> allowed tools:
  "*"         every tool the server exposes
  "readonly"  only tools annotated readOnlyHint=True (used for GitHub, whose tool names vary by version)
  {names...}  an explicit allow-list
Agents / servers not listed get nothing.
"""
from __future__ import annotations

from typing import Union

ORCHESTRATOR = "Orchestrator"
RESEARCH = "Research Agent"
CODING = "AI Coding Agent"
DATA = "Data Analyst Agent"
WRITER = "Content Writing Agent"
WEB = "Web Research Agent"
QA = "Quality Assurance Agent"

Allowed = Union[str, set[str]]

FS_READ = {"list_directory", "read_file", "file_info", "search_files"}

PERMISSIONS: dict[str, dict[str, Allowed]] = {
    ORCHESTRATOR: {
        "filesystem": FS_READ,
        "custom": {"current_datetime", "calculator"},
    },
    RESEARCH: {
        "web_search": "*",
        "filesystem": FS_READ | {"write_file"},
        "github": "readonly",
        "custom": {"current_datetime", "calculator"},
    },
    WEB: {
        "web_search": "*",
        "filesystem": {"read_file", "write_file", "list_directory"},
        "custom": {"current_datetime"},
    },
    CODING: {
        "filesystem": "*",
        "github": "*",           # write tools still require human approval
        "custom": {"run_python", "calculator"},
    },
    DATA: {
        "filesystem": FS_READ | {"write_file", "make_directory"},
        "database": "*",         # execute_statement requires approval
        "custom": {"calculator", "text_statistics", "run_python"},
    },
    WRITER: {
        "filesystem": FS_READ | {"write_file", "append_file"},
        "custom": {"text_statistics", "current_datetime"},
    },
    QA: {
        "filesystem": FS_READ,
        "database": {"list_tables", "describe_table", "query"},
        "web_search": "*",
        "custom": {"calculator", "run_python", "text_statistics"},
        "github": "readonly",
    },
}
