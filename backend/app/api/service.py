"""Private debounced candidates, checkpointed approvals and atomic promotion."""

import asyncio
from collections.abc import Callable
from contextlib import suppress
from copy import deepcopy
from dataclasses import asdict, replace
from time import monotonic

from langgraph.types import Command

from ..adapters.comms import CommsAdapter
from ..agents.graph import Flow, Workflow
from ..llm.adapter import LLMAdapter
from ..solver.cpsat_solver import solve_schedule
from ..solver.models import Assignment, Shop, SolveError, SolveResult
from ..solver.validator import validate_schedule
from ..state.seed import load_seed
from ..state.store import Snapshot, StateStore
from .contracts import Decision, Inbound
from .events import EventError, advance
from .hub import Hub


def schedule_payload(state: Snapshot) -> dict:
    """Serialize only the last validated committed schedule."""
    if state.result is None or state.result.schedule is None:
        return {}
    plan = state.result.schedule
    return {
        "state_version": plan.state_version,
        "solve_time_ms": state.result.solve_time_ms,
        "optimality_gap_pct": state.result.optimality_gap_pct,
        "relaxation_level": plan.relaxation_level,
        "assignments": [asdict(a) for a in plan.assignments],
        "tech_lunches": [asdict(lunch) for lunch in plan.lunches],
        "bay_blocks": [asdict(b) for b in state.committed_blocks],
        "unscheduled_ids": list(plan.unscheduled_ids),
    }


class BackendService:
    """A single worker coalesces proposals; no pause changes the live shop."""

    def __init__(
        self,
        store: StateStore,
        hub: Hub,
        solver: Callable[[Shop], SolveResult] = solve_schedule,
        adapter: LLMAdapter | None = None,
    ) -> None:
        self.store, self.hub, self.solver = store, hub, solver
        self.comms = CommsAdapter(hub.publish)
        self.adapter = adapter if adapter is not None else LLMAdapter()
        self.lock = asyncio.Lock()
        self.resume_lock = asyncio.Lock()
        self.wake = asyncio.Event()
        self.deadline = 0.0
        self.worker: asyncio.Task | None = None
        self.solve_count = 0
        self.stale_count = 0
        self.audit: list[dict] = []
        self.pending: Flow | None = None
        self.generation = 0
        self.counter = 0
        self.threads: dict[str, dict] = {}
        self.aliases: dict[str, str] = {}
        self.workflow = Workflow(self.adapter, self.plan, self.promote, self.log)

    async def log(self, approval_id: str, node: str) -> None:
        """Stream node activity without customer input or provider secrets."""
        await self.hub.publish("AGENT_LOG", {"approval_id": approval_id, "node": node})

    def plan(self, candidate: Snapshot) -> SolveResult:
        """Pin accepted bookings in a temporary solve, validate original pending semantics."""
        self.solve_count += 1
        shop = candidate.shop
        forced = replace(
            shop,
            jobs=tuple(
                replace(j, status="in_progress", locked=candidate.bookings[j.id])
                if j.id in candidate.bookings and j.status == "pending"
                else j
                for j in shop.jobs
            ),
        )
        result = self.solver(forced)
        if result.schedule is not None:
            assigned = {a.job_id: a for a in result.schedule.assignments}
            if validate_schedule(shop, result.schedule) or any(
                assigned.get(jid) != slot
                for jid, slot in candidate.bookings.items()
                if any(j.id == jid and j.status == "pending" for j in shop.jobs)
            ):
                return SolveResult(
                    None,
                    "INVALID_BOOKING",
                    result.solve_time_ms,
                    None,
                    (),
                    SolveError("INVALID_BOOKING", "Selected slot is no longer feasible"),
                )
        return result

    async def start(self) -> None:
        """Initial seed planning has no proposed change requiring approval."""
        self.threads = await self.store.load_threads()
        # Executable checkpoints are process-local until durable LangGraph persistence.
        # Preserve audit history but never resume an orphaned approval after restart.
        for thread in self.threads.values():
            if thread["status"] in ("pending", "running", "resuming"):
                thread["status"] = "stale"
        self.counter = max(
            (
                int(key.split("-")[-1])
                for key in self.threads
                if key.startswith("approval-") and key.split("-")[-1].isdigit()
            ),
            default=0,
        )
        await self.store.save_threads(self.threads)
        before = await self.store.read()
        result = await asyncio.to_thread(self.plan, before)
        await self.store.commit(before.shop.state_version, result)
        self.worker = asyncio.create_task(self.run())

    async def close(self) -> None:
        """Cancel outstanding work and close the optional HTTP client."""
        if self.worker:
            self.worker.cancel()
            with suppress(asyncio.CancelledError):
                await self.worker
        await self.adapter.close()
        await self.comms.close()
        await self.store.close()

    async def submit(
        self, change: Callable[[Snapshot], None], label: str, request: dict | None = None
    ) -> Snapshot:
        """Stage an all-or-nothing proposal; return its prospective version."""
        async with self.lock:
            base = await self.store.read()
            flow = deepcopy(self.pending)
            if flow is None or flow["base"].shop.state_version != base.shop.state_version:
                flow = {"base": base, "candidate": deepcopy(base), "requests": [], "triggers": []}
            if request and any(r["thread_id"] == request["thread_id"] for r in flow["requests"]):
                raise EventError("Thread already exists in pending batch")
            candidate = flow["candidate"]
            change(candidate)
            candidate.shop = replace(candidate.shop, state_version=candidate.shop.state_version + 1)
            candidate.solving = True
            self.generation += 1
            flow["generation"] = self.generation
            flow["triggers"].append(label)
            if request:
                flow["requests"].append(request)
            self.pending = flow
            await self.store.touch_debounce()
            self.deadline = monotonic() + 0.5
            self.wake.set()
            self.audit.append({"event": label, "proposed_version": candidate.shop.state_version})
            self.audit = self.audit[-500:]
        await self.hub.publish("AGENT_LOG", {"message": "Proposal queued", "event": label})
        return deepcopy(candidate)

    async def update_policy(self, values: dict) -> Snapshot:
        """Save thresholds directly; only pre-existing event work may need replanning."""
        async with self.lock:
            before = await self.store.read()
            state = await self.store.update_policy(values)
            if state.shop.state_version != before.shop.state_version:
                self.generation += 1
                if (
                    self.pending is not None
                    and self.pending["base"].shop.state_version < before.shop.state_version
                ):
                    # The prior event already committed and is only finishing narration.
                    self.pending = None
                if self.pending is not None:
                    # Preserve queued events; discard in-flight results using old risk policy.
                    flow = self.pending
                    delta = flow["candidate"].shop.state_version - flow["base"].shop.state_version
                    flow["base"] = deepcopy(state)
                    flow["candidate"].policy = deepcopy(state.policy)
                    flow["candidate"].shop = replace(
                        flow["candidate"].shop, state_version=state.shop.state_version + delta
                    )
                    flow["generation"] = self.generation
            await self.hub.publish(
                "AGENT_LOG",
                {
                    "event": "AUTONOMY_UPDATED",
                    "message": "Guardrails saved; schedule unchanged",
                    "state_version": state.shop.state_version,
                    "autonomy": state.policy,
                },
            )
        return state

    async def reset(self) -> Snapshot:
        """Reset immediately invalidates every in-flight/paused candidate."""
        async with self.lock:
            self.generation += 1
            self.pending = None
            self.aliases.clear()
            for thread in self.threads.values():
                if thread["status"] in ("pending", "running"):
                    thread["status"] = "stale"

            def change(state: Snapshot) -> None:
                fresh = Snapshot(load_seed())
                state.__dict__.update(fresh.__dict__)

            await self.store.update(change)
        # Queue seed planning against the reset version; same commit path as any proposal.
        return await self.submit(lambda s: None, "RESET")

    async def inbound(self, message: Inbound) -> dict:
        """Queue new intake or a versioned customer response."""
        if message.job_id is not None:

            def choose(state: Snapshot) -> None:
                offer = state.offers.get(message.job_id)
                job = next((j for j in state.shop.jobs if j.id == message.job_id), None)
                if offer is None or job is None or job.status != "pending":
                    raise EventError("Unknown offer or job no longer pending")
                owner = state.customers.get(job.id)
                if owner and owner["customer_id"] != message.customer_id:
                    raise EventError("Offer belongs to another customer")
                expected = message.offer_version
                if (
                    expected is None
                    or expected != offer["state_version"]
                    or expected != state.shop.state_version
                ):
                    raise EventError("STALE_OFFER: request current alternatives")
                advance(state, message.event_tick)
                option = message.option
                if option is None:
                    text = message.text.strip().lower()
                    option = (
                        "next_day"
                        if text == "next_day"
                        else (int(text[-1]) if text in ("option 1", "option 2") else None)
                    )
                if option == "next_day":
                    state.deferred[job.id] = {
                        "status": "queued",
                        "manager_follow_up": True,
                        "reason": "CUSTOMER_REQUEST",
                    }
                    state.bookings.pop(job.id, None)
                    state.shop = replace(
                        state.shop,
                        jobs=tuple(
                            replace(j, ready_tick=max(j.ready_tick, state.shop.close_tick + 1))
                            if j.id == job.id
                            else j
                            for j in state.shop.jobs
                        ),
                    )
                else:
                    slot = next((s for s in offer["slots"] if s["option"] == option), None)
                    if slot is None:
                        raise EventError("Unknown slot option")
                    state.bookings[job.id] = Assignment(
                        **{k: v for k, v in slot.items() if k != "option"}
                    )
                    state.deferred.pop(job.id, None)
                state.offers.pop(job.id, None)

            candidate = await self.submit(choose, "CUSTOMER_REPLY")
        else:
            if message.thread_id in self.aliases or any(
                r["thread_id"] == message.thread_id
                for r in (self.pending or {}).get("requests", [])
            ):
                raise EventError("Thread already exists")
            candidate = await self.submit(
                lambda s: advance(s, message.event_tick), "INTAKE", message.model_dump()
            )
        return {
            "status": "queued",
            "thread_id": message.thread_id,
            "state_version": candidate.shop.state_version,
            "now_tick": candidate.shop.now_tick,
        }

    async def promote(self, flow: Flow) -> bool:
        """Check generation and store version in the same serialized commit section."""
        async with self.lock:
            if flow["generation"] != self.generation:
                return False
            state = await self.store.promote(flow["base"].shop.state_version, flow["candidate"])
            if state is None:
                return False
            payload = schedule_payload(state)
            payload["diff"] = flow["diff"]
            await self.hub.publish("SCHEDULE_UPDATED", payload)
            await self.hub.publish(
                "KPI_UPDATE",
                {
                    "state_version": state.shop.state_version,
                    "hard_violations": 0,
                    "ros_completed": sum(j.status == "completed" for j in state.shop.jobs),
                    "solve_time_ms": state.result.solve_time_ms,
                },
            )
            for message in flow.get("customer_messages", []):
                await self.comms.send(message)
        return True

    async def finish(self, approval_id: str, output: dict) -> None:
        """Publish interrupts only once, outside the replayed risk node."""
        thread = self.threads[approval_id]
        if output.get("__interrupt__"):
            thread["status"] = "pending"
            thread["review"] = output["__interrupt__"][0].value
            await self.store.save_threads(self.threads)
            await self.hub.publish("HITL_REQUIRED", {"thread_id": approval_id, **thread["review"]})
        else:
            thread["status"] = output.get("status", "failed")
            await self.store.save_threads(self.threads)
            if output.get("explanation"):
                await self.hub.publish(
                    "AGENT_LOG", {"approval_id": approval_id, "explanation": output["explanation"]}
                )
            if thread["status"] == "rejected":
                await self.hub.publish(
                    "CUSTOMER_MESSAGE",
                    {
                        "approval_id": approval_id,
                        "status": "rejected",
                        "message": "Candidate discarded; the live shop is unchanged.",
                    },
                )

    async def solve_once(self) -> bool:
        """Execute one graph run; later proposals invalidate its captured generation."""
        async with self.lock:
            if self.pending is None:
                return True
            flow = deepcopy(self.pending)
            self.counter += 1
            flow["staged"] = deepcopy(flow["candidate"])
            aid = f"approval-{self.counter}"
            flow["approval_id"] = aid
            self.threads[aid] = {
                "status": "running",
                "base_version": flow["base"].shop.state_version,
            }
            for request in flow["requests"]:
                self.aliases[request["thread_id"]] = aid
        try:
            output = await self.workflow.graph.ainvoke(flow, {"configurable": {"thread_id": aid}})
        except Exception as error:
            self.threads[aid]["status"] = "failed"
            self.threads[aid]["error_type"] = type(error).__name__
            await self.hub.publish(
                "HITL_REQUIRED",
                {"thread_id": aid, "code": "GRAPH_FAILED", "message": "Candidate not committed"},
            )
            output = {"status": "failed"}
        async with self.lock:
            stale = flow["generation"] != self.generation or output.get("status") == "stale"
            if stale and output.get("status") != "committed":
                self.stale_count += 1
                self.threads[aid]["status"] = "stale"
                await self.store.save_threads(self.threads)
                return False
            if not stale:
                self.pending = None
        await self.finish(aid, output)
        return not stale

    async def resume(self, thread_id: str, decision: Decision) -> dict:
        """Serialize resume requests so a checkpoint cannot be approved twice."""
        async with self.resume_lock:
            return await self._resume(thread_id, decision)

    async def _resume(self, thread_id: str, decision: Decision) -> dict:
        """Resume the actual checkpoint; stale approvals return a structured conflict."""
        aid = self.aliases.get(thread_id, thread_id)
        thread = self.threads.get(aid)
        if thread is None or thread["status"] != "pending":
            raise EventError("UNKNOWN_APPROVAL: approval is not pending")
        config = {"configurable": {"thread_id": aid}}
        checkpoint = await self.workflow.graph.aget_state(config)
        flow = checkpoint.values
        current = await self.store.read()
        if decision.decision != "reject" and (
            current.shop.state_version != flow["base"].shop.state_version
            or flow["generation"] != self.generation
        ):
            raise EventError("STALE_STATE: resubmit against the current shop")
        if decision.decision != "reject" and (
            decision.event_tick is not None
            or decision.modified_parts is not None
            or decision.priority_override
        ):
            # Edits re-enter intake/solve/risk; they never approve an unseen revised plan.
            if not flow["requests"]:
                raise EventError("EDIT_UNSUPPORTED: resubmit the event with updated fields")
            requests = deepcopy(flow["requests"])
            for request in requests:
                if decision.modified_parts is not None:
                    request["modified_parts"] = decision.modified_parts
                if decision.priority_override:
                    request["priority_override"] = decision.priority_override
            await self.workflow.graph.ainvoke(Command(resume="reject"), config)
            thread["status"] = "superseded"
            async with self.lock:
                self.generation += 1
                candidate = deepcopy(flow["staged"])
                advance(candidate, decision.event_tick)
                self.pending = {
                    "base": flow["base"],
                    "candidate": candidate,
                    "requests": requests,
                    "triggers": flow["triggers"],
                    "generation": self.generation,
                }
                self.deadline = monotonic() + 0.5
                self.wake.set()
            return {
                "status": "queued",
                "message": "Edited candidate will be solved and gated again",
            }
        if decision.decision == "edit":
            raise EventError("EMPTY_EDIT: supply parts or priority")
        if decision.decision == "approve" and flow["candidate"].result.schedule is None:
            # Retry the failed candidate under a new graph, not a fake approval.
            async with self.lock:
                self.generation += 1
                flow = deepcopy(flow)
                flow["generation"] = self.generation
                flow["candidate"] = deepcopy(flow["staged"])
                self.pending = flow
                self.deadline = monotonic() + 0.5
                self.wake.set()
                thread["status"] = "superseded"
            return {"status": "queued"}
        # Serializing each resume prevents duplicate commits from concurrent approvals.
        thread["status"] = "resuming"
        output = await self.workflow.graph.ainvoke(Command(resume=decision.decision), config)
        await self.finish(aid, output)
        if output.get("status") == "stale":
            raise EventError("STALE_STATE: candidate was not committed")
        return {
            "status": thread["status"],
            "approval_id": aid,
            "state_version": (await self.store.read()).shop.state_version,
        }

    async def run(self) -> None:
        """One trailing 500 ms window, one graph/solve per burst."""
        while True:
            await self.wake.wait()
            while True:
                self.wake.clear()
                remaining = max(self.deadline - monotonic(), await self.store.debounce_remaining())
                if remaining > 0:
                    try:
                        await asyncio.wait_for(self.wake.wait(), timeout=remaining)
                        continue
                    except TimeoutError:
                        pass
                accepted = await self.solve_once()
                if not accepted or self.wake.is_set():
                    continue
                break
