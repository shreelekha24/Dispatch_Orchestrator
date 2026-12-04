"""Deterministic first-fit seed; every returned schedule passes independent checks."""

from .models import (
    DEFAULT_WEIGHTS,
    Assignment,
    Lunch,
    Schedule,
    Shop,
    SolverWeights,
    duration,
    movable_bay,
)
from .validator import validate_schedule


def greedy_seed(
    shop: Shop, level: int = 0, weights: SolverWeights = DEFAULT_WEIGHTS
) -> Schedule | None:
    """Reserve locked work and lunches before inserting pending work by tier/value."""
    assignments: list[Assignment] = []
    lunches: list[Lunch] = []
    bays = {b.id: b for b in shop.bays}

    def bay_free(bid: str, start: int, end: int) -> bool:
        return not any(
            b.bay_id == bid and b.start_tick < end and start < b.end_tick
            for b in (*shop.blocks, *assignments)
        )

    for j in sorted(shop.jobs, key=lambda j: (movable_bay(j, shop, level), j.id)):
        if j.status == "pending":
            continue
        a = j.locked
        if a is None:
            return None
        choices = [a.bay_id] if not movable_bay(j, shop, level) else sorted(bays)
        bid = next(
            (
                b
                for b in choices
                if b in bays
                and (j.bay_type == "STANDARD" or bays[b].kind == j.bay_type)
                and bay_free(b, a.start_tick, a.end_tick)
            ),
            None,
        )
        if bid is None:
            return None
        assignments.append(Assignment(j.id, a.tech_id, bid, a.start_tick, a.end_tick))
    for t in shop.technicians:
        fixed = next((lunch for lunch in shop.fixed_lunches if lunch.tech_id == t.id), None)
        if fixed is not None:
            lunches.append(fixed)
            continue
        if t.absent:
            continue
        lo, hi = (t.break_start, t.break_end) if level == 0 else (36, 90)
        for start in range(
            max(lo, t.shift_start, shop.now_tick), min(hi, t.shift_end) - t.break_duration + 1
        ):
            end = start + t.break_duration
            if not any(
                a.tech_id == t.id and a.start_tick < end and start < a.end_tick for a in assignments
            ):
                lunches.append(Lunch(t.id, start, end))
                break
        else:
            if level == 0:
                return None
    previous = {a.job_id: a for a in shop.previous}
    pending = sorted(
        (j for j in shop.jobs if j.status == "pending"),
        key=lambda j: (-weights.priority.for_tier(j.tier), -j.revenue, j.promised_tick, j.id),
    )
    for j in pending:
        if j.oem_backorder:
            continue
        options: list[tuple[int, str, str, int]] = []
        for t in shop.technicians:
            if t.absent or not j.skills <= t.skills:
                continue
            length = duration(j, t)
            for start in range(
                max(shop.now_tick, j.ready_tick, t.shift_start), t.shift_end - length + 1
            ):
                end = start + length
                if any(
                    a.tech_id == t.id and a.start_tick < end and start < a.end_tick
                    for a in (*assignments, *lunches)
                ):
                    continue
                ordered = sorted(
                    shop.bays,
                    key=lambda b: (
                        b.id != getattr(previous.get(j.id), "bay_id", None),
                        b.kind != j.bay_type,
                        b.id,
                    ),
                )
                bid = next(
                    (
                        b.id
                        for b in ordered
                        if (j.bay_type == "STANDARD" or j.bay_type == b.kind)
                        and bay_free(b.id, start, end)
                    ),
                    None,
                )
                if bid is not None:
                    options.append((start, t.id, bid, end))
                    break
        if options:
            start, tid, bid, end = min(options)
            assignments.append(Assignment(j.id, tid, bid, start, end))
    scheduled = {a.job_id for a in assignments}
    result = Schedule(
        tuple(sorted(assignments, key=lambda a: a.job_id)),
        tuple(lunches),
        tuple(sorted(j.id for j in shop.jobs if j.id not in scheduled)),
        level,
        shop.state_version,
    )
    return None if validate_schedule(shop, result) else result
