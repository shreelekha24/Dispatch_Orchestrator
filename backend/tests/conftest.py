"""Tests are offline even when a developer has a live .env or shell credentials."""

import pytest
from openai import AsyncOpenAI


@pytest.fixture(autouse=True)
def offline_llm(monkeypatch):
    """Individual adapter tests may override enabled mode only with a mock factory."""
    monkeypatch.setenv("LLM_ENABLED", "false")
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "false")

    def deny_live_sdk(*args, **kwargs):
        raise AssertionError("Tests must inject mocked SDK clients")

    monkeypatch.setattr(AsyncOpenAI, "__init__", deny_live_sdk)
