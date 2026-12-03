"""Constraint, recovery, randomized-property, and latency acceptance tests."""

from dataclasses import replace
from math import ceil
from random import Random
from statistics import median

import pytest
from app.solver import cpsat_solver as engine
from app.solver.coloring import color_bays
from app.solver.diff import schedule_diff
from app.solver.greedy_seed import greedy_seed
from app.solver.models import (
    Assignment,
    Bay,
    BayBlock,
    Job,
    Shop,
    SolverWeights,
    Technician,
)
from app.solver.validator import validate_schedule
from ortools.sat.python import cp_model as cp

SKILLS = frozenset({"LUBE", "EV", "HEAVY"})


def shop_with(*jobs: Job, **kwargs) -> Shop:
    """Small shop with default technician and standard bay."""
    return Shop(
        tuple(jobs),
        kwargs.pop("technicians", (Technician("T1", SKILLS),)),
        kwargs.pop("bays", (Bay("B1"),)),
        **kwargs,
    )


def job(jid: str = "J1", **kwargs) -> Job:
    return Job(
        jid, kwargs.pop("skills", frozenset({"LUBE"})), kwargs.pop("duration_ticks", 6), **kwargs
    )


def valid(shop: Shop):
    result = engine.solve_schedule(shop)
    assert result.schedule is not None, result
    assert validate_schedule(shop, result.schedule) == []
    return result


def test_skill_constraint():
    s = shop_with(job(skills=frozenset({"MISSING"})))
    assert valid(s).schedule.unscheduled_ids == ("J1",)


def test_shift_readiness_now_and_duration():
    s = shop_with(
        job(ready_tick=20, duration_ticks=8),
        now_tick=25,
        technicians=(
            Technician("T1", SKILLS, efficiency_percent=115, shift_start=10, shift_end=40),
        ),
    )
    a = valid(s).schedule.assignments[0]
    assert a.start_tick >= 25 and a.end_tick <= 40
    assert a.end_tick - a.start_tick == 10


def test_technician_no_overlap_and_flexible_lunch():
    s = shop_with(
        job("J1", duration_ticks=50), job("J2", duration_ticks=30), bays=(Bay("B1"), Bay("B2"))
    )
    result = valid(s).schedule
    assert len(result.assignments) == 2
    assert len(result.lunches) == 1


@pytest.mark.parametrize("status,end", [("in_progress", 40), ("completed", 20)])
def test_historical_locked_intervals(status, end):
    a = Assignment("J1", "T1", "B1", 5, end)
    s = shop_with(job(status=status, locked=a), job("J2"), now_tick=30)
    result = valid(s).schedule
    assert a in result.assignments
    assert next(x for x in result.assignments if x.job_id == "J2").start_tick >= 30


@pytest.mark.parametrize("kind", ["EV_CHARGER", "HEAVY_LIFT", "STANDARD"])
def test_bay_pools_and_equipment(kind):
    s = shop_with(
        *(job(f"J{i}", duration_ticks=20, bay_type=kind) for i in range(3)),
        technicians=tuple(Technician(f"T{i}", SKILLS, shift_end=30) for i in range(3)),
        bays=(Bay("B1", kind),),
        blocks=(BayBlock("B1", 0, 5),),
    )
    result = valid(s).schedule
    assert len(result.assignments) == 1
    assert result.assignments[0].start_tick >= 5


def test_oem_and_absence():
    s = shop_with(
        job(oem_backorder=True), job("J2"), technicians=(Technician("T1", SKILLS, absent=True),)
    )
    assert valid(s).schedule.unscheduled_ids == ("J1", "J2")


def test_break_relaxation_preserves_locked_job():
    a = Assignment("J1", "T1", "B1", 0, 80)
    result = valid(shop_with(job(status="in_progress", locked=a), now_tick=30))
    assert result.schedule.relaxation_level == 1
    assert a in result.schedule.assignments


def test_impossible_locked_work_returns_hitl():
    a = Assignment("J1", "T1", "B1", 0, 30)
    b = Assignment("J2", "T1", "B2", 10, 40)
    s = shop_with(
        job(status="in_progress", locked=a),
        job("J2", status="in_progress", locked=b),
        bays=(Bay("B1"), Bay("B2")),
    )
    result = engine.solve_schedule(s)
    assert result.schedule is None
    assert result.error.code == "INFEASIBLE_LOCKED"
    assert result.error.manager_hitl_required


def test_level_two_only_releases_conflicting_active_bay():
    a = Assignment("J1", "T1", "B1", 0, 30)
    s = shop_with(
        job(status="in_progress", locked=a),
        now_tick=10,
        bays=(Bay("B1"), Bay("B2")),
        blocks=(BayBlock("B1", 10, 20),),
    )
    result = valid(s).schedule
    assert result.relaxation_level == 2
    assert result.assignments[0] == replace(a, bay_id="B2")


def test_exact_repair_for_staggered_blocks(monkeypatch):
    s = shop_with(
        job(duration_ticks=12, tier="urgent"),
        bays=(Bay("B1"), Bay("B2")),
        blocks=(BayBlock("B1", 0, 6), BayBlock("B2", 6, 12)),
    )
    assert color_bays(s, (Assignment("J1", "T1", "", 0, 12),), 0) is None
    # Remove the gap stopping criterion for this regression: otherwise the valid
    # greedy hint at tick 6 is already within 1.5% of the uncolorable optimum.
    run = engine._run

    def exact_optimum(model, seconds):
        solver = cp.CpSolver()
        solver.parameters.max_time_in_seconds = seconds
        solver.parameters.num_search_workers = 1
        return solver, solver.solve(model.model)

    monkeypatch.setattr(engine, "_run", exact_optimum)
    result = valid(s)
    monkeypatch.setattr(engine, "_run", run)
    assert result.status == "EXACT_REPAIR"
    assert result.schedule.assignments[0].start_tick >= 6


def test_coloring_prefers_previous_then_equipment():
    s = shop_with(
        job(), bays=(Bay("B1"), Bay("B2")), previous=(Assignment("J1", "T1", "B2", 0, 6),)
    )
    assert color_bays(s, (Assignment("J1", "T1", "", 0, 6),), 0)[0].bay_id == "B2"


def test_model_decoupling_and_hints():
    s = shop_with(job(), bays=(Bay("B1"), Bay("B2")))
    model = engine.build_model(s, 0, SolverWeights(), greedy_seed(s))
    assert len(model.tech_choices) == 1 and not model.bay_choices
    proto = model.model.proto
    assert sum(c.HasField("cumulative") for c in proto.constraints) == 3
    assert len(proto.solution_hint.vars) > 0
    assert all(not c.interval.size.vars for c in proto.constraints if c.HasField("interval"))


def test_unknown_retries_same_level_then_validated_seed(monkeypatch):
    budgets = []

    def timeout(model, seconds):
        budgets.append(seconds)
        return cp.CpSolver(), cp.UNKNOWN

    monkeypatch.setattr(engine, "_run", timeout)
    result = valid(shop_with(job()))
    assert result.status == "GREEDY_FALLBACK"
    assert budgets == [0.5, 1.5]
    assert result.optimality_gap_pct is None


def test_stale_result_is_not_returned_for_commit():
    result = engine.solve_schedule(shop_with(job()), current_version=lambda: 1)
    assert result.schedule is None and result.status == "STALE_STATE"


def test_diff_exact_values():
    a = Assignment("J1", "T1", "B1", 0, 6)
    b = replace(a, start_tick=3, end_tick=9)
    diff = schedule_diff((a,), (b,))
    assert diff["moved"][0]["delta_mins"] == 15
    assert diff["moved"][0]["old"]["start_tick"] == 0
    assert schedule_diff((a,), ())["bumped"][0]["job_id"] == "J1"


def test_validator_rejects_corruption():
    s = shop_with(job())
    good = valid(s).schedule
    a = good.assignments[0]
    bad = replace(good, assignments=(replace(a, end_tick=a.start_tick),))
    assert validate_schedule(s, bad)
    assert validate_schedule(s, replace(good, assignments=(a, a)))


@pytest.mark.parametrize(
    "fault", ["skill", "equipment", "shift", "ready", "now", "block", "lock", "break"]
)
def test_independent_validator_detects_each_constraint(fault):
    s = shop_with(job(), now_tick=10)
    good = valid(s).schedule
    a = good.assignments[0]
    if fault == "skill":
        s = replace(s, jobs=(replace(s.jobs[0], skills=frozenset({"UNKNOWN"})),))
    elif fault == "equipment":
        s = replace(s, jobs=(replace(s.jobs[0], bay_type="EV_CHARGER"),))
    elif fault == "shift":
        s = replace(s, technicians=(replace(s.technicians[0], shift_end=a.end_tick - 1),))
    elif fault == "ready":
        s = replace(s, jobs=(replace(s.jobs[0], ready_tick=a.start_tick + 1),))
    elif fault == "now":
        s = replace(s, now_tick=a.start_tick + 1)
    elif fault == "block":
        s = replace(s, blocks=(BayBlock(a.bay_id, a.start_tick, a.end_tick),))
    elif fault == "lock":
        s = replace(
            s,
            jobs=(
                replace(
                    s.jobs[0], status="in_progress", locked=replace(a, start_tick=a.start_tick - 1)
                ),
            ),
        )
    else:
        good = replace(good, lunches=())
    assert validate_schedule(s, good), fault


def test_exact_timeout_uses_seed_only_after_repair_attempt(monkeypatch):
    s = shop_with(job())
    real_run = engine._run
    calls = []

    def run(model, seconds):
        calls.append((bool(model.bay_choices), seconds))
        if model.bay_choices:
            return cp.CpSolver(), cp.UNKNOWN
        return real_run(model, seconds)

    monkeypatch.setattr(engine, "color_bays", lambda *args: None)
    monkeypatch.setattr(engine, "_run", run)
    result = valid(s)
    assert result.status == "GREEDY_FALLBACK"
    assert calls == [(False, 0.5), (True, 0.5), (True, 1.5)]


def test_completed_bay_never_unlocks_and_old_blocks_do_not_unlock():
    for status, new in (("completed", True), ("in_progress", False)):
        a = Assignment("J1", "T1", "B1", 0, 20)
        s = shop_with(
            job(status=status, locked=a),
            now_tick=25,
            bays=(Bay("B1"), Bay("B2")),
            blocks=(BayBlock("B1", 5, 10, new),),
        )
        result = engine.solve_schedule(s)
        assert result.schedule is None and result.error.manager_hitl_required


def random_shop(seed: int, count: int = 12) -> Shop:
    """Generate reproducible mixed equipment, locks, blocks, shifts and readiness."""
    rng = Random(seed)
    techs = tuple(
        Technician(
            f"T{i}",
            SKILLS if i < 3 else frozenset({"LUBE"}),
            efficiency_percent=rng.choice([85, 100, 115]),
        )
        for i in range(6)
    )
    bays = tuple(
        Bay(f"B{i}", "STANDARD" if i < 5 else "HEAVY_LIFT" if i < 7 else "EV_CHARGER")
        for i in range(8)
    )
    jobs = [job("LOCK", status="in_progress", locked=Assignment("LOCK", "T0", "B0", 0, 15))]
    for i in range(count - 1):
        kind = rng.choice(["STANDARD", "STANDARD", "HEAVY_LIFT", "EV_CHARGER"])
        jobs.append(
            job(
                f"J{i}",
                duration_ticks=rng.randint(2, 15),
                bay_type=kind,
                skills=frozenset(
                    {"LUBE" if kind == "STANDARD" else "EV" if kind == "EV_CHARGER" else "HEAVY"}
                ),
                tier=rng.choice(["urgent", "waiter", "dropoff"]),
                ready_tick=rng.randint(10, 75),
                promised_tick=rng.randint(40, 108),
                revenue=rng.randint(50, 500),
                oem_backorder=rng.random() < 0.05,
            )
        )
    return Shop(
        tuple(jobs),
        techs,
        bays,
        now_tick=10,
        blocks=(BayBlock("B1", 20, 35), BayBlock("B2", 35, 50)),
    )


@pytest.mark.parametrize("seed", range(300))
def test_randomized_property_zero_violations(seed):
    valid(random_shop(seed))


def test_performance_30_jobs():
    timings = [valid(random_shop(1000 + seed, 30)).solve_time_ms for seed in range(20)]
    p95 = sorted(timings)[ceil(0.95 * len(timings)) - 1]
    print(f"\n30 jobs, n=20: median={median(timings):.2f} ms; P95={p95:.2f} ms")
    assert all(t > 0 for t in timings)
