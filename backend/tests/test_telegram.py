"""Standard Telegram payloads and mock-only optional outbound replies."""

import asyncio
import time
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app.adapters.comms import CommsAdapter
from backend.app.main import create_app


def update():
    return {
        "update_id": 123,
        "message": {
            "message_id": 7,
            "chat": {"id": 42},
            "from": {"id": 12, "first_name": "Demo"},
            "text": "oil change",
        },
    }


def test_text_update_uses_intake_and_duplicate_is_ignored():
    with TestClient(create_app()) as client:
        response = client.post("/api/comms/telegram", json=update())
        assert response.status_code == 200 and response.json()["ok"]
        assert response.json()["thread_id"] == "telegram-42-123"
        assert client.post("/api/comms/telegram", json=update()).json()["duplicate"]
        for _ in range(300):
            state = client.get("/api/shop/state").json()
            if not state["solving"] and state["threads"]:
                break
            time.sleep(0.02)
        for aid, thread in state["threads"].items():
            if thread["status"] == "pending":
                assert (
                    client.post(f"/api/hitl/{aid}/resume", json={"decision": "approve"}).status_code
                    == 202
                )
        state = client.get("/api/shop/state").json()
        assert len(state["jobs"]) == 15
        assert any(c["customer_id"] == "telegram:42" for c in state["customers"].values())


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"callback_query": {}},
        {"message": {"chat": {"id": 1}, "photo": []}},
        {"message": {"text": ""}},
    ],
)
def test_ignored_updates_do_not_mutate(payload):
    with TestClient(create_app()) as client:
        before = client.get("/api/shop/state").json()
        response = client.post("/api/comms/telegram", json=payload)
        assert response.status_code == 200 and response.json()["ignored"]
        assert client.get("/api/shop/state").json() == before


def test_optional_secret_verification(monkeypatch):
    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", "test-secret")
    with TestClient(create_app()) as client:
        for headers in ({}, {"X-Telegram-Bot-Api-Secret-Token": "wrong"}):
            assert (
                client.post("/api/comms/telegram", json=update(), headers=headers).status_code
                == 403
            )
        assert client.get("/health").json()["state_version"] == 0
        assert (
            client.post(
                "/api/comms/telegram",
                json={},
                headers={"X-Telegram-Bot-Api-Secret-Token": "test-secret"},
            ).status_code
            == 200
        )


def test_outbound_disabled_and_mocked_enabled():
    async def run():
        publish = AsyncMock()
        client = AsyncMock()
        disabled = CommsAdapter(publish, token="", client=client)
        await disabled.telegram("42", "hello")
        client.post.assert_not_called()
        calls = []

        def handler(request):
            calls.append(request)
            return httpx.Response(200, json={"ok": True})

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            enabled = CommsAdapter(publish, token="mock-token", client=http)
            await enabled.send(
                {"channel": "telegram", "customer_id": "telegram:42", "text": "hello"}
            )
        assert len(calls) == 1 and calls[0].url.path.endswith("/sendMessage")
        assert b'"chat_id":"42"' in calls[0].content
        publish.assert_awaited_once()

    asyncio.run(run())
