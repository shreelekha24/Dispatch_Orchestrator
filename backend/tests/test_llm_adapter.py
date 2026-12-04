"""Offline SDK-boundary tests; never consume provider quota."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from openai import APITimeoutError, InternalServerError, RateLimitError
from pydantic import BaseModel, ConfigDict

from backend.app.llm.adapter import LLMAdapter, LLMSettings


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    value: str


def response(content: str) -> SimpleNamespace:
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])


def fallback() -> Answer:
    return Answer(value="deterministic")


def setup_adapter(effects: list) -> tuple[LLMAdapter, Mock, AsyncMock]:
    create = AsyncMock(side_effect=effects)
    client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create)), close=AsyncMock()
    )
    factory = Mock(return_value=client)
    adapter = LLMAdapter(
        LLMSettings(
            enabled=True, api_key="test-only", model="primary-test", fallback_model="fallback-test"
        ),
        factory,
    )
    return adapter, factory, create


def test_disabled_never_constructs_sdk() -> None:
    factory = Mock(side_effect=AssertionError("SDK must not be constructed"))
    adapter = LLMAdapter(LLMSettings(enabled=False, api_key="unused"), factory)
    assert asyncio.run(adapter.generate(Answer, "test", fallback)) == fallback()
    factory.assert_not_called()


@pytest.mark.parametrize("key", ["", "   "])
def test_empty_openrouter_key_ignores_shell_openai_key(monkeypatch, key: str, caplog) -> None:
    monkeypatch.setenv("LLM_ENABLED", "true")
    monkeypatch.setenv("OPENROUTER_API_KEY", key)
    monkeypatch.setenv("OPENROUTER_MODEL", "primary-test")
    monkeypatch.setenv("OPENAI_API_KEY", "must-never-be-used")
    factory = Mock(side_effect=AssertionError("SDK must not be constructed"))
    adapter = LLMAdapter(LLMSettings.from_env(), factory)
    assert asyncio.run(adapter.generate(Answer, "test", fallback)) == fallback()
    factory.assert_not_called()
    assert "configuration incomplete" in caplog.text
    assert "must-never-be-used" not in caplog.text


def error(status: int):
    request = httpx.Request("POST", "https://example.invalid/chat/completions")
    result = httpx.Response(status, request=request)
    cls = RateLimitError if status == 429 else InternalServerError
    return cls("test failure", response=result, body=None)


@pytest.mark.parametrize(
    "failure",
    [
        error(429),
        error(503),
        APITimeoutError(request=httpx.Request("POST", "https://example.invalid")),
    ],
)
def test_primary_failure_uses_configured_fallback(failure) -> None:
    adapter, factory, create = setup_adapter([failure, response('{"value":"model"}')])
    assert asyncio.run(adapter.generate(Answer, "test", fallback)).value == "model"
    assert [call.kwargs["model"] for call in create.call_args_list] == [
        "primary-test",
        "fallback-test",
    ]
    assert factory.call_args.kwargs["max_retries"] == 0
    assert factory.call_args.kwargs["timeout"] == 8
    assert factory.call_args.kwargs["api_key"] == "test-only"
    for call in create.call_args_list:
        assert call.kwargs["max_tokens"] == 400
        assert call.kwargs["extra_body"] == {"reasoning": {"enabled": False}}
        assert call.kwargs["response_format"]["json_schema"]["strict"] is True


def test_double_failure_uses_deterministic_result(caplog) -> None:
    adapter, _, create = setup_adapter([error(429), error(503)])
    assert asyncio.run(adapter.generate(Answer, "test", fallback)) == fallback()
    assert create.await_count == 2
    assert "test-only" not in caplog.text


@pytest.mark.parametrize(
    "content",
    [
        "",
        "not json",
        '{"value":7}',
        '{"value":"model","invented":"extra"}',
        "{}",
    ],
)
def test_invalid_output_falls_back_immediately(content: str) -> None:
    adapter, _, create = setup_adapter([response(content)])
    assert asyncio.run(adapter.generate(Answer, "test", fallback)) == fallback()
    assert create.await_count == 1


def test_timeout_keeps_total_call_inside_eight_seconds() -> None:
    async def slow(**kwargs):
        await asyncio.sleep(30)

    adapter, _, create = setup_adapter([])
    create.side_effect = slow

    async def run():
        started = asyncio.get_running_loop().time()
        answer = await adapter.generate(Answer, "test", fallback)
        elapsed = asyncio.get_running_loop().time() - started
        assert answer == fallback()
        assert elapsed < 8.5
        assert create.await_count == 2

    asyncio.run(run())


def test_cancellation_is_not_swallowed() -> None:
    adapter, _, create = setup_adapter([asyncio.CancelledError()])
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(adapter.generate(Answer, "test", fallback))
    assert create.await_count == 1


def test_close_releases_sdk() -> None:
    adapter, factory, _ = setup_adapter([response('{"value":"ok"}')])

    async def run():
        await adapter.generate(Answer, "test", fallback)
        await adapter.close()

    asyncio.run(run())
    factory.return_value.close.assert_awaited_once()
