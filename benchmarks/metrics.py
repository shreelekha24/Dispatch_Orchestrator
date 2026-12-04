"""Independent realized-work audit and explicit benchmark metric denominators."""

from dataclasses import replace
from math import ceil
from statistics import median
from typing import TYPE_CHECKING

from app.solver.models import Schedule, Shop
from app.solver.validator import validate_schedule

if TYPE_CHECKING:
    from .simulation import Simulator


def percentile95(values: list[float]) -> float | None:
    """Nearest-rank P95; empty samples are undefined rather than zero latency."""
    return sorted(values)[ceil(0.95 * len(values)) - 1] if values else None


def ratio(numerator: float, denominator: float) -> float | None:
    """A percentage with an explicit undefined result for an empty population."""
    return 100 * numerator / denominator if denominator else None


def audit_execution(sim: "Simulator") -> list[str]:
    """Validate the realized ledger, including absence and actual-completion accounting."""
    jobs = []
    assignments = []
    for segment in sim.segments:
        a = segment.assignment
        jobs.append(
            replace(
                sim.jobs[segment.ro_id],
                id=a.job_id,
                status="completed",
                locked=a,
                ready_tick=segment.ready_tick,
                oem_backorder=False,
            )
        )
        assignments.append(a)
    # Optional/widened lunches are an allowed recovery policy for every policy;
    # missed lunches are separately reported, never silently treated as taken.
    shop = Shop(
        tuple(jobs),
        sim.scenario.technicians,
        sim.scenario.bays,
        now_tick=sim.scenario.close_tick,
        blocks=tuple(sim.blocks),
        fixed_lunches=tuple(sim.fixed_lunches.values()),
    )
    actual = Schedule(
        tuple(assignments),
        tuple(sim.fixed_lunches.values()),
        (),
        relaxation_level=max(1, sim.level),
    )
    errors = validate_schedule(shop, actual)
    for segment in sim.segments:
        a = segment.assignment
        if a.end_tick > sim.absent_at.get(a.tech_id, sim.scenario.close_tick):
            errors.append(f"work after absence: {a.job_id}")
        if segment.ro_id in sim.cancelled:
            errors.append(f"no-show worked: {segment.ro_id}")
    techs = {t.id: t for t in sim.scenario.technicians}
    for jid, completion in sim.completed.items():
        demand = next(d for d in sim.scenario.demands if d.job.id == jid)
        labor = sum(
            (s.assignment.end_tick - s.assignment.start_tick)
            * 100
            / techs[s.assignment.tech_id].efficiency_percent
            for s in sim.segments
            if s.ro_id == jid
        )
        if labor + 1e-9 < demand.actual_work_ticks:
            errors.append(f"completion before actual work finished: {jid}")
        if completion > sim.scenario.close_tick:
            errors.append(f"completion after close: {jid}")
    return errors


def summarize_day(sim: "Simulator"):
    """Count unfinished and OEM-backed eligible customers as SLA misses; exclude no-shows."""
    from .simulation import DayResult

    demands = {d.job.id: d for d in sim.scenario.demands}
    errors = audit_execution(sim)
    metrics: dict[str, int | float | None] = {
        "completed_ros": len(sim.completed),
        "revenue": sum(demands[jid].job.revenue for jid in sim.completed),
        "offered_ros": len(demands),
        "no_shows": len(sim.cancelled),
        "uncompleted_ros": len(demands) - len(sim.completed) - len(sim.cancelled),
        "hard_violations": len(errors),
        "planning_failures": len(sim.failures),
        "solve_count": len(sim.solve_times),
        "solve_median_ms": median(sim.solve_times) if sim.solve_times else None,
        "solve_p95_ms": percentile95(sim.solve_times),
    }
    for label, tiers in (
        ("waiter", {"waiter"}),
        ("urgent", {"urgent"}),
        ("waiter_urgent", {"waiter", "urgent"}),
    ):
        eligible = [
            d for jid, d in demands.items() if d.job.tier in tiers and jid not in sim.cancelled
        ]
        on_time = sum(
            d.job.id in sim.completed and sim.completed[d.job.id] <= d.job.promised_tick
            for d in eligible
        )
        metrics[f"{label}_eligible"] = len(eligible)
        metrics[f"{label}_on_time"] = on_time
        metrics[f"{label}_sla_pct"] = ratio(on_time, len(eligible))
    tardiness = sum(
        max(0, end - demands[jid].job.promised_tick) * 5 for jid, end in sim.completed.items()
    )
    metrics["total_tardiness_mins"] = tardiness
    metrics["avg_tardiness_mins"] = tardiness / len(sim.completed) if sim.completed else None
    labor = sum(s.assignment.end_tick - s.assignment.start_tick for s in sim.segments)
    available = 0
    for tech in sim.scenario.technicians:
        end = min(tech.shift_end, sim.absent_at.get(tech.id, tech.shift_end))
        lunch = sim.fixed_lunches.get(tech.id)
        lunch_ticks = (
            max(0, min(end, lunch.end_tick) - max(tech.shift_start, lunch.start_tick))
            if lunch
            else 0
        )
        available += max(0, end - tech.shift_start - lunch_ticks)
    metrics["productive_tech_mins"] = labor * 5
    metrics["available_tech_mins"] = available * 5
    metrics["tech_utilization_pct"] = ratio(labor, available)
    metrics["missed_breaks"] = sum(
        t.id not in sim.fixed_lunches and sim.absent_at.get(t.id, t.shift_end) >= t.break_end
        for t in sim.scenario.technicians
    )
    for name in (
        "schedule_churn",
        "guard_blocked_starts",
        "interruptions",
        "overrun_notifications",
        "unfinished_at_close",
        "validated_plans",
        "rejected_plan_violations",
        "static_walkins_admitted",
        "status_GREEDY_FALLBACK",
        "status_EXACT_REPAIR",
    ):
        metrics[name] = sim.counters[name]
    return DayResult(
        sim.scenario.seed,
        sim.policy,
        sim.scenario.fingerprint(),
        metrics,
        sim.solve_times,
        sim.segments,
        list(sim.fixed_lunches.values()),
        sim.events_seen,
        [*sim.failures, *errors],
        sim.completed,
    )
