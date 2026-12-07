from unittest.mock import AsyncMock

import pytest

from nexus.config.settings import Settings
from nexus.orchestrator import system as system_module
from nexus.orchestrator.system import NexusSystem


def test_default_provider_uses_groq_models():
    settings = Settings(_env_file=None)

    assert settings.provider == "groq"
    assert settings.model == "openai/gpt-oss-120b"
    assert settings.fast_model == "openai/gpt-oss-20b"


def test_provider_error_message_for_http_413():
    class TooLargeError(Exception):
        status_code = 413

    message = system_module._provider_error_message(TooLargeError())

    assert message is not None
    assert "HTTP 413" in message
    assert "new session" in message


def test_provider_error_message_for_http_429():
    class RateLimitError(Exception):
        status_code = 429

    message = system_module._provider_error_message(RateLimitError())

    assert message is not None
    assert "HTTP 429" in message


@pytest.mark.asyncio
async def test_groq_provider_configures_chat_completions_client(monkeypatch, tmp_path):
    settings = Settings(
        _env_file=None,
        NEXUS_PROVIDER="groq",
        GROQ_API_KEY="gsk-test",
        NEXUS_WORKSPACE=str(tmp_path / "workspace"),
        NEXUS_DB_PATH=str(tmp_path / "nexus.db"),
    )
    system = NexusSystem(settings)
    calls = {}
    client = object()

    def make_client(**kwargs):
        calls["client_kwargs"] = kwargs
        return client

    monkeypatch.setattr(system_module, "AsyncOpenAI", make_client)
    monkeypatch.setattr(system_module, "set_default_openai_client",
                        lambda value, use_for_tracing: calls.update(default_client=(value, use_for_tracing)))
    monkeypatch.setattr(system_module, "set_default_openai_api", lambda value: calls.update(api=value))
    monkeypatch.setattr(system_module, "set_tracing_disabled", lambda value: calls.update(tracing_disabled=value))
    monkeypatch.setattr(system.hub, "start", AsyncMock())
    monkeypatch.setattr(system.hub, "stop", AsyncMock())
    monkeypatch.setattr(system_module, "build_agent_team", lambda *_: object())

    await system.start()
    await system.stop()

    assert calls["client_kwargs"] == {
        "api_key": "gsk-test",
        "base_url": "https://api.groq.com/openai/v1",
    }
    assert calls["default_client"] == (client, False)
    assert calls["api"] == "chat_completions"
    assert calls["tracing_disabled"] is True


@pytest.mark.asyncio
async def test_groq_provider_requires_groq_key(monkeypatch, tmp_path):
    monkeypatch.setenv("GROQ_API_KEY", "")
    settings = Settings(
        _env_file=None,
        NEXUS_PROVIDER="groq",
        NEXUS_WORKSPACE=str(tmp_path / "workspace"),
        NEXUS_DB_PATH=str(tmp_path / "nexus.db"),
    )
    system = NexusSystem(settings)

    with pytest.raises(RuntimeError, match="GROQ_API_KEY"):
        await system.start()

    system.db.close()


@pytest.mark.asyncio
async def test_openai_provider_keeps_responses_api(monkeypatch, tmp_path):
    settings = Settings(
        _env_file=None,
        NEXUS_PROVIDER="openai",
        OPENAI_API_KEY="sk-test",
        NEXUS_TRACING="true",
        NEXUS_WORKSPACE=str(tmp_path / "workspace"),
        NEXUS_DB_PATH=str(tmp_path / "nexus.db"),
    )
    system = NexusSystem(settings)
    calls = {}

    monkeypatch.setattr(system_module, "set_default_openai_key", lambda value: calls.update(key=value))
    monkeypatch.setattr(system_module, "set_default_openai_api", lambda value: calls.update(api=value))
    monkeypatch.setattr(system_module, "set_tracing_disabled", lambda value: calls.update(tracing_disabled=value))
    monkeypatch.setattr(system.hub, "start", AsyncMock())
    monkeypatch.setattr(system.hub, "stop", AsyncMock())
    monkeypatch.setattr(system_module, "build_agent_team", lambda *_: object())

    await system.start()
    await system.stop()

    assert calls == {"key": "sk-test", "api": "responses", "tracing_disabled": False}
