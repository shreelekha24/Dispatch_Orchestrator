"""Tests are offline even when a developer has a live .env or shell credentials."""

import socket

import httpx
import pytest
from openai import AsyncOpenAI
from redis.asyncio.connection import AbstractConnection


@pytest.fixture(autouse=True)
def offline_llm(monkeypatch):
    """Individual adapter tests may override enabled mode only with a mock factory."""
    monkeypatch.setenv("LLM_ENABLED", "false")
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "false")
    for key in (
        "REDIS_URL",
        "UPSTASH_REDIS_URL",
        "UPSTASH_REDIS_TOKEN",
        "TELEGRAM_BOT_TOKEN",
        "TELEGRAM_WEBHOOK_SECRET",
        "DATA_PATH",
        "OPENROUTER_API_KEY",
        "OPENAI_API_KEY",
    ):
        monkeypatch.setenv(key, "")
    monkeypatch.setenv("STATE_STORE", "memory")
    monkeypatch.setenv("TRIAGE_MODEL_DIR", "__missing_test_model__")

    def deny_live_sdk(*args, **kwargs):
        raise AssertionError("Tests must inject mocked SDK clients")

    monkeypatch.setattr(AsyncOpenAI, "__init__", deny_live_sdk)
    original_send = httpx.AsyncClient.send

    async def offline_send(client, *args, **kwargs):
        if not isinstance(client._transport, httpx.MockTransport):
            raise AssertionError("External HTTP is disabled in tests")
        return await original_send(client, *args, **kwargs)

    async def no_redis_network(*args, **kwargs):
        raise AssertionError("External Redis is disabled in tests")

    monkeypatch.setattr(httpx.AsyncClient, "send", offline_send)
    monkeypatch.setattr(AbstractConnection, "connect", no_redis_network)
    original_connect = socket.socket.connect
    original_connect_ex = socket.socket.connect_ex

    def allow_local(address):
        if isinstance(address, tuple) and address[0] not in ("127.0.0.1", "::1", "localhost"):
            raise AssertionError("External sockets are disabled in tests")

    def offline_connect(sock, address):
        allow_local(address)
        return original_connect(sock, address)

    def offline_connect_ex(sock, address):
        allow_local(address)
        return original_connect_ex(sock, address)

    monkeypatch.setattr(socket.socket, "connect", offline_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", offline_connect_ex)
