"""Backend acceptance tests: atomic state, event time, coalescing and WebSockets."""

import asyncio
import time
from dataclasses import replace
from threading import Event

import pytest
from fastapi.testclient import TestClient

from backend.app.api.contracts import Chaos, Decision, TechAction
from backend.app.api.events import EventError, apply_chaos, apply_tech
from backend.app.api.hub import Hub
from backend.app.api.service import BackendService
from backend.app.main import create_app
from backend.app.solver.cpsat_solver import solve_schedule
from backend.app.solver.validator import validate_schedule
from backend.app.state.memory import InMemoryStateStore
from backend.app.state.seed import load_seed
from backend.app.state.store import Snapshot


def wait_ready(client: TestClient, version: int) -> dict:
    """Wait with a finite deadline for the newest version to finish planning."""
    until = time.monotonic() + 15
    while time.monotonic() < until:
        state = client.get("/api/shop/state").json()
        if not state["solving"]:
            for aid, thread in state["threads"].items():
                if thread["status"] == "pending":
                    reply = client.post(f"/api/hitl/{aid}/resume", json={"decision": "approve"})
                    assert reply.status_code == 202, reply.json()
            state = client.get("/api/shop/state").json()
        if state["state_version"] >= version and not state["solving"]:
            return state
        time.sleep(0.02)
    pytest.fail("Backend failed to settle within 15 seconds")


def test_seed_real_solver() -> None:
    shop = load_seed()
    assert shop.now_tick == 30
    assert len(shop.jobs) == 14
    assert next(j for j in shop.jobs if j.id == "RO-11").promised_tick == 56
    result = solve_schedule(shop)
    assert result.schedule is not None
    assert not validate_schedule(shop, result.schedule)


def test_active_iot_bay_relocation_becomes_current_physical_lock() -> None:
    with TestClient(create_app()) as client:
        reply = client.post(
            "/api/events/chaos", json={"type": "IOT_BAY_BLOCK", "bay_id": "B1", "delay_minutes": 60}
        )
        state = wait_ready(client, reply.json()["state_version"])
        assert state["error"] is None
        job = next(j for j in state["jobs"] if j["id"] == "RO-01")
        planned = next(a for a in state["schedule"]["assignments"] if a["job_id"] == "RO-01")
        assert job["locked"] == planned
        assert planned["bay_id"] != "B1"
        assert planned["start_tick"] == 22 and planned["end_tick"] == 36


def test_debounce_three_events_within_400ms() -> None:
    with TestClient(create_app()) as client:
        before = client.app.state.service.solve_count
        for _ in range(3):
            reply = client.post("/api/events/chaos", json={"type": "URGENT_WALK_IN"})
            assert reply.status_code == 202
            time.sleep(0.1)
        state = wait_ready(client, 3)
        assert state["state_version"] == 3
        assert len(state["jobs"]) == 17
        assert client.app.state.service.solve_count == before + 1


def test_stale_solve_discarded_and_resolved() -> None:
    async def scenario() -> None:
        entered, release = Event(), Event()
        calls = []

        def delayed(shop):
            calls.append(shop.state_version)
            if len(calls) == 2:
                entered.set()
                assert release.wait(5)
            return solve_schedule(shop)

        store = InMemoryStateStore(load_seed())
        service = BackendService(store, Hub(), delayed)
        await service.start()
        try:
            await service.submit(lambda s: apply_chaos(s, Chaos(type="URGENT_WALK_IN")), "first")
            assert await asyncio.to_thread(entered.wait, 5)
            await service.submit(lambda s: apply_chaos(s, Chaos(type="URGENT_WALK_IN")), "second")
            release.set()
            for _ in range(500):
                for aid, thread in tuple(service.threads.items()):
                    if thread["status"] == "pending":
                        await service.resume(aid, Decision(decision="approve"))
                state = await store.read()
                if not state.solving and state.result.schedule.state_version == 2:
                    break
                await asyncio.sleep(0.02)
            else:
                pytest.fail("Fresh snapshot was not re-solved")
            assert service.stale_count == 1
            assert calls == [0, 1, 2]
            assert not validate_schedule(state.shop, state.result.schedule)
        finally:
            release.set()
            await service.close()

    asyncio.run(scenario())


def test_same_tick_complete_never_commits_future_history() -> None:
    shop = load_seed()
    original = shop.jobs[0]
    same_tick = replace(original, locked=replace(original.locked, start_tick=30))
    state = Snapshot(replace(shop, jobs=(same_tick, *shop.jobs[1:])))
    apply_tech(state, TechAction(action="COMPLETE", job_id=original.id))
    assert state.shop.now_tick == 30
    assert state.shop.jobs[0].locked.end_tick == 31
    assert solve_schedule(state.shop).schedule is None


def test_reset_invalidates_inflight_solve() -> None:
    async def scenario() -> None:
        entered, release = Event(), Event()
        calls = []

        def delayed(shop):
            calls.append(shop.state_version)
            if len(calls) == 2:
                entered.set()
                assert release.wait(5)
            return solve_schedule(shop)

        store = InMemoryStateStore(load_seed())
        service = BackendService(store, Hub(), delayed)
        await service.start()
        try:
            await service.submit(
                lambda state: apply_chaos(state, Chaos(type="URGENT_WALK_IN", event_tick=35)),
                "walkin",
            )
            assert await asyncio.to_thread(entered.wait, 5)
            await service.reset()
            release.set()
            for _ in range(500):
                for aid, thread in tuple(service.threads.items()):
                    if thread["status"] == "pending":
                        await service.resume(aid, Decision(decision="approve"))
                state = await store.read()
                if not state.solving and state.result and state.result.schedule.state_version == 2:
                    break
                await asyncio.sleep(0.02)
            else:
                pytest.fail("Reset was not planned")
            assert state.shop.now_tick == 30
            assert len(state.shop.jobs) == 14
            assert service.stale_count == 1
        finally:
            release.set()
            await service.close()

    asyncio.run(scenario())


def test_solver_exception_surfaces_review_and_worker_recovers() -> None:
    calls = 0

    def flaky(shop):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("private details must not leak")
        return solve_schedule(shop)

    with TestClient(create_app(solver=flaky)) as client:
        before = client.portal.call(client.app.state.service.store.read)
        client.post("/api/events/chaos", json={"type": "URGENT_WALK_IN"})
        until = time.monotonic() + 10
        while time.monotonic() < until:
            state = client.get("/api/shop/state").json()
            pending = [aid for aid, t in state["threads"].items() if t["status"] == "pending"]
            if pending and not state["solving"]:
                break
            time.sleep(0.02)
        assert pending
        assert client.portal.call(client.app.state.service.store.read) == before
        assert "private details" not in str(state)
        response = client.post(f"/api/hitl/{pending[0]}/resume", json={"decision": "approve"})
        assert response.status_code == 202
        state = wait_ready(client, 1)
        assert state["error"] is None
        assert state["schedule"]["state_version"] == 1


def test_parts_stall_records_history_and_immovable_bay() -> None:
    state = Snapshot(load_seed())
    apply_chaos(state, Chaos(type="PARTS_DELAY", job_id="RO-01", delay_minutes=60, can_move=False))
    job = state.shop.jobs[0]
    assert job.status == "pending" and job.locked is None
    assert state.history[0].start_tick == 22
    assert state.history[0].end_tick == 30
    assert state.shop.blocks[0].bay_id == "B1"
    assert state.shop.blocks[0].end_tick == job.ready_tick == 42
    result = solve_schedule(state.shop)
    assert result.schedule is not None
    assert not validate_schedule(state.shop, result.schedule)


def test_websocket_schedule_after_chaos() -> None:
    with TestClient(create_app()) as client, client.websocket_connect("/ws") as ws:
        original = client.get("/api/shop/state").json()
        reply = client.post("/api/events/chaos", json={"type": "URGENT_WALK_IN"})
        state = wait_ready(client, reply.json()["state_version"])
        assert len(state["jobs"]) == len(original["jobs"]) + 1
        assert state["error"] is None
        messages = []
        for _ in range(30):
            message = ws.receive_json()
            messages.append(message)
            if message["type"] == "SCHEDULE_UPDATED":
                break
        assert any(m["type"] == "AGENT_LOG" for m in messages)
        assert messages[-1]["type"] == "SCHEDULE_UPDATED"
        update = messages[-1]["payload"]
        assert update["state_version"] == state["state_version"]
        assert update["assignments"] == state["schedule"]["assignments"]
        assert "diff" in update


@pytest.mark.parametrize(
    "kind,target",
    [
        ("PARTS_DELAY", {"job_id": "RO-11", "delay_minutes": 90}),
        ("NO_SHOW", {"job_id": "RO-04"}),
        ("JOB_OVERRUN", {"job_id": "RO-01"}),
        ("TECH_ABSENT", {"tech_id": "T6"}),
        ("IOT_BAY_BLOCK", {"bay_id": "B5"}),
    ],
)
def test_other_chaos_events(kind: str, target: dict) -> None:
    with TestClient(create_app()) as client:
        reply = client.post("/api/events/chaos", json={"type": kind, **target})
        assert reply.status_code == 202
        state = wait_ready(client, 1)
        assert state["error"] is None
        service = client.app.state.service
        snap = client.portal.call(service.store.read)
        assert not validate_schedule(snap.shop, snap.result.schedule)


def test_virtual_clock_reset_and_overrun() -> None:
    with TestClient(create_app()) as client:
        for tick, expected in [(35, 35), (31, 35), (None, 35)]:
            body = {"type": "URGENT_WALK_IN"}
            if tick is not None:
                body["event_tick"] = tick
            reply = client.post("/api/events/chaos", json=body)
            assert reply.json()["now_tick"] == expected
        reply = client.post(
            "/api/tech/action", json={"action": "OVERRUN", "job_id": "RO-01", "delay_minutes": 30}
        )
        assert reply.json()["now_tick"] == 35
        state = wait_ready(client, reply.json()["state_version"])
        assert next(j for j in state["jobs"] if j["id"] == "RO-01")["locked"]["end_tick"] == 42
        version = state["state_version"]
        reset = client.post("/api/shop/reset").json()
        assert reset["now_tick"] == 30
        assert reset["state_version"] > version
        assert len(wait_ready(client, reset["state_version"])["jobs"]) == 14


def test_complete_preserves_history_and_frees_resources() -> None:
    state = Snapshot(load_seed())
    apply_tech(state, TechAction(action="COMPLETE", job_id="RO-01", event_tick=31))
    job = next(j for j in state.shop.jobs if j.id == "RO-01")
    assert (job.status, job.locked.start_tick, job.locked.end_tick) == ("completed", 22, 31)
    result = solve_schedule(state.shop)
    assert result.schedule is not None
    assert not validate_schedule(state.shop, result.schedule)


def test_start_preserves_already_started_history() -> None:
    state = Snapshot(load_seed())
    old = state.shop.jobs[0].locked
    apply_tech(state, TechAction(action="START", job_id="RO-01", event_tick=32))
    assert state.shop.jobs[0].locked == old
    assert state.shop.now_tick == 32


def test_physical_start_guard() -> None:
    state = Snapshot(load_seed())
    state.result = solve_schedule(state.shop)
    # Give pending work the active technician and bay; physical guard must reject it.
    planned = replace(
        state.result.schedule.assignments[0], job_id="RO-04", tech_id="T5", bay_id="B1"
    )
    state.result = replace(
        state.result, schedule=replace(state.result.schedule, assignments=(planned,))
    )
    with pytest.raises(EventError, match="physically occupied"):
        apply_tech(state, TechAction(action="START", job_id="RO-04"))


def test_invalid_event_is_atomic() -> None:
    with TestClient(create_app()) as client:
        before = client.get("/api/shop/state").json()
        reply = client.post(
            "/api/tech/action", json={"action": "START", "job_id": "missing", "event_tick": 70}
        )
        assert reply.status_code == 409
        after = client.get("/api/shop/state").json()
        assert after == before
        assert client.post("/api/events/chaos", json={"type": "INVALID"}).status_code == 422


def test_graph_approval_and_customer_message_types() -> None:
    with TestClient(create_app()) as client, client.websocket_connect("/ws") as ws:
        reply = client.post(
            "/api/comms/inbound",
            json={"thread_id": "chat-1", "customer_id": "C1", "text": "Need brake rotors"},
        )
        assert reply.status_code == 202
        for _ in range(15):
            message = ws.receive_json()
            if message["type"] == "HITL_REQUIRED":
                break
        assert message["type"] == "HITL_REQUIRED"
        assert client.get("/api/shop/state").json()["state_version"] == 0
        assert (
            client.post(
                "/api/hitl/chat-1/resume", json={"decision": "edit", "modified_parts": ["rotors"]}
            ).status_code
            == 202
        )
        state = wait_ready(client, 1)
        assert len(state["jobs"]) == 15
        assert (
            client.post("/api/hitl/chat-1/resume", json={"decision": "approve"}).status_code == 409
        )


def test_autonomy_and_telegram_normalized_input() -> None:
    with TestClient(create_app()) as client:
        assert (
            client.patch("/api/settings/autonomy", json={"max_auto_shift_mins": 20}).status_code
            == 200
        )
        assert wait_ready(client, 1)["autonomy"]["max_auto_shift_mins"] == 20
        assert (
            client.patch("/api/settings/autonomy", json={"max_auto_shift_mins": -1}).status_code
            == 422
        )
        assert (
            client.post(
                "/api/comms/telegram",
                json={"update_id": 1, "message": {"chat": {"id": 2}, "text": "Service"}},
            ).status_code
            == 200
        )


def test_store_rejects_invalid_and_stale_plans() -> None:
    async def scenario() -> None:
        shop = load_seed()
        store = InMemoryStateStore(shop)
        good = solve_schedule(shop)
        invalid = replace(good, schedule=replace(good.schedule, assignments=()))
        with pytest.raises(ValueError):
            await store.commit(0, invalid)
        await store.update(lambda s: None)
        assert await store.commit(0, good) is None
        assert (await store.read()).result is None

    asyncio.run(scenario())
