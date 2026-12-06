"""Customer-only timing changes and version-checked on-demand offer metadata."""

import asyncio
from copy import deepcopy
from dataclasses import replace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from backend.app.agents.graph import Workflow
from backend.app.llm.adapter import LLMAdapter, LLMSettings
from backend.app.main import create_app
from backend.app.solver.cpsat_solver import solve_schedule
from backend.app.solver.diff import schedule_diff
from backend.app.solver.models import Bay, Job, Shop, Technician
from backend.app.state.memory import InMemoryStateStore
from backend.app.state.redis_store import RedisStateStore
from backend.app.state.store import Snapshot
from backend.tests.test_role_actions import settle
from backend.tests.test_state_stores import FakeRedis


def shop():
    return Shop(
        (Job("RO-X", frozenset({"LUBE"}), 6),),
        (Technician("T1", frozenset({"LUBE"})), Technician("T2", frozenset({"LUBE"}))),
        (Bay("B1"), Bay("B2")),
        now_tick=30,
    )


@pytest.mark.parametrize("shift", [0, 1])
def test_resource_swap_only_notifies_if_times_change(shift):
    async def run():
        base = Snapshot(shop())
        base.result = solve_schedule(base.shop)
        old = base.result.schedule.assignments[0]
        base.shop = replace(base.shop, previous=(old,))
        candidate = deepcopy(base)
        moved = replace(
            old,
            bay_id="B2" if old.bay_id == "B1" else "B1",
            start_tick=old.start_tick + shift,
            end_tick=old.end_tick + shift,
        )
        candidate.result = replace(
            base.result, schedule=replace(base.result.schedule, assignments=(moved,))
        )
        workflow = Workflow(LLMAdapter(LLMSettings()), lambda _: None, AsyncMock(), AsyncMock())
        output = await workflow.customer(
            {
                "approval_id": "test",
                "base": base,
                "candidate": candidate,
                "diff": schedule_diff((old,), (moved,)),
            }
        )
        assert bool(output["customer_messages"]) == bool(shift)
        assert bool(output["candidate"].offers) == bool(shift)

    asyncio.run(run())


@pytest.mark.parametrize("redis", [False, True])
def test_on_demand_refresh_accept_and_ownership(redis):
    store = RedisStateStore(shop(), FakeRedis()) if redis else InMemoryStateStore(shop())

    async def owner():
        await store.update(
            lambda s: s.customers.update(
                {"RO-X": {"customer_id": "c1", "thread_id": "thread1", "channel": "chat"}}
            )
        )

    asyncio.run(owner())
    with TestClient(create_app(store=store)) as client:
        url = "/api/customer/orders/RO-X/reschedule-options"
        before = client.get("/api/shop/state").json()
        assert client.post(url, json={"customer_id": "c2"}).status_code == 404
        result = client.post(url, json={"customer_id": "c1"})
        assert result.status_code == 200
        offer = result.json()
        assert offer["offer_version"] == before["state_version"]
        assert len(offer["slots"]) == 2
        current = before["schedule"]["assignments"][0]
        assert all(
            (s["start_tick"], s["end_tick"]) != (current["start_tick"], current["end_tick"])
            for s in offer["slots"]
        )
        after = client.get("/api/shop/state").json()
        assert after["state_version"] == before["state_version"]
        assert after["schedule"] == before["schedule"]
        client.patch("/api/settings/autonomy", json={"max_auto_shift_mins": 20})
        assert (
            client.post(
                "/api/comms/inbound",
                json={
                    "thread_id": "reply",
                    "customer_id": "c1",
                    "text": "Option 1",
                    "job_id": "RO-X",
                    "option": 1,
                    "offer_version": offer["offer_version"],
                },
            ).status_code
            == 409
        )
        offer = client.post(url, json={"customer_id": "c1"}).json()
        assert offer["offer_version"] > before["state_version"]
        assert (
            client.post(
                "/api/comms/inbound",
                json={
                    "thread_id": "reply",
                    "customer_id": "c1",
                    "text": "Option 1",
                    "job_id": "RO-X",
                    "option": 1,
                    "offer_version": offer["offer_version"],
                },
            ).status_code
            == 202
        )
        moved = settle(client)
        assert moved["state_version"] > offer["offer_version"]
        assert moved["schedule"]["assignments"][0]["start_tick"] == offer["slots"][0]["start_tick"]
        a = moved["schedule"]["assignments"][0]
        assert (
            client.post(
                "/api/tech/action",
                json={
                    "action": "START",
                    "job_id": "RO-X",
                    "tech_id": a["tech_id"],
                    "event_tick": a["start_tick"],
                },
            ).status_code
            == 202
        )
        settle(client)
        assert client.post(url, json={"customer_id": "c1"}).status_code == 409
