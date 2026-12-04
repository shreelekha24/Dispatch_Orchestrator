"""One debounced solve worker; blocking OR-Tools runs off the event loop."""

import asyncio
from collections.abc import Callable
from contextlib import suppress
from dataclasses import asdict
from time import monotonic

from ..solver.cpsat_solver import solve_schedule
from ..solver.diff import schedule_diff
from ..solver.models import Shop, SolveError, SolveResult
from ..state.seed import load_seed
from ..state.store import Snapshot, StateStore
from .hub import Hub


def schedule_payload(state: Snapshot) -> dict:
    """Serialize the last committed plan with its own version."""
    result = state.result
    if result is None or result.schedule is None:
        return {}
    plan = result.schedule
    return {
        "state_version": plan.state_version,
        "solve_time_ms": result.solve_time_ms,
        "optimality_gap_pct": result.optimality_gap_pct,
        "relaxation_level": plan.relaxation_level,
        "assignments": [asdict(a) for a in plan.assignments],
        "tech_lunches": [asdict(lunch) for lunch in plan.lunches],
        "bay_blocks": [asdict(b) for b in state.committed_blocks],
        "unscheduled_ids": list(plan.unscheduled_ids),
    }


class BackendService:
    """Own event coalescing and version-safe publication for one ASGI process."""

    def __init__(
        self, store: StateStore, hub: Hub, solver: Callable[[Shop], SolveResult] = solve_schedule
    ) -> None:
        self.store, self.hub, self.solver = store, hub, solver
        self.wake = asyncio.Event()
        self.deadline = 0.0
        self.worker: asyncio.Task | None = None
        self.solve_count = 0
        self.stale_count = 0
        self.audit: list[dict] = []

    async def start(self) -> None:
        """Publish an initial valid plan before accepting requests."""
        await self.solve_once()
        self.worker = asyncio.create_task(self.run())

    async def close(self) -> None:
        """Stop the worker; a cancelled native solve has no commit path."""
        if self.worker:
            self.worker.cancel()
            with suppress(asyncio.CancelledError):
                await self.worker

    async def submit(self, change: Callable[[Snapshot], None], label: str) -> Snapshot:
        """Apply the event now, then extend the trailing 500 ms debounce."""
        state = await self.store.update(change)
        self.audit.append(
            {
                "event": label,
                "state_version": state.shop.state_version,
                "now_tick": state.shop.now_tick,
            }
        )
        self.audit = self.audit[-500:]
        self.deadline = monotonic() + 0.5
        self.wake.set()
        await self.hub.publish("AGENT_LOG", {**self.audit[-1], "message": "Event accepted"})
        return state

    async def reset(self) -> Snapshot:
        """Replace the day, never the monotonic version counter."""

        def change(state: Snapshot) -> None:
            state.shop = load_seed()
            state.result = None
            state.threads.clear()
            state.messages.clear()
            state.history.clear()
            state.committed_blocks = ()

        return await self.submit(change, "RESET")

    async def solve_once(self) -> bool:
        """Compare the captured version atomically before every commit."""
        before = await self.store.read()
        self.solve_count += 1
        try:
            result = await asyncio.to_thread(self.solver, before.shop)
        except Exception:
            # No arbitrary exception strings or sensitive inputs enter logs.
            result = SolveResult(
                None,
                "SOLVER_ERROR",
                0,
                None,
                (),
                SolveError("SOLVER_ERROR", "Solver failed; manager review required."),
            )
        try:
            committed = await self.store.commit(before.shop.state_version, result)
        except ValueError:
            result = SolveResult(
                None,
                "VALIDATION_FAILED",
                0,
                None,
                (),
                SolveError("VALIDATION_FAILED", "Candidate failed validation."),
            )
            committed = await self.store.commit(before.shop.state_version, result)
        if committed is None:
            self.stale_count += 1
            await self.hub.publish(
                "AGENT_LOG",
                {"message": "Stale solve discarded", "state_version": before.shop.state_version},
            )
            return False
        if result.schedule is None:
            thread = f"solver-{committed.shop.state_version}"
            await self.hub.publish(
                "HITL_REQUIRED",
                {
                    "thread_id": thread,
                    "state_version": committed.shop.state_version,
                    "error": committed.error,
                },
            )
            return True
        payload = schedule_payload(committed)
        payload["diff"] = schedule_diff(before.shop.previous, result.schedule.assignments)
        await self.hub.publish("SCHEDULE_UPDATED", payload)
        await self.hub.publish(
            "KPI_UPDATE",
            {
                "state_version": committed.shop.state_version,
                "ros_completed": sum(j.status == "completed" for j in committed.shop.jobs),
                "solve_time_ms": result.solve_time_ms,
                "hard_violations": 0,
            },
        )
        return True

    async def run(self) -> None:
        """Coalesce bursts; an event during solving invalidates that result."""
        while True:
            await self.wake.wait()
            while True:
                self.wake.clear()
                remaining = self.deadline - monotonic()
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
