"""Paired-input, physical-execution, metric, and export regression tests."""

import csv
import json
from dataclasses import replace
from fractions import Fraction

import pytest
from app.solver.cpsat_solver import solve_schedule
from app.solver.models import Assignment, Bay, Job, Lunch, Shop, Technician
from app.solver.validator import validate_schedule

from benchmarks.metrics import audit_execution, percentile95
from benchmarks.run_benchmark import aggregate, print_table, write_outputs
from benchmarks.scenarios import Demand, Event, Scenario, generate_day
from benchmarks.simulation import POLICIES, Active, Segment, Simulator, simulate_day


def small_day(demands: tuple[Demand, ...], events: tuple[Event, ...] = ()) -> Scenario:
    """One bay and technician make guard regressions unambiguous."""
    return Scenario(1001, demands, events, (Technician("T1", frozenset({"LUBE"})),), (Bay("B1"),))


def demand(jid: str, predicted: int = 6, actual: int = 6, **kwargs) -> Demand:
    """A known prebooked repair with independently specified realized labor."""
    return Demand(
        Job(jid, frozenset({"LUBE"}), predicted, revenue=100, **kwargs),
        kwargs.get("ready_tick", 0),
        False,
        actual,
    )


def test_generate_paired_inputs_and_distributions():
    fingerprints = set()
    for seed in range(1001, 1101):
        day = generate_day(seed)
        assert day == generate_day(seed)
        assert 20 <= sum(not d.walk_in for d in day.demands) <= 24
        assert 2 <= sum(d.walk_in for d in day.demands) <= 4
        assert all(d.actual_work_ticks > 0 for d in day.demands)
        assert len(day.technicians) == 6 and len(day.bays) == 8
        assert all(12 <= e.value <= 24 for e in day.events if e.kind == "PARTS_DELAY")
        assert all(e.value == 12 for e in day.events if e.kind == "IOT_BAY_BLOCK")
        fingerprints.add(day.fingerprint())
    assert len(fingerprints) == 100


def test_future_events_and_latent_duration_do_not_leak():
    day = small_day((demand("A"),), (Event(30, "PARTS_DELAY", "A", 24),))
    alternative = replace(
        day,
        demands=(replace(day.demands[0], actual_work_ticks=100),),
        events=(Event(50, "TECH_ABSENT", "T1"),),
    )
    assert Simulator(day, "cpsat").snapshot(0) == Simulator(alternative, "cpsat").snapshot(0)


@pytest.mark.parametrize("policy", POLICIES)
def test_overrun_guard_prevents_overlapping_starts(policy):
    result = simulate_day(small_day((demand("A", 6, 15), demand("B", 6, 6))), policy)
    assert result.metrics["hard_violations"] == 0
    assert result.metrics["completed_ros"] == 2
    a = next(s.assignment for s in result.segments if s.ro_id == "A")
    b = next(s.assignment for s in result.segments if s.ro_id == "B")
    assert a.end_tick <= b.start_tick or b.end_tick <= a.start_tick
    assert a.end_tick - a.start_tick == 15
    assert result.metrics["overrun_notifications"] > 0


def test_guard_checks_technician_and_bay_independently():
    day = small_day((demand("A"), demand("B")))
    day = replace(
        day,
        technicians=(*day.technicians, Technician("T2", frozenset({"LUBE"}))),
        bays=(Bay("B1"), Bay("B2")),
    )
    sim = Simulator(day, "static")
    occupied = Assignment("A@0", "T1", "B1", 0, 20)
    sim.active["A"] = Active(Segment("A", occupied, 0), 20)
    assert not sim._can_start("B", Assignment("B", "T1", "B1", 6, 12), 6, 12)
    assert not sim._can_start("B", Assignment("B", "T2", "B1", 6, 12), 6, 12)
    assert not sim._can_start("B", Assignment("B", "T1", "B2", 6, 12), 6, 12)
    assert sim._can_start("B", Assignment("B", "T2", "B2", 6, 12), 6, 12)


def test_required_numeric_metrics_cannot_silently_become_zero():
    result = simulate_day(small_day((demand("A"),)), "static")
    result.metrics["completed_ros"] = None
    with pytest.raises(ValueError, match="completed_ros"):
        result.number("completed_ros")


@pytest.mark.parametrize("policy", POLICIES)
def test_no_show_and_oem_are_not_completed(policy):
    day = small_day(
        (demand("A", tier="waiter"), demand("B", tier="urgent")),
        (Event(0, "NO_SHOW", "A"), Event(0, "OEM_BACKORDER", "B", 288)),
    )
    result = simulate_day(day, policy)
    assert result.metrics["completed_ros"] == 0
    assert result.metrics["revenue"] == 0
    assert result.metrics["waiter_eligible"] == 0
    assert result.metrics["urgent_eligible"] == 1
    assert result.metrics["urgent_sla_pct"] == 0
    assert result.metrics["avg_tardiness_mins"] is None


@pytest.mark.parametrize("policy", POLICIES)
def test_parts_readiness_and_same_event_log(policy):
    day = small_day((demand("A"),), (Event(0, "PARTS_DELAY", "A", 18),))
    result = simulate_day(day, policy)
    assert result.event_log == list(day.events)
    assert result.segments[0].assignment.start_tick >= 18
    assert result.scenario_hash == day.fingerprint()


@pytest.mark.parametrize("policy", POLICIES)
@pytest.mark.parametrize("kind,target", [("IOT_BAY_BLOCK", "B1"), ("TECH_ABSENT", "T1")])
def test_external_interruptions_do_not_erase_work_or_count_partial_revenue(policy, kind, target):
    day = small_day((demand("A", 20, 20),), (Event(5, kind, target, 12),))
    result = simulate_day(day, policy)
    assert result.metrics["hard_violations"] == 0
    assert result.metrics["interruptions"] == 1
    assert result.segments[0].assignment.end_tick == 5
    if kind == "TECH_ABSENT":
        assert result.metrics["completed_ros"] == 0 and result.metrics["revenue"] == 0
        assert result.metrics["productive_tech_mins"] == 25
    else:
        assert result.metrics["completed_ros"] == 1
        assert result.metrics["revenue"] == 100
        assert sum(s.assignment.end_tick - s.assignment.start_tick for s in result.segments) == 20
        assert result.segments[1].assignment.start_tick >= 17


@pytest.mark.parametrize("policy", POLICIES)
def test_close_does_not_turn_partial_work_into_a_completion(policy):
    day = small_day((demand("A", 6, 30, ready_tick=100),))
    result = simulate_day(day, policy)
    assert result.metrics["completed_ros"] == 0
    assert result.metrics["revenue"] == 0
    assert result.metrics["unfinished_at_close"] == 1
    assert result.metrics["productive_tech_mins"] == 40
    assert result.metrics["hard_violations"] == 0


def test_fixed_lunches_survive_resolve_and_no_breaks_in_the_past():
    tech = Technician("T1", frozenset({"LUBE"}))
    lunch = Lunch("T1", 45, 54)
    shop = Shop((demand("A").job,), (tech,), (Bay("B1"),), now_tick=60, fixed_lunches=(lunch,))
    result = solve_schedule(shop)
    assert result.schedule and result.schedule.lunches == (lunch,)
    assert validate_schedule(shop, replace(result.schedule, lunches=()))
    no_history = replace(shop, now_tick=80, fixed_lunches=())
    result = solve_schedule(no_history)
    assert result.schedule
    assert all(lunch.start_tick >= 80 for lunch in result.schedule.lunches)


def test_independent_execution_audit_detects_bad_ledger():
    sim = Simulator(small_day((demand("A"), demand("B"))), "static")
    sim.segments = [
        Segment("A", Assignment("A@0", "T1", "B1", 0, 6), 0),
        Segment("B", Assignment("B@1", "T1", "B1", 3, 9), 0),
    ]
    assert any("overlap" in error for error in audit_execution(sim))
    sim.remaining_work["A"] = Fraction(0)
    sim.completed["A"] = 1
    sim.segments = [Segment("A", Assignment("A@0", "T1", "B1", 0, 1), 0)]
    assert any("actual work" in error for error in audit_execution(sim))


def test_static_walkin_uses_open_gap_without_rewriting_bookings():
    walkin = replace(demand("WK", ready_tick=12, tier="urgent"), walk_in=True)
    day = small_day((demand("A"), walkin), (Event(12, "WALK_IN", "WK"),))
    result = simulate_day(day, "static")
    assert result.metrics["completed_ros"] == 2
    assert result.metrics["schedule_churn"] == 0
    assert result.metrics["static_walkins_admitted"] == 1


def test_exports_reconcile_and_table_is_printed(tmp_path, capsys):
    day = small_day((demand("A", tier="waiter", promised_tick=4),))
    results = [simulate_day(day, policy) for policy in POLICIES]
    summary = write_outputs(results, tmp_path, 1, 1.0)
    loaded = json.loads((tmp_path / "summary.json").read_text())
    rows = list(csv.DictReader((tmp_path / "results.csv").open(newline="")))
    assert len(rows) == 3
    assert loaded["policies"] == aggregate(results)
    assert all(float(row["completed_ros"]) == 1 for row in rows)
    assert all(float(row["avg_tardiness_mins"]) == 10 for row in rows)
    assert all(float(row["waiter_sla_pct"]) == 0 for row in rows)
    assert len({row["scenario_sha256"] for row in rows}) == 1
    print_table(summary)
    assert "Hard violations" in capsys.readouterr().out
    assert percentile95([1, 2, 3, 4, 100]) == 100


def test_policy_pairing_uses_same_full_disruption_stream():
    day = small_day(
        (demand("A"), demand("B")),
        (
            Event(0, "PARTS_DELAY", "A", 12),
            Event(20, "IOT_BAY_BLOCK", "B1", 12),
            Event(80, "TECH_ABSENT", "T1"),
        ),
    )
    results = [simulate_day(day, policy) for policy in POLICIES]
    assert all(r.event_log == list(day.events) for r in results)
    assert len({r.scenario_hash for r in results}) == 1
