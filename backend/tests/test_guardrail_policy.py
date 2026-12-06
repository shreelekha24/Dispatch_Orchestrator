"""Risk-only policy writes must not schedule work or create approvals."""

import time

import pytest
from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.state.memory import InMemoryStateStore
from backend.app.state.redis_store import RedisStateStore
from backend.app.state.seed import load_seed
from backend.tests.test_state_stores import FakeRedis


@pytest.mark.parametrize("redis", [False, True])
def test_zero_parts_limit_saves_without_solving_then_gates_intake(redis):
    store = RedisStateStore(load_seed(), FakeRedis()) if redis else InMemoryStateStore(load_seed())
    with TestClient(create_app(store=store)) as client:
        service = client.app.state.service
        before = client.get("/api/shop/state").json()
        calls = service.solve_count
        with client.websocket_connect("/ws") as ws:
            response = client.patch("/api/settings/autonomy", json={"auto_approve_parts_usd": 0})
            assert response.status_code == 200 and response.json()["status"] == "saved"
            event = ws.receive_json()
            assert event["type"] == "AGENT_LOG"
            assert event["payload"]["autonomy"]["auto_approve_parts_usd"] == 0
        saved = client.get("/api/shop/state").json()
        assert saved["autonomy"]["auto_approve_parts_usd"] == 0
        assert saved["state_version"] == before["state_version"] + 1
        assert saved["schedule"]["assignments"] == before["schedule"]["assignments"]
        assert not saved["solving"] and saved["threads"] == before["threads"]
        time.sleep(0.7)
        assert service.solve_count == calls and service.pending is None
        same = client.patch("/api/settings/autonomy", json={"auto_approve_parts_usd": 0}).json()
        assert same["state_version"] == saved["state_version"]
        assert client.patch("/api/settings/autonomy", json={"overtime": 30}).status_code == 422
        client.post(
            "/api/comms/inbound",
            json={
                "thread_id": "cost-zero",
                "customer_id": "C1",
                "text": "oil filter change",
            },
        )
        for _ in range(500):
            current = client.get("/api/shop/state").json()
            if not current["solving"] and current["threads"]:
                break
            time.sleep(0.02)
        else:
            pytest.fail("Intake did not reach risk gate")
        assert service.solve_count == calls + 1
        assert any(
            t["status"] == "pending" and "PARTS_COST" in t["review"]["reasons"]
            for t in current["threads"].values()
        )
