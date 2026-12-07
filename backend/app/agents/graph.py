"""Compiled LangGraph with private candidate state and real checkpointed interrupts."""

import asyncio
from collections.abc import Awaitable, Callable
from copy import deepcopy
from dataclasses import asdict, replace
from typing import TypedDict

from langgraph.checkpoint.memory import MemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from ..adapters.dms import DMSAdapter
from ..llm.adapter import LLMAdapter
from ..ml.predictor import DurationPredictor
from ..solver.diff import schedule_diff
from ..solver.models import (
    Assignment,
    Bay,
    BayBlock,
    Job,
    Lunch,
    Schedule,
    Shop,
    SolveError,
    SolveResult,
    Technician,
)
from ..solver.validator import validate_schedule
from ..state.store import Snapshot
from .nodes.customer import alternatives
from .nodes.explain import explain
from .nodes.intake import Intake, extract
from .nodes.parts import extract_parts
from .nodes.triage import RuleEstimator


class Flow(TypedDict, total=False):
    """All candidate data are checkpointed, never shared mutable store references."""

    approval_id: str
    generation: int
    base: Snapshot
    candidate: Snapshot
    staged: Snapshot
    requests: list[dict]
    facts: list[dict]
    estimates: list[dict]
    inventory: list[dict]
    diff: dict
    reasons: list[str]
    decision: str
    status: str
    explanation: str
    customer_messages: list[dict]
    triggers: list[str]


def risk_reasons(
    base: Snapshot, candidate: Snapshot, inventory: list[dict], diff: dict
) -> list[str]:
    """Evaluate impact on existing work, costs, stock, and hard-constraint recovery."""
    plan = candidate.result.schedule
    if plan is None:
        return ["NO_VALID_SCHEDULE"]
    reasons = []
    if any(abs(m["delta_mins"]) > base.policy["max_auto_shift_mins"] for m in diff["moved"]):
        reasons.append("LARGE_SHIFT")
    old_jobs = {j.id: j for j in base.shop.jobs}
    if any(
        old_jobs[a["job_id"]].tier == "dropoff" for a in diff["bumped"] if a["job_id"] in old_jobs
    ):
        reasons.append("DROPOFF_BUMPED")
    before = {a.job_id: a for a in base.shop.previous}
    after = {a.job_id: a for a in plan.assignments}
    if base.policy["protect_waiter_sla"] and any(
        j.tier == "waiter"
        and j.id in before
        and before[j.id].end_tick <= j.promised_tick
        and (j.id not in after or after[j.id].end_tick > j.promised_tick)
        for j in base.shop.jobs
    ):
        reasons.append("WAITER_SLA")
    if any(p["gated"] for p in inventory):
        reasons.append("PARTS_TRANSFER_OR_BACKORDER")
    if sum(p["cost"] for p in inventory) > base.policy["auto_approve_parts_usd"]:
        reasons.append("PARTS_COST")
    if plan.relaxation_level:
        reasons.append("RELAXED_POLICY")
    if any(
        m["job_id"] in old_jobs and old_jobs[m["job_id"]].status != "pending" for m in diff["moved"]
    ):
        reasons.append("LOCKED_BAY_RELOCATION")
    return reasons


class Workflow:
    """Nodes are replay-safe; only the commit callback may mutate the live store."""

    def __init__(
        self,
        adapter: LLMAdapter,
        planner: Callable[[Snapshot], SolveResult],
        commit: Callable[[Flow], Awaitable[bool]],
        log: Callable[[str, str], Awaitable[None]],
    ) -> None:
        self.adapter, self.planner, self.commit, self.log = adapter, planner, commit, log
        self.estimator, self.dms = RuleEstimator(), DMSAdapter()
        self.duration_predictor = DurationPredictor()
        classes = (
            Snapshot,
            Assignment,
            Bay,
            BayBlock,
            Job,
            Lunch,
            Schedule,
            Shop,
            SolveError,
            SolveResult,
            Technician,
        )
        saver = MemorySaver(
            serde=JsonPlusSerializer(
                allowed_msgpack_modules=[(cls.__module__, cls.__name__) for cls in classes]
            )
        )
        builder = StateGraph(Flow)
        for name in (
            "intake",
            "triage",
            "inventory",
            "solve",
            "risk_gate",
            "customer",
            "commit_plan",
            "explain",
        ):
            builder.add_node(name, getattr(self, name))
        builder.add_edge(START, "intake")
        for left, right in (
            ("intake", "triage"),
            ("triage", "inventory"),
            ("inventory", "solve"),
            ("solve", "risk_gate"),
        ):
            builder.add_edge(left, right)
        builder.add_conditional_edges(
            "risk_gate", lambda s: "customer" if s["decision"] == "approve" else END
        )
        builder.add_edge("customer", "commit_plan")
        builder.add_conditional_edges(
            "commit_plan", lambda s: "explain" if s["status"] == "committed" else END
        )
        builder.add_edge("explain", END)
        self.graph = builder.compile(checkpointer=saver)

    async def intake(self, state: Flow) -> dict:
        await self.log(state["approval_id"], "intake")
        facts = []
        for request in state["requests"]:
            fact = await extract(self.adapter, request["text"], request.get("vehicle_hint") or "")
            facts.append(fact.model_dump())
        return {"facts": facts}

    async def triage(self, state: Flow) -> dict:
        await self.log(state["approval_id"], "triage")
        estimates = []
        for fact in state["facts"]:
            intake = Intake(**fact)
            rule = self.estimator.predict(intake)
            parts = await extract_parts(self.adapter, intake.symptoms, rule.parts)
            estimate = await asyncio.to_thread(self.duration_predictor.predict, intake, rule)
            estimates.append(asdict(replace(estimate, parts=parts)))
        return {"estimates": estimates}

    async def inventory(self, state: Flow) -> dict:
        await self.log(state["approval_id"], "inventory")
        candidate = deepcopy(state["staged"])
        rows = []
        for index, (request, fact, estimate) in enumerate(
            zip(state["requests"], state["facts"], state["estimates"], strict=True)
        ):
            parts = tuple(request.get("modified_parts", estimate["parts"]))
            stock = self.dms.lookup(parts, candidate.shop.now_tick)
            rows.append(asdict(stock))
            tier = request.get("priority_override") or fact["customer_type"]
            now = candidate.shop.now_tick
            jid = f"RO-{state['approval_id']}-{index + 1}"
            job = Job(
                jid,
                frozenset({estimate["skill"]}),
                estimate["p80"],
                bay_type=estimate["bay_type"],
                tier=tier,
                revenue=estimate["revenue"],
                ready_tick=stock.ready_tick,
                oem_backorder=stock.oem,
                description=request["text"],
                promised_tick=now + estimate["p80"] + (9 if tier == "urgent" else 12)
                if tier != "dropoff"
                else candidate.shop.close_tick,
            )
            candidate.shop = replace(candidate.shop, jobs=(*candidate.shop.jobs, job))
            candidate.customers[jid] = {
                "customer_id": request["customer_id"],
                "thread_id": request["thread_id"],
                "channel": request["channel"],
                "p50_ticks": estimate["p50"],
                "p80_ticks": estimate["p80"],
                "parts": list(stock.parts),
            }
        return {"candidate": candidate, "inventory": rows}

    async def solve(self, state: Flow) -> dict:
        await self.log(state["approval_id"], "solve")
        candidate = deepcopy(state["candidate"])
        try:
            result = await asyncio.to_thread(self.planner, candidate)
            if result.schedule is not None and validate_schedule(candidate.shop, result.schedule):
                raise ValueError("Invalid solver output")
        except Exception:
            result = SolveResult(
                None,
                "SOLVER_ERROR",
                0,
                None,
                (),
                SolveError("SOLVER_ERROR", "No valid candidate; manager review required"),
            )
        candidate.result = result
        diff = schedule_diff(
            state["base"].shop.previous, result.schedule.assignments if result.schedule else ()
        )
        reasons = risk_reasons(state["base"], candidate, state["inventory"], diff)
        if any(estimate.get("review_note") for estimate in state["estimates"]):
            reasons.append("TRIAGE_REVIEW")
        if "PARTS_DELAY" in state.get("triggers", []):
            reasons.append("PARTS_DELAY")
        return {"candidate": candidate, "diff": diff, "reasons": reasons}

    async def risk_gate(self, state: Flow) -> dict:
        await self.log(state["approval_id"], "risk_gate")
        if state["reasons"]:
            decision = interrupt(
                {
                    "approval_id": state["approval_id"],
                    "description": "\n".join(request["text"] for request in state["requests"]),
                    "base_version": state["base"].shop.state_version,
                    "reasons": state["reasons"],
                    "diff": state["diff"],
                    "inventory": state["inventory"],
                    "estimates": state["estimates"],
                }
            )
        else:
            decision = "approve"
        return {"decision": decision, "status": "rejected" if decision == "reject" else "approved"}

    async def customer(self, state: Flow) -> dict:
        """Prepare messages and deferrals privately, before the atomic commit."""
        await self.log(state["approval_id"], "customer")
        candidate = deepcopy(state["candidate"])
        plan = candidate.result.schedule
        affected = {a["job_id"] for a in state["diff"]["bumped"]}
        affected.update(
            m["job_id"]
            for m in state["diff"]["moved"]
            if (m["old"]["start_tick"], m["old"]["end_tick"])
            != (m["new"]["start_tick"], m["new"]["end_tick"])
        )
        previous_plan = state["base"].result.schedule if state["base"].result else None
        affected.update(
            set(plan.unscheduled_ids) - set(previous_plan.unscheduled_ids if previous_plan else ())
        )
        messages = []
        for job in candidate.shop.jobs:
            if job.status != "pending" or job.id not in affected or job.id in candidate.bookings:
                continue
            offer = await asyncio.to_thread(alternatives, candidate.shop, plan, job.id)
            candidate.offers[job.id] = offer
            if not offer["slots"]:
                candidate.deferred[job.id] = {
                    "status": "queued",
                    "reason": "NO_SAME_DAY_CAPACITY",
                    "ready_tick": job.ready_tick,
                    "manager_follow_up": True,
                }
                candidate.shop = replace(
                    candidate.shop,
                    jobs=tuple(
                        replace(j, ready_tick=max(j.ready_tick, candidate.shop.close_tick + 1))
                        if j.id == job.id
                        else j
                        for j in candidate.shop.jobs
                    ),
                )
            messages.append({**candidate.customers.get(job.id, {}), **offer})
        # Any automatic queueing concerns already-unscheduled jobs only.
        if validate_schedule(candidate.shop, plan):
            raise ValueError("Customer preparation invalidated candidate")
        candidate.messages.extend(messages)
        candidate.messages = candidate.messages[-500:]
        return {"candidate": candidate, "customer_messages": messages}

    async def commit_plan(self, state: Flow) -> dict:
        await self.log(state["approval_id"], "commit")
        return {"status": "committed" if await self.commit(state) else "stale"}

    async def explain(self, state: Flow) -> dict:
        await self.log(state["approval_id"], "explain")
        text = await explain(self.adapter, state["diff"])
        return {"explanation": text}
