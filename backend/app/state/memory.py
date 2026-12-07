"""Single-process storage; deployed Redis persistence remains a separate adapter."""

import asyncio
from collections.abc import Callable
from copy import deepcopy
from dataclasses import asdict, replace

from ..solver.models import Shop, SolveResult
from ..solver.validator import validate_schedule
from .store import Snapshot


class InMemoryStateStore:
    """Copy snapshots and guard every mutation with one asynchronous lock."""

    storage_name = "in_memory"

    def __init__(self, shop: Shop) -> None:
        self._state = Snapshot(shop)
        self._lock = asyncio.Lock()
        self._deadline = 0.0
        self._threads: dict = {}

    async def touch_debounce(self) -> None:
        self._deadline = asyncio.get_running_loop().time() + 0.5

    async def debounce_remaining(self) -> float:
        return max(0, self._deadline - asyncio.get_running_loop().time())

    async def save_threads(self, threads: dict) -> None:
        self._threads = deepcopy(threads)

    async def load_threads(self) -> dict:
        return deepcopy(self._threads)

    async def close(self) -> None:
        """No external resource to close."""

    async def read(self) -> Snapshot:
        """Return an owned snapshot so callers cannot mutate live state."""
        async with self._lock:
            return deepcopy(self._state)

    async def update_policy(self, values: dict) -> Snapshot:
        """Persist risk-only metadata without scheduling; invalidate older candidates."""
        async with self._lock:
            if all(self._state.policy.get(key) == value for key, value in values.items()):
                return deepcopy(self._state)
            candidate = deepcopy(self._state)
            candidate.policy.update(values)
            version = candidate.shop.state_version + 1
            candidate.shop = replace(candidate.shop, state_version=version)
            if candidate.result and candidate.result.schedule:
                plan = replace(candidate.result.schedule, state_version=version)
                if not validate_schedule(candidate.shop, plan):
                    candidate.result = replace(candidate.result, schedule=plan)
            self._state = candidate
            return deepcopy(candidate)

    async def close_order(self, version: int, job_id: str, status: str) -> Snapshot | None:
        """Archive only unlocked work and atomically release its allocation."""
        async with self._lock:
            state = self._state
            if state.shop.state_version != version:
                return None
            job = next((j for j in state.shop.jobs if j.id == job_id), None)
            if (
                job is None
                or job.status != "pending"
                or status not in ("canceled", "followup_confirmed")
            ):
                return None
            if state.result is None or state.result.schedule is None:
                return None
            plan = state.result.schedule
            if status == "followup_confirmed" and job_id not in plan.unscheduled_ids:
                return None
            candidate = deepcopy(state)
            candidate.archived_orders[job_id] = {**asdict(job), "status": status}
            candidate.shop = replace(
                state.shop,
                jobs=tuple(j for j in state.shop.jobs if j.id != job_id),
                previous=tuple(a for a in state.shop.previous if a.job_id != job_id),
                state_version=version + 1,
            )
            plan = replace(
                plan,
                assignments=tuple(a for a in plan.assignments if a.job_id != job_id),
                unscheduled_ids=tuple(i for i in plan.unscheduled_ids if i != job_id),
                state_version=version + 1,
            )
            if validate_schedule(candidate.shop, plan):
                raise ValueError("Closing order produced an invalid schedule")
            candidate.result = replace(state.result, schedule=plan)
            candidate.offers.pop(job_id, None)
            candidate.bookings.pop(job_id, None)
            candidate.deferred.pop(job_id, None)
            message = {
                **candidate.customers.get(job_id, {}),
                "job_id": job_id,
                "state_version": version + 1,
                "status": status,
                "message": "Booking canceled."
                if status == "canceled"
                else "Next-day follow-up confirmed by manager; no next-day slot booked.",
            }
            candidate.messages = [*candidate.messages, message][-500:]
            self._state = candidate
            return deepcopy(candidate)

    async def save_offer(self, version: int, customer_id: str, offer: dict) -> Snapshot | None:
        """Replace metadata only if the same pending customer's snapshot is still current."""
        async with self._lock:
            state = self._state
            job = next((j for j in state.shop.jobs if j.id == offer["job_id"]), None)
            if (
                state.shop.state_version != version
                or job is None
                or job.status != "pending"
                or state.customers.get(job.id, {}).get("customer_id") != customer_id
            ):
                return None
            state.offers[job.id] = deepcopy(offer)
            return deepcopy(state)

    async def promote(self, version: int, candidate: Snapshot) -> Snapshot | None:
        """Atomically replace live state only after candidate validation and approval."""
        async with self._lock:
            if self._state.shop.state_version != version:
                return None
            if candidate.shop.state_version <= version:
                raise ValueError("Candidate version must advance")
            if candidate.result is None or candidate.result.schedule is None:
                raise ValueError("Candidate has no valid schedule")
            errors = validate_schedule(candidate.shop, candidate.result.schedule)
            if errors:
                raise ValueError("Invalid candidate schedule")
            promoted = deepcopy(candidate)
            assigned = {a.job_id: a for a in promoted.result.schedule.assignments}
            promoted.shop = replace(
                promoted.shop,
                previous=promoted.result.schedule.assignments,
                jobs=tuple(
                    replace(j, locked=assigned[j.id]) if j.status == "in_progress" else j
                    for j in promoted.shop.jobs
                ),
            )
            promoted.committed_blocks = promoted.shop.blocks
            promoted.solving = False
            promoted.error = None
            self._state = promoted
            return deepcopy(promoted)

    async def update(self, change: Callable[[Snapshot], None]) -> Snapshot:
        """Apply all-or-nothing changes and increment the version even on reset."""
        async with self._lock:
            candidate = deepcopy(self._state)
            change(candidate)
            candidate.shop = replace(
                candidate.shop, state_version=self._state.shop.state_version + 1
            )
            candidate.solving = True
            candidate.error = None
            self._state = candidate
            return deepcopy(candidate)

    async def commit(self, version: int, result: SolveResult) -> Snapshot | None:
        """Reject stale or invalid candidates before publishing any schedule."""
        async with self._lock:
            if self._state.shop.state_version != version:
                return None
            if result.schedule is not None:
                errors = validate_schedule(self._state.shop, result.schedule)
                if errors:
                    raise ValueError("Invalid schedule: " + "; ".join(errors))
                self._state.result = result
                self._state.committed_blocks = self._state.shop.blocks
                assigned = {a.job_id: a for a in result.schedule.assignments}
                self._state.shop = replace(
                    self._state.shop,
                    previous=result.schedule.assignments,
                    jobs=tuple(
                        replace(job, locked=assigned[job.id])
                        if job.status == "in_progress"
                        else job
                        for job in self._state.shop.jobs
                    ),
                )
                self._state.error = None
            else:
                self._state.error = (
                    asdict(result.error)
                    if result.error
                    else {
                        "code": result.status,
                        "message": "No valid schedule",
                        "manager_hitl_required": True,
                    }
                )
                self._state.threads[f"solver-{version}"] = {
                    "kind": "solver_error",
                    "status": "pending",
                    "error": self._state.error,
                }
            self._state.solving = False
            return deepcopy(self._state)
