"""Sweep-line coloring with pre-colored occupancy calendars for eight fixed bays."""

from bisect import bisect_left
from dataclasses import replace

from .models import Assignment, Shop, movable_bay


def color_bays(
    shop: Shop, assignments: tuple[Assignment, ...], level: int
) -> tuple[Assignment, ...] | None:
    """Color specialists before standard overflow; O(N log N) for fixed bay count.

    Fixed calendars are sorted once. Dynamic intervals are visited in start order,
    so a per-bay last-end suffices within each equipment pass.
    """
    jobs = {j.id: j for j in shop.jobs}
    bays = {b.id: b for b in shop.bays}
    fixed = {bid: [] for bid in bays}
    result: list[Assignment] = []
    todo: list[Assignment] = []
    for b in shop.blocks:
        fixed[b.bay_id].append((b.start_tick, b.end_tick))
    for a in assignments:
        j = jobs[a.job_id]
        if j.status != "pending" and not movable_bay(j, shop, level):
            fixed[a.bay_id].append((a.start_tick, a.end_tick))
            result.append(a)
        else:
            todo.append(a)
    previous = {a.job_id: a.bay_id for a in shop.previous}
    previous.update({j.id: j.locked.bay_id for j in shop.jobs if j.locked})
    for kind in ("EV_CHARGER", "HEAVY_LIFT", "STANDARD"):
        calendars = {}
        for bid, spans in fixed.items():
            merged: list[tuple[int, int]] = []
            for s, e in sorted(spans):
                if merged and s < merged[-1][1]:
                    # Blocks may overlap each other; validation checks jobs separately.
                    merged[-1] = (merged[-1][0], max(e, merged[-1][1]))
                else:
                    merged.append((s, e))
            calendars[bid] = merged
        last_end = {bid: -1 for bid in bays}
        additions: list[Assignment] = []
        for a in sorted(
            (a for a in todo if jobs[a.job_id].bay_type == kind),
            key=lambda a: (a.start_tick, a.job_id),
        ):
            choices = sorted(
                bays, key=lambda bid: (bid != previous.get(a.job_id), bays[bid].kind != kind, bid)
            )
            for bid in choices:
                if kind != "STANDARD" and bays[bid].kind != kind:
                    continue
                spans = calendars[bid]
                idx = bisect_left(spans, (a.end_tick, -1))
                if last_end[bid] > a.start_tick or (idx and spans[idx - 1][1] > a.start_tick):
                    continue
                additions.append(replace(a, bay_id=bid))
                last_end[bid] = a.end_tick
                break
            else:
                return None
        result.extend(additions)
        for a in additions:
            fixed[a.bay_id].append((a.start_tick, a.end_tick))
    return tuple(sorted(result, key=lambda a: a.job_id))
