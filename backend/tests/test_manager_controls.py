"""Manager control requests match live schemas and reset retains monotonic versions."""

import time

from fastapi.testclient import TestClient

from backend.app.main import create_app


def settle(client: TestClient) -> dict:
    """Wait for planning and approve current pending proposals using pure decisions."""
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        state = client.get("/api/shop/state").json()
        if not state["solving"]:
            pending = [
                (key, value)
                for key, value in state["threads"].items()
                if value["status"] == "pending"
            ]
            if not pending:
                return state
            for key, _ in pending:
                response = client.post(f"/api/hitl/{key}/resume", json={"decision": "approve"})
                assert response.status_code == 202, response.json()
        time.sleep(0.02)
    raise AssertionError("Shop did not settle")


def test_manager_chaos_pure_approval_and_monotonic_reset() -> None:
    with TestClient(create_app()) as client:
        baseline = client.get("/api/shop/state").json()
        response = client.post(
            "/api/events/chaos",
            json={
                "type": "PARTS_DELAY",
                "event_tick": baseline["now_tick"],
                "job_id": "RO-11",
                "tech_id": None,
                "bay_id": None,
                "delay_minutes": 90,
                "can_move": True,
                "oem_backorder": False,
            },
        )
        assert response.status_code == 202
        changed = settle(client)
        assert changed["state_version"] > baseline["state_version"]
        assert any(t["status"] == "committed" for t in changed["threads"].values())
        assert (
            client.patch(
                "/api/settings/autonomy",
                json={
                    "max_auto_shift_mins": 20,
                    "auto_approve_parts_usd": 400,
                    "protect_waiter_sla": True,
                },
            ).status_code
            == 200
        )
        changed = settle(client)
        assert changed["autonomy"]["max_auto_shift_mins"] == 20
        reset = client.post("/api/shop/reset", json={})
        assert reset.status_code == 202
        restored = settle(client)
        assert restored["state_version"] > changed["state_version"]
        assert restored["now_tick"] == 30
        assert len(restored["jobs"]) == 14
        assert restored["blocks"] == []
        assert restored["offers"] == {}
        assert not any(t["status"] == "pending" for t in restored["threads"].values())
        assert len(restored["schedule"]["assignments"]) == 14
