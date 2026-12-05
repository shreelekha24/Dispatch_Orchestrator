"""End-to-end real LangGraph checks, deterministic models and mocked LLM output."""

import asyncio
import time
from copy import deepcopy
from dataclasses import replace

from fastapi.testclient import TestClient

from backend.app.agents.nodes.customer import alternatives
from backend.app.agents.nodes.explain import Explanation, explain, facts
from backend.app.agents.nodes.intake import Intake, extract
from backend.app.api.contracts import Decision, Inbound
from backend.app.api.hub import Hub
from backend.app.api.service import BackendService
from backend.app.llm.adapter import LLMAdapter, LLMSettings
from backend.app.main import create_app
from backend.app.solver.cpsat_solver import solve_schedule
from backend.app.solver.models import Assignment, Bay, Job, Shop, Technician
from backend.app.solver.validator import validate_schedule
from backend.app.state.memory import InMemoryStateStore
from backend.app.state.seed import load_seed


def wait_flow(client):
    until = time.monotonic() + 15
    while time.monotonic() < until:
        state = client.get("/api/shop/state").json()
        if not state["solving"] and state["threads"]:
            assert all(t["status"] != "failed" for t in state["threads"].values()), state["threads"]
            return state
        time.sleep(0.02)
    raise AssertionError("Graph did not settle")


def approve_all(client):
    state = wait_flow(client)
    for aid, thread in state["threads"].items():
        if thread["status"] == "pending":
            result = client.post(f"/api/hitl/{aid}/resume", json={"decision": "approve"})
            assert result.status_code == 202, result.json()
    return client.get("/api/shop/state").json()


def small_shop():
    return Shop(
        (), (Technician("T1", frozenset({"LUBE", "ENGINE", "BRAKES"})),), (Bay("B1"),), now_tick=30
    )


def test_terminal_outcomes_survive_version_bumps_while_sibling_stays_protected():
    """The v1 sibling remains rejectable, but cannot overwrite the v2 decision."""
    with TestClient(create_app(store=InMemoryStateStore(small_shop()))) as client:
        client.patch("/api/settings/autonomy", json={"max_auto_shift_mins": 20})
        initial = wait_flow(client)
        assert initial["state_version"] == 1
        for name in ("sibling", "selected"):
            client.post(
                "/api/comms/inbound",
                json={
                    "thread_id": name,
                    "customer_id": "C1",
                    "text": "brake rotors",
                },
            )
            wait_flow(client)
        service = client.app.state.service
        sibling, selected = service.aliases["sibling"], service.aliases["selected"]
        reply = client.post(f"/api/hitl/{selected}/resume", json={"decision": "approve"})
        assert reply.status_code == 202
        state = client.get("/api/shop/state").json()
        assert state["state_version"] == 2
        assert state["threads"][selected]["status"] == "committed"
        assert state["threads"][sibling]["status"] == "pending"
        assert state["threads"][sibling]["base_version"] == 1
        conflict = client.post(f"/api/hitl/{sibling}/resume", json={"decision": "approve"})
        assert conflict.status_code == 409
        assert conflict.json()["detail"]["code"] == "STALE_STATE"
        assert (
            client.post(f"/api/hitl/{sibling}/resume", json={"decision": "reject"}).status_code
            == 202
        )
        client.patch("/api/settings/autonomy", json={"max_auto_shift_mins": 21})
        state = approve_all(client)
        assert state["state_version"] == 3
        assert state["threads"][selected]["status"] == "committed"
        assert state["threads"][sibling]["status"] == "rejected"


def test_edited_approval_replacement_retains_committed_status():
    """Editing does not approve the old candidate; the accepted replacement persists."""
    with TestClient(create_app(store=InMemoryStateStore(small_shop()))) as client:
        client.post(
            "/api/comms/inbound",
            json={
                "thread_id": "edit-status",
                "customer_id": "C1",
                "text": "rotors",
            },
        )
        wait_flow(client)
        old = client.app.state.service.aliases["edit-status"]
        assert (
            client.post(
                f"/api/hitl/{old}/resume",
                json={
                    "decision": "edit",
                    "modified_parts": ["rotors"],
                },
            ).status_code
            == 202
        )
        wait_flow(client)
        new = client.app.state.service.aliases["edit-status"]
        assert new != old
        assert (
            client.post(f"/api/hitl/{new}/resume", json={"decision": "approve"}).status_code == 202
        )
        client.patch("/api/settings/autonomy", json={"max_auto_shift_mins": 20})
        state = approve_all(client)
        assert state["threads"][old]["status"] == "superseded"
        assert state["threads"][new]["status"] == "committed"


def test_walkin_disabled_end_to_end():
    with TestClient(create_app(store=InMemoryStateStore(small_shop()))) as client:
        reply = client.post(
            "/api/comms/inbound",
            json={"thread_id": "walk-in", "customer_id": "C1", "text": "oil change, I can wait"},
        )
        assert reply.status_code == 202
        state = wait_flow(client)
        assert list(state["threads"].values())[0]["status"] == "committed"
        assert len(state["jobs"]) == 1
        assert state["jobs"][0]["tier"] == "waiter"
        assert state["jobs"][0]["skills"] == ["LUBE"]
        assert state["state_version"] == 1
        snap = client.portal.call(client.app.state.service.store.read)
        assert not validate_schedule(snap.shop, snap.result.schedule)


def test_parts_gate_interrupt_approve_and_reject_without_live_mutation():
    for decision in ("approve", "reject"):
        with TestClient(create_app(store=InMemoryStateStore(small_shop()))) as client:
            service = client.app.state.service
            before = client.portal.call(service.store.read)
            with client.websocket_connect("/ws") as ws:
                client.post(
                    "/api/comms/inbound",
                    json={"thread_id": "parts", "customer_id": "C1", "text": "brake rotors"},
                )
                state = wait_flow(client)
                aid = next(iter(state["threads"]))
                assert state["threads"][aid]["status"] == "pending"
                assert client.portal.call(service.store.read) == before
                received = []
                for _ in range(12):
                    message = ws.receive_json()
                    received.append(message["type"])
                    if message["type"] == "HITL_REQUIRED":
                        break
                assert "HITL_REQUIRED" in received
                checkpoint = client.portal.call(
                    service.workflow.graph.aget_state, {"configurable": {"thread_id": aid}}
                )
                assert checkpoint.next == ("risk_gate",)
                reply = client.post(f"/api/hitl/{aid}/resume", json={"decision": decision})
                assert reply.status_code == 202, reply.json()
                after = client.portal.call(service.store.read)
                if decision == "reject":
                    assert after == before
                else:
                    assert after.shop.state_version == 1
                    assert len(after.shop.jobs) == 1
                    assert after.shop.jobs[0].ready_tick == 48
                    assert not validate_schedule(after.shop, after.result.schedule)


def test_stale_approval_returns_structured_conflict():
    with TestClient(create_app(store=InMemoryStateStore(small_shop()))) as client:
        client.post(
            "/api/comms/inbound", json={"thread_id": "parts", "customer_id": "C1", "text": "rotors"}
        )
        state = wait_flow(client)
        aid = next(iter(state["threads"]))
        client.patch("/api/settings/autonomy", json={"max_auto_shift_mins": 20})
        wait_flow(client)
        before = client.portal.call(client.app.state.service.store.read)
        reply = client.post(f"/api/hitl/{aid}/resume", json={"decision": "approve"})
        assert reply.status_code == 409
        assert reply.json()["detail"]["code"] == "STALE_STATE"
        assert client.portal.call(client.app.state.service.store.read) == before


def test_explanation_rejects_invented_time_and_identifiers():
    diff = {
        "newly_scheduled": [
            {
                "job_id": "RO-01",
                "tech_id": "T1",
                "bay_id": "B1",
                "start_tick": 30,
                "end_tick": 36,
            }
        ],
        "moved": [],
        "bumped": [],
    }

    class Invented:
        async def generate(self, schema, prompt, fallback):
            return Explanation(sentences=["RO-999 moved to B99 with T99 at 23:59."])

    assert asyncio.run(explain(Invented(), diff)) == " ".join(facts(diff))


def test_safety_words_override_llm_misclassification():
    class Wrong:
        async def generate(self, schema, prompt, fallback):
            return Intake(intent="service", customer_type="dropoff", symptoms="oil", vehicle="")

    value = asyncio.run(extract(Wrong(), "no brakes"))
    assert value.customer_type == "urgent"
    assert value.symptoms == "no brakes"


def test_two_valid_offers_and_reply_replans_exact_selected_slot():
    async def scenario():
        shop = replace(small_shop(), jobs=(Job("RO-X", frozenset({"LUBE"}), 6),))
        store = InMemoryStateStore(shop)
        service = BackendService(store, Hub(), adapter=LLMAdapter(LLMSettings()))
        await service.start()
        try:
            snapshot = await store.read()
            plan = replace(snapshot.result.schedule, assignments=(), unscheduled_ids=("RO-X",))
            offer = alternatives(shop, plan, "RO-X")
            assert len(offer["slots"]) == 2
            for slot in offer["slots"]:
                assignment = Assignment(**{k: v for k, v in slot.items() if k != "option"})
                assert not validate_schedule(
                    shop, replace(plan, assignments=(assignment,), unscheduled_ids=())
                )
            # Simulate a previously published bumped RO awaiting its customer.
            candidate = deepcopy(snapshot)
            candidate.shop = replace(shop, state_version=1)
            candidate.result = replace(snapshot.result, schedule=replace(plan, state_version=1))
            offer["state_version"] = 1
            candidate.offers["RO-X"] = offer
            assert await store.promote(0, candidate)
            initial_calls = service.solve_count
            await service.inbound(
                Inbound(
                    thread_id="reply",
                    customer_id="C1",
                    text="Option 2",
                    job_id="RO-X",
                    offer_version=1,
                )
            )
            for _ in range(500):
                if service.pending is None:
                    break
                await asyncio.sleep(0.02)
            for aid, thread in service.threads.items():
                if thread["status"] == "pending":
                    await service.resume(aid, Decision(decision="approve"))
            final = await store.read()
            assert service.solve_count == initial_calls + 1
            chosen = Assignment(**{k: v for k, v in offer["slots"][1].items() if k != "option"})
            assert chosen in final.result.schedule.assignments
            assert not validate_schedule(final.shop, final.result.schedule)
        finally:
            await service.close()

    asyncio.run(scenario())


def test_oem_zero_slots_queue_notice_and_no_hard_violations():
    with TestClient(create_app(store=InMemoryStateStore(small_shop()))) as client:
        client.post(
            "/api/comms/inbound",
            json={"thread_id": "oem", "customer_id": "C1", "text": "valve body transmission"},
        )
        state = approve_all(client)
        assert len(state["jobs"]) == 1
        jid = state["jobs"][0]["id"]
        offer = state["offers"][jid]
        assert offer["slots"] == []
        assert offer["notice"]["code"] == "INSUFFICIENT_SAME_DAY_SLOTS"
        assert offer["notice"]["manager_follow_up"]
        assert jid in state["deferred"]
        snap = client.portal.call(client.app.state.service.store.read)
        assert not validate_schedule(snap.shop, snap.result.schedule)


def test_full_day_no_invented_slots():
    shop = Shop(
        (Job("RO-X", frozenset({"LUBE"}), 6),),
        (Technician("T1", frozenset({"LUBE"}), break_start=0, break_end=108),),
        (Bay("B1"),),
        now_tick=108,
    )
    result = solve_schedule(shop)
    assert result.schedule is not None
    offer = alternatives(shop, result.schedule, "RO-X")
    assert offer["slots"] == [] and offer["notice"]["manager_follow_up"]
    assert not validate_schedule(shop, result.schedule)


def test_next_day_selection_leaves_locked_jobs_unchanged():
    async def scenario():
        shop = load_seed()
        store = InMemoryStateStore(shop)
        service = BackendService(store, Hub(), adapter=LLMAdapter(LLMSettings()))
        await service.start()
        try:
            snapshot = await store.read()
            job = next(j for j in shop.jobs if j.id == "RO-04")
            offer = alternatives(shop, snapshot.result.schedule, job.id)
            assert offer["slots"]
            candidate = deepcopy(snapshot)
            candidate.shop = replace(candidate.shop, state_version=1)
            candidate.result = replace(
                candidate.result, schedule=replace(candidate.result.schedule, state_version=1)
            )
            offer["state_version"] = 1
            candidate.offers[job.id] = offer
            await store.promote(0, candidate)
            locks = {j.id: j.locked for j in candidate.shop.jobs if j.status != "pending"}
            await service.inbound(
                Inbound(
                    thread_id="queue",
                    customer_id="C1",
                    text="next_day",
                    option="next_day",
                    job_id=job.id,
                    offer_version=1,
                )
            )
            for _ in range(500):
                if service.pending is None:
                    break
                await asyncio.sleep(0.02)
            for aid, thread in service.threads.items():
                if thread["status"] == "pending":
                    await service.resume(aid, Decision(decision="approve"))
            after = await store.read()
            assert job.id in after.deferred
            assert job.id in after.result.schedule.unscheduled_ids
            assert locks == {j.id: j.locked for j in after.shop.jobs if j.status != "pending"}
            assert not validate_schedule(after.shop, after.result.schedule)
        finally:
            await service.close()

    asyncio.run(scenario())


def test_failed_intake_retry_never_duplicates_jobs():
    calls = 0

    def flaky(shop):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("mock failure")
        return solve_schedule(shop)

    with TestClient(create_app(store=InMemoryStateStore(small_shop()), solver=flaky)) as client:
        client.post(
            "/api/comms/inbound",
            json={"thread_id": "retry", "customer_id": "C1", "text": "oil change"},
        )
        state = wait_flow(client)
        aid = next(iter(state["threads"]))
        assert state["threads"][aid]["status"] == "pending"
        reply = client.post(f"/api/hitl/{aid}/resume", json={"decision": "approve"})
        assert reply.status_code == 202
        after = approve_all(client)
        assert len(after["jobs"]) == 1


def test_reject_even_with_edit_fields_discards_candidate():
    with TestClient(create_app(store=InMemoryStateStore(small_shop()))) as client:
        service = client.app.state.service
        before = client.portal.call(service.store.read)
        client.post(
            "/api/comms/inbound",
            json={"thread_id": "reject", "customer_id": "C1", "text": "water pump"},
        )
        state = wait_flow(client)
        aid = next(iter(state["threads"]))
        response = client.post(
            f"/api/hitl/{aid}/resume", json={"decision": "reject", "modified_parts": ["filters"]}
        )
        assert response.status_code == 202
        assert response.json()["status"] == "rejected"
        assert client.portal.call(service.store.read) == before


def test_bumped_job_graph_emits_two_valid_offers():
    calls = 0
    job = Job("RO-X", frozenset({"LUBE"}), 6, tier="dropoff")
    shop = replace(small_shop(), jobs=(job,))

    def bump_once(snapshot):
        nonlocal calls
        calls += 1
        result = solve_schedule(snapshot)
        if calls == 2:
            result = replace(
                result, schedule=replace(result.schedule, assignments=(), unscheduled_ids=("RO-X",))
            )
        return result

    with TestClient(create_app(store=InMemoryStateStore(shop), solver=bump_once)) as client:
        before = client.portal.call(client.app.state.service.store.read)
        client.patch("/api/settings/autonomy", json={"max_auto_shift_mins": 20})
        paused = wait_flow(client)
        aid = next(iter(paused["threads"]))
        assert "DROPOFF_BUMPED" in paused["threads"][aid]["review"]["reasons"]
        assert client.portal.call(client.app.state.service.store.read) == before
        client.post(f"/api/hitl/{aid}/resume", json={"decision": "approve"})
        state = client.portal.call(client.app.state.service.store.read)
        assert len(state.offers["RO-X"]["slots"]) == 2
        assert any(m.get("job_id") == "RO-X" for m in state.messages)
        for slot in state.offers["RO-X"]["slots"]:
            assignment = Assignment(**{k: v for k, v in slot.items() if k != "option"})
            assert not validate_schedule(
                state.shop,
                replace(state.result.schedule, assignments=(assignment,), unscheduled_ids=()),
            )


def test_hallucination_and_adapter_error_do_not_block_explanation():
    diff = {"newly_scheduled": [], "moved": [], "bumped": []}

    class Broken:
        async def generate(self, *args):
            raise RuntimeError("mock adapter failure")

    assert asyncio.run(explain(Broken(), diff)) == "No assignment changes."
