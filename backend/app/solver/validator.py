"""Independent checks: imports data contracts only, never model/greedy helpers."""

from collections import Counter

from .models import Schedule, Shop


def validate_schedule(shop: Shop, schedule: Schedule) -> list[str]:
    """Return all hard violations; intervals are half-open [start, end)."""
    errors: list[str] = []
    jobs = {j.id: j for j in shop.jobs}
    techs = {t.id: t for t in shop.technicians}
    bays = {b.id: b for b in shop.bays}
    assignments = {a.job_id: a for a in schedule.assignments}
    counts = Counter(a.job_id for a in schedule.assignments)
    for jid, count in counts.items():
        if count != 1:
            errors.append(f"duplicate assignment: {jid}")
    if schedule.state_version != shop.state_version:
        errors.append("stale state_version")
    if schedule.relaxation_level not in range(4):
        errors.append("invalid relaxation level")
    expected_missing = set(jobs) - set(assignments)
    if set(schedule.unscheduled_ids) != expected_missing:
        errors.append("unscheduled partition mismatch")
    if len(set(schedule.unscheduled_ids)) != len(schedule.unscheduled_ids):
        errors.append("duplicate unscheduled id")
    for job in shop.jobs:
        a = assignments.get(job.id)
        if job.status in ("in_progress", "completed"):
            old = job.locked
            if a is None or old is None:
                errors.append(f"missing locked job: {job.id}")
                continue
            if (a.tech_id, a.start_tick, a.end_tick) != (old.tech_id, old.start_tick, old.end_tick):
                errors.append(f"locked interval changed: {job.id}")
            can_move = (
                schedule.relaxation_level >= 2
                and job.status == "in_progress"
                and any(
                    b.new
                    and b.bay_id == old.bay_id
                    and b.start_tick < old.end_tick
                    and old.start_tick < b.end_tick
                    for b in shop.blocks
                )
            )
            if a.bay_id != old.bay_id and not can_move:
                errors.append(f"locked bay changed: {job.id}")
    for a in schedule.assignments:
        if a.job_id not in jobs or a.tech_id not in techs or a.bay_id not in bays:
            errors.append(f"unknown resource: {a.job_id}")
            continue
        j, t, b = jobs[a.job_id], techs[a.tech_id], bays[a.bay_id]
        if not j.skills <= t.skills:
            errors.append(f"skill: {j.id}")
        if j.bay_type != "STANDARD" and j.bay_type != b.kind:
            errors.append(f"equipment: {j.id}")
        if a.start_tick < t.shift_start or a.end_tick > t.shift_end:
            errors.append(f"shift: {j.id}")
        if a.start_tick < j.ready_tick:
            errors.append(f"readiness: {j.id}")
        if a.start_tick < 0 or a.end_tick <= a.start_tick:
            errors.append(f"invalid interval: {j.id}")
        if j.status == "pending":
            if a.start_tick < shop.now_tick:
                errors.append(f"past pending start: {j.id}")
            if t.absent or j.oem_backorder:
                errors.append(f"unavailable: {j.id}")
            expected = (j.duration_ticks * t.efficiency_percent + 99) // 100
            if a.end_tick - a.start_tick != expected:
                errors.append(f"duration: {j.id}")
        if j.status == "completed" and a.end_tick > shop.now_tick:
            errors.append(f"future completed job: {j.id}")
        for block in shop.blocks:
            if block.bay_id == a.bay_id and max(block.start_tick, a.start_tick) < min(
                block.end_tick, a.end_tick
            ):
                errors.append(f"bay block: {j.id}")
    for i, a in enumerate(schedule.assignments):
        for b in schedule.assignments[i + 1 :]:
            if max(a.start_tick, b.start_tick) < min(a.end_tick, b.end_tick):
                if a.tech_id == b.tech_id:
                    errors.append(f"technician overlap: {a.job_id}/{b.job_id}")
                if a.bay_id == b.bay_id:
                    errors.append(f"bay overlap: {a.job_id}/{b.job_id}")
    lunches = Counter(x.tech_id for x in schedule.lunches)
    for fixed in shop.fixed_lunches:
        if fixed not in schedule.lunches:
            errors.append(f"fixed lunch changed: {fixed.tech_id}")
    for t in shop.technicians:
        if lunches[t.id] > 1 or (
            not t.absent and schedule.relaxation_level == 0 and lunches[t.id] != 1
        ):
            errors.append(f"break count: {t.id}")
    for lunch in schedule.lunches:
        if lunch.tech_id not in techs:
            errors.append("unknown lunch technician")
            continue
        t = techs[lunch.tech_id]
        if lunch not in shop.fixed_lunches and lunch.start_tick < shop.now_tick:
            errors.append(f"past unstarted lunch: {t.id}")
        lo, hi = (t.break_start, t.break_end) if schedule.relaxation_level == 0 else (36, 90)
        if (
            lunch.end_tick - lunch.start_tick != t.break_duration
            or lunch.start_tick < max(lo, t.shift_start)
            or lunch.end_tick > min(hi, t.shift_end)
        ):
            errors.append(f"break window/duration: {t.id}")
        for a in schedule.assignments:
            if a.tech_id == t.id and max(a.start_tick, lunch.start_tick) < min(
                a.end_tick, lunch.end_tick
            ):
                errors.append(f"break overlap: {a.job_id}")
    return errors
