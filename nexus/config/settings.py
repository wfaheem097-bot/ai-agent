"""Central configuration, loaded from environment variables / .env."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", env_file_encoding="utf-8", extra="ignore")

    provider: Literal["openai", "groq"] = Field(default="groq", alias="NEXUS_PROVIDER")
    openai_api_key: str = Field(default="", alias="OPENAI_API_KEY")
    groq_api_key: str = Field(default="", alias="GROQ_API_KEY")
    groq_base_url: str = Field(default="https://api.groq.com/openai/v1", alias="GROQ_BASE_URL")
    model: str = Field(default="openai/gpt-oss-120b", alias="NEXUS_MODEL")
    fast_model: str = Field(default="openai/gpt-oss-20b", alias="NEXUS_FAST_MODEL")

    workspace: Path = Field(default=ROOT / "workspace", alias="NEXUS_WORKSPACE")
    db_path: Path = Field(default=ROOT / "data" / "nexus.db", alias="NEXUS_DB_PATH")
    max_turns: int = Field(default=25, alias="NEXUS_MAX_TURNS")
    max_retries: int = Field(default=3, alias="NEXUS_MAX_RETRIES")
    mcp_timeout: float = Field(default=30.0, alias="NEXUS_MCP_TIMEOUT")
    log_level: str = Field(default="INFO", alias="NEXUS_LOG_LEVEL")
    auto_approve: bool = Field(default=False, alias="NEXUS_AUTO_APPROVE")

    tracing: bool = Field(default=True, alias="NEXUS_TRACING")

    github_token: str = Field(default="", alias="GITHUB_PERSONAL_ACCESS_TOKEN")
    github_mcp_url: str = Field(default="https://api.githubcopilot.com/mcp/", alias="GITHUB_MCP_URL")

    vector_memory: bool = Field(default=False, alias="NEXUS_VECTOR_MEMORY")
    embedding_model: str = Field(default="text-embedding-3-small", alias="NEXUS_EMBEDDING_MODEL")

    def resolved(self) -> "Settings":
        """Make paths absolute and ensure directories exist."""
        self.workspace = Path(self.workspace).expanduser()
        if not self.workspace.is_absolute():
            self.workspace = (ROOT / self.workspace).resolve()
        self.db_path = Path(self.db_path).expanduser()
        if not self.db_path.is_absolute():
            self.db_path = (ROOT / self.db_path).resolve()
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        (ROOT / "logs").mkdir(exist_ok=True)
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings().resolved()
