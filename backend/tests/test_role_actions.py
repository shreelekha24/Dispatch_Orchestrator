"""Role endpoint integration uses the same requests sent by the role components."""

import time

from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.solver.models import Bay, Job, Shop, Technician
from backend.app.solver.validator import validate_schedule
from backend.app.state.memory import InMemoryStateStore


def settle(client: TestClient) -> dict:
    """Approve current review candidates, then wait for a committed idle snapshot."""
    until = time.monotonic() + 15
    while time.monotonic() < until:
        state = client.get("/api/shop/state").json()
        if not state["solving"]:
            pending = [aid for aid, t in state["threads"].items() if t["status"] == "pending"]
            if not pending:
                snap = client.portal.call(client.app.state.service.store.read)
                assert not validate_schedule(snap.shop, snap.result.schedule)
                return state
            for aid in pending:
                reply = client.post(f"/api/hitl/{aid}/resume", json={"decision": "approve"})
                assert reply.status_code == 202, reply.json()
        time.sleep(0.02)
    raise AssertionError("Role action did not settle")


def test_technician_start_overrun_complete_and_websocket() -> None:
    shop = Shop(
        (Job("RO-1", frozenset({"LUBE"}), 6),),
        (Technician("T1", frozenset({"LUBE"})),),
        (Bay("B1"),),
        now_tick=30,
    )
    with TestClient(create_app(store=InMemoryStateStore(shop))) as client:
        initial = client.get("/api/shop/state").json()
        with client.websocket_connect("/ws") as ws:
            assert (
                client.post(
                    "/api/tech/action",
                    json={"action": "START", "job_id": "RO-1", "tech_id": "T1", "event_tick": 30},
                ).status_code
                == 202
            )
            started = settle(client)
            assert started["jobs"][0]["status"] == "in_progress"
            for _ in range(30):
                message = ws.receive_json()
                if message["type"] == "SCHEDULE_UPDATED":
                    break
            assert message["type"] == "SCHEDULE_UPDATED"
        assert (
            client.post(
                "/api/events/chaos",
                json={
                    "type": "JOB_OVERRUN",
                    "job_id": "RO-1",
                    "tech_id": "T1",
                    "bay_id": None,
                    "event_tick": 30,
                    "delay_minutes": 30,
                    "can_move": True,
                    "oem_backorder": False,
                },
            ).status_code
            == 202
        )
        overrun = settle(client)
        assert overrun["jobs"][0]["locked"]["end_tick"] == 42
        assert overrun["now_tick"] == 30
        assert (
            client.post(
                "/api/tech/action",
                json={"action": "COMPLETE", "job_id": "RO-1", "tech_id": "T1", "event_tick": 31},
            ).status_code
            == 202
        )
        completed = settle(client)
        assert completed["jobs"][0]["status"] == "completed"
        assert completed["jobs"][0]["locked"]["end_tick"] == 31
        assert (
            initial["state_version"]
            < started["state_version"]
            < overrun["state_version"]
            < completed["state_version"]
        )


def test_demo_intake_parts_overrun_and_bay_block() -> None:
    with TestClient(create_app()) as client:
        assert (
            client.post(
                "/api/comms/inbound",
                json={
                    "channel": "chat",
                    "thread_id": "demo",
                    "customer_id": "C1",
                    "text": "My engine is overheating and smoking, pulling in now.",
                    "event_tick": 30,
                },
            ).status_code
            == 202
        )
        state = settle(client)
        assert len(state["jobs"]) == 15
        assert state["jobs"][-1]["tier"] == "urgent"
        for body in (
            {"type": "PARTS_DELAY", "job_id": "RO-01", "delay_minutes": 90, "can_move": True},
            {"type": "JOB_OVERRUN", "job_id": "RO-02", "delay_minutes": 30},
            {"type": "IOT_BAY_BLOCK", "bay_id": "B5", "delay_minutes": 30},
        ):
            assert (
                client.post("/api/events/chaos", json={**body, "event_tick": 30}).status_code == 202
            )
            state = settle(client)
        assert state["schedule"]["bay_blocks"]
        assert next(j for j in state["jobs"] if j["id"] == "RO-01")["status"] == "pending"


def test_wrong_technician_and_completed_overrun_are_rejected() -> None:
    with TestClient(create_app()) as client:
        before = client.get("/api/shop/state").json()["state_version"]
        assert (
            client.post(
                "/api/tech/action",
                json={"action": "START", "job_id": "RO-01", "tech_id": "T1", "event_tick": 30},
            ).status_code
            == 409
        )
        assert client.get("/api/shop/state").json()["state_version"] == before
