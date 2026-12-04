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

    def __init__(self, shop: Shop) -> None:
        self._state = Snapshot(shop)
        self._lock = asyncio.Lock()

    async def read(self) -> Snapshot:
        """Return an owned snapshot so callers cannot mutate live state."""
        async with self._lock:
            return deepcopy(self._state)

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
