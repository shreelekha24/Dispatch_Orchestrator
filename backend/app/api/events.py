"""Deterministic physical transitions, separate from planning and transport."""

from dataclasses import replace

from ..solver.models import Assignment, BayBlock, Job, Tier, duration
from ..state.store import Snapshot
from .contracts import Chaos, TechAction


class EventError(ValueError):
    """Invalid or physically impossible user action; abort the entire mutation."""


def advance(state: Snapshot, tick: int | None) -> None:
    """Only explicit ticks advance the clock; preserve lunches already started."""
    now = max(state.shop.now_tick, tick) if tick is not None else state.shop.now_tick
    fixed = {lunch.tech_id: lunch for lunch in state.shop.fixed_lunches}
    if state.result and state.result.schedule:
        fixed.update(
            {
                lunch.tech_id: lunch
                for lunch in state.result.schedule.lunches
                if lunch.start_tick < now
            }
        )
    state.shop = replace(state.shop, now_tick=now, fixed_lunches=tuple(fixed.values()))


def replace_job(state: Snapshot, job: Job) -> None:
    """Replace one immutable job in the snapshot."""
    state.shop = replace(
        state.shop, jobs=tuple(job if j.id == job.id else j for j in state.shop.jobs)
    )


def find_job(state: Snapshot, job_id: str | None, status: str | None = None) -> Job:
    """Resolve explicit targets or a deterministic chaos-button default."""
    job = next(
        (
            j
            for j in state.shop.jobs
            if (j.id == job_id if job_id else status is None or j.status == status)
        ),
        None,
    )
    if job is None:
        raise EventError("No matching job")
    return job


def add_walkin(state: Snapshot, tier: Tier = "urgent") -> str:
    """Create a clearly synthetic stub intake with deterministic unique identity."""
    index = state.shop.state_version + 1
    jid = f"WI-{index:04}"
    while any(j.id == jid for j in state.shop.jobs):
        index += 1
        jid = f"WI-{index:04}"
    now = state.shop.now_tick
    job = Job(
        jid,
        frozenset({"ENGINE"}),
        8,
        tier=tier,
        revenue=300,
        ready_tick=now,
        promised_tick=state.shop.close_tick if tier == "dropoff" else now + 17,
    )
    state.shop = replace(state.shop, jobs=(*state.shop.jobs, job))
    return jid


def apply_tech(state: Snapshot, event: TechAction) -> None:
    """Apply clock and physical actions atomically, preserving started history."""
    advance(state, event.event_tick)
    job = find_job(state, event.job_id)
    now = state.shop.now_tick
    action_tick = event.event_tick if event.event_tick is not None else now
    if event.tech_id and job.locked and job.locked.tech_id != event.tech_id:
        raise EventError("Job belongs to another technician")
    if event.action == "START":
        if job.status == "in_progress":
            return
        if job.status != "pending" or job.oem_backorder:
            raise EventError("Only available pending work can start")
        if state.result is None or state.result.schedule is None:
            raise EventError("No published assignment to start")
        planned = next((a for a in state.result.schedule.assignments if a.job_id == job.id), None)
        if planned is None:
            raise EventError("Job is not scheduled")
        if event.tech_id and planned.tech_id != event.tech_id:
            raise EventError("Job belongs to another technician")
        tech = next(t for t in state.shop.technicians if t.id == planned.tech_id)
        end = action_tick + duration(job, tech)
        if (
            tech.absent
            or action_tick < max(job.ready_tick, tech.shift_start)
            or end > tech.shift_end
        ):
            raise EventError("Technician, readiness or shift prevents start")
        for other in state.shop.jobs:
            a = other.locked
            if a and (a.tech_id == planned.tech_id or a.bay_id == planned.bay_id):
                if other.status == "in_progress" or max(a.start_tick, action_tick) < min(
                    a.end_tick, end
                ):
                    raise EventError("Technician or bay is physically occupied")
        if any(
            (a.tech_id == planned.tech_id or a.bay_id == planned.bay_id)
            and max(a.start_tick, action_tick) < min(a.end_tick, end)
            for a in state.history
        ):
            raise EventError("Start overlaps historical work")
        if any(
            b.bay_id == planned.bay_id and max(b.start_tick, action_tick) < min(b.end_tick, end)
            for b in state.shop.blocks
        ):
            raise EventError("Bay is blocked")
        if any(
            lunch.tech_id == tech.id
            and max(lunch.start_tick, action_tick) < min(lunch.end_tick, end)
            for lunch in state.shop.fixed_lunches
        ):
            raise EventError("Technician is on a fixed break")
        replace_job(
            state,
            replace(
                job,
                status="in_progress",
                locked=Assignment(job.id, planned.tech_id, planned.bay_id, action_tick, end),
            ),
        )
    elif event.action == "COMPLETE":
        if job.status == "completed":
            return
        if job.status != "in_progress" or job.locked is None:
            raise EventError("Only in-progress work can complete")
        end = max(job.locked.start_tick + 1, action_tick)
        replace_job(
            state, replace(job, status="completed", locked=replace(job.locked, end_tick=end))
        )
    else:
        if job.status != "in_progress" or job.locked is None:
            raise EventError("Only in-progress work can overrun")
        delay = 6 if event.action == "ADD_30M_OVERRUN" else (event.delay_minutes + 4) // 5
        replace_job(
            state, replace(job, locked=replace(job.locked, end_tick=job.locked.end_tick + delay))
        )


def apply_chaos(state: Snapshot, event: Chaos) -> None:
    """Apply one of the six documented disruptions with explicit physical effects."""
    advance(state, event.event_tick)
    if event.type == "URGENT_WALK_IN":
        add_walkin(state)
    elif event.type == "IOT_BAY_BLOCK":
        bid = event.bay_id or "B5"
        if not any(b.id == bid for b in state.shop.bays):
            raise EventError("Unknown bay")
        state.shop = replace(
            state.shop,
            blocks=(
                *state.shop.blocks,
                BayBlock(
                    bid, state.shop.now_tick, state.shop.now_tick + (event.delay_minutes + 4) // 5
                ),
            ),
        )
    elif event.type == "TECH_ABSENT":
        tid = event.tech_id or "T6"
        if not any(t.id == tid for t in state.shop.technicians):
            raise EventError("Unknown technician")
        # Locked work is protected; only queued work is redistributed.
        state.shop = replace(
            state.shop,
            technicians=tuple(
                replace(t, absent=True) if t.id == tid else t for t in state.shop.technicians
            ),
        )
    else:
        job = find_job(
            state, event.job_id, "in_progress" if event.type == "JOB_OVERRUN" else "pending"
        )
        if event.type == "JOB_OVERRUN":
            apply_tech(
                state,
                TechAction(action="OVERRUN", job_id=job.id, delay_minutes=event.delay_minutes),
            )
        elif event.type == "NO_SHOW":
            if job.status != "pending":
                raise EventError("Only pending work can be a no-show")
            state.shop = replace(
                state.shop, jobs=tuple(j for j in state.shop.jobs if j.id != job.id)
            )
        else:
            if job.status == "completed":
                raise EventError("Completed work cannot be delayed")
            ready = state.shop.now_tick + (event.delay_minutes + 4) // 5
            if job.locked:
                if state.shop.now_tick > job.locked.start_tick:
                    state.history.append(replace(job.locked, end_tick=state.shop.now_tick))
                if not event.can_move:
                    state.shop = replace(
                        state.shop,
                        blocks=(
                            *state.shop.blocks,
                            BayBlock(job.locked.bay_id, state.shop.now_tick, ready, new=False),
                        ),
                    )
                # STALLED_PARTS is an explicit upstream transition to pending.
                # Retain elapsed labor separately; pending P80 remains conservative.
            replace_job(
                state,
                replace(
                    job,
                    status="pending",
                    locked=None,
                    ready_tick=max(job.ready_tick, ready),
                    oem_backorder=event.oem_backorder or event.delay_minutes >= 1440,
                ),
            )
