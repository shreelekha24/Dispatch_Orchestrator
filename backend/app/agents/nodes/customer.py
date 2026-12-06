"""Search real same-day gaps; the independent validator certifies each offer."""

from dataclasses import asdict, replace

from ...solver.models import Assignment, Schedule, Shop, duration
from ...solver.validator import validate_schedule


def alternatives(
    shop: Shop, schedule: Schedule, job_id: str, exclude_current: bool = False
) -> dict:
    """Return at most two distinct, individually feasible choices, never reservations."""
    job = next(j for j in shop.jobs if j.id == job_id)
    options = []
    remaining = tuple(a for a in schedule.assignments if a.job_id != job_id)
    current = next((a for a in schedule.assignments if a.job_id == job_id), None)
    if job.status == "pending" and not job.oem_backorder:
        for start in range(max(shop.now_tick, job.ready_tick), min(108, shop.close_tick)):
            for tech in sorted(shop.technicians, key=lambda t: t.id):
                if tech.absent or not job.skills <= tech.skills:
                    continue
                end = start + duration(job, tech)
                if (
                    exclude_current
                    and current
                    and (start, end) == (current.start_tick, current.end_tick)
                ):
                    continue
                if end > min(108, shop.close_tick, tech.shift_end):
                    continue
                for bay in sorted(shop.bays, key=lambda b: b.id):
                    if job.bay_type != "STANDARD" and job.bay_type != bay.kind:
                        continue
                    proposed = Assignment(job_id, tech.id, bay.id, start, end)
                    trial = replace(
                        schedule,
                        assignments=(*remaining, proposed),
                        unscheduled_ids=tuple(
                            j.id
                            for j in shop.jobs
                            if j.id not in {a.job_id for a in (*remaining, proposed)}
                        ),
                    )
                    if not validate_schedule(shop, trial):
                        options.append({"option": len(options) + 1, **asdict(proposed)})
                        break
                else:
                    continue
                break
            if len(options) == 2:
                break
    notice = (
        None
        if len(options) == 2
        else {
            "code": "INSUFFICIENT_SAME_DAY_SLOTS",
            "manager_follow_up": True,
            "next_day_queue_available": True,
            "multi_day_schedule_created": False,
        }
    )
    return {
        "job_id": job_id,
        "state_version": shop.state_version,
        "slots": options,
        "notice": notice,
        "next_day_option": "next_day",
    }
