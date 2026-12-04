"""Run 100 paired days, print real results, and export JSON plus per-day CSV."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import platform
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import asdict
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from statistics import mean, median
from time import perf_counter

# Support both `python benchmarks/run_benchmark.py` and module execution.
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "backend"))

from app.solver.models import DEFAULT_WEIGHTS  # noqa: E402

from benchmarks.metrics import percentile95, ratio  # noqa: E402
from benchmarks.scenarios import generate_day  # noqa: E402
from benchmarks.simulation import POLICIES, DayResult, simulate_day  # noqa: E402


def paired_day(seed: int) -> list[DayResult]:
    """Generate once, reuse unchanged; rotate policy order to reduce ordering bias."""
    scenario = generate_day(seed)
    offset = seed % len(POLICIES)
    order = (*POLICIES[offset:], *POLICIES[:offset])
    results = [simulate_day(scenario, policy) for policy in order]
    assert len({result.scenario_hash for result in results}) == 1
    assert all(result.event_log == results[0].event_log for result in results)
    return results


def aggregate(results: list[DayResult]) -> dict:
    """Pool SLA counts, realized work and solver samples; average daily totals."""
    summary = {}
    for policy in POLICIES:
        rows = [r for r in results if r.policy == policy]
        times = [t for row in rows for t in row.solve_times_ms]
        metrics = {
            "days": len(rows),
            "completed_ros_per_day": mean(r.number("completed_ros") for r in rows),
            "daily_revenue": mean(r.number("revenue") for r in rows),
            "schedule_churn_per_day": mean(r.number("schedule_churn") for r in rows),
            "hard_violations": sum(r.number("hard_violations") for r in rows),
            "planning_failures": sum(r.number("planning_failures") for r in rows),
            "rejected_plan_violations": sum(r.number("rejected_plan_violations") for r in rows),
            "missed_breaks": sum(r.number("missed_breaks") for r in rows),
            "interruptions": sum(r.number("interruptions") for r in rows),
            "guard_blocked_starts": sum(r.number("guard_blocked_starts") for r in rows),
            "solve_count": len(times),
            "solve_median_ms": median(times) if times else None,
            "solve_p95_ms": percentile95(times),
            "greedy_fallbacks": sum(r.number("status_GREEDY_FALLBACK") for r in rows),
            "exact_repairs": sum(r.number("status_EXACT_REPAIR") for r in rows),
        }
        for label in ("waiter", "urgent", "waiter_urgent"):
            metrics[f"{label}_sla_pct"] = ratio(
                sum(r.number(f"{label}_on_time") for r in rows),
                sum(r.number(f"{label}_eligible") for r in rows),
            )
        count = sum(r.number("completed_ros") for r in rows)
        metrics["avg_tardiness_mins"] = (
            sum(r.number("total_tardiness_mins") for r in rows) / count if count else None
        )
        metrics["tech_utilization_pct"] = ratio(
            sum(r.number("productive_tech_mins") for r in rows),
            sum(r.number("available_tech_mins") for r in rows),
        )
        summary[policy] = metrics
    return summary


def write_outputs(results: list[DayResult], output: Path, workers: int, elapsed: float) -> dict:
    """Write reproducibility metadata and real observations, never historical targets."""
    output.mkdir(parents=True, exist_ok=True)
    results.sort(key=lambda r: (r.seed, POLICIES.index(r.policy)))
    policies = aggregate(results)
    files = [*Path(__file__).parent.glob("*.py"), *(ROOT / "backend/app/solver").glob("*.py")]
    checksums = {
        str(p.relative_to(ROOT)).replace("\\", "/"): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(files)
    }
    summary = {
        "schema_version": 1,
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "seeds": sorted({r.seed for r in results}),
        "policies": policies,
        "acceptance": {
            "cpsat_zero_hard_violations": policies["cpsat"]["hard_violations"] == 0,
            "cpsat_completed_at_least_greedy": policies["cpsat"]["completed_ros_per_day"]
            >= policies["greedy"]["completed_ros_per_day"],
            "cpsat_revenue_at_least_greedy": policies["cpsat"]["daily_revenue"]
            >= policies["greedy"]["daily_revenue"],
        },
        "configuration": {
            "tick_minutes": 5,
            "close_tick": 108,
            "prebooked_range": [20, 24],
            "walkin_range": [2, 4],
            "no_show_probability_prebooked": 0.12,
            "parts_delay_probability": 0.20,
            "sister_store_share": 0.75,
            "sister_store_delay_ticks": [12, 24],
            "oem_delay_ticks": 288,
            "iot_daily_probability": 0.25,
            "iot_duration_ticks": 12,
            "absence_daily_probability": 0.15,
            "lognormal_sigma": 0.25,
            "lognormal_mu": -0.8416212336 * 0.25,
            "solver_weights": asdict(DEFAULT_WEIGHTS),
            "cp_sat_attempt_seconds": 0.5,
            "relative_gap_limit": 0.015,
            "day_workers": workers,
            "solver_workers_per_day": 1,
        },
        "environment": {
            "python": platform.python_version(),
            "ortools": version("ortools"),
            "platform": platform.platform(),
            "logical_cpus": os.cpu_count(),
        },
        "wall_time_seconds": elapsed,
        "source_sha256": checksums,
        "scenario_sha256": {str(r.seed): r.scenario_hash for r in results},
        "solve_samples_ms": {
            p: [t for r in results if r.policy == p for t in r.solve_times_ms] for p in POLICIES
        },
        "failures": [
            {"seed": r.seed, "policy": r.policy, "messages": r.failures}
            for r in results
            if r.failures
        ],
        "metric_notes": {
            "sla": (
                "Pooled on-time / all showing customers in tier; "
                "deferred/OEM/unfinished are misses."
            ),
            "tardiness": (
                "Pooled minutes late among completed ROs only; subject to survivorship bias."
            ),
            "utilization": (
                "Realized labor / present shift time excluding actually taken lunches; "
                "includes partial ROs."
            ),
            "churn": (
                "Published pending start shifts >=15 min or technician changes; "
                "execution delays excluded."
            ),
            "latency": (
                "Pooled whole planner calls, including seed/repair/validation; "
                "static mostly initial planning."
            ),
            "violations": (
                "Independent realized-ledger audit; "
                "rejected plans and planning failures reported separately."
            ),
            "reproducibility": (
                "Inputs fixed by seed and hash; "
                "wall-clock-limited solver outcomes and timings can vary."
            ),
        },
    }
    csv_path = output / "results.csv"
    fields = ["seed", "policy", "scenario_sha256", *results[0].metrics]
    with csv_path.with_suffix(".csv.tmp").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for row in results:
            writer.writerow(
                {
                    "seed": row.seed,
                    "policy": row.policy,
                    "scenario_sha256": row.scenario_hash,
                    **row.metrics,
                }
            )
    csv_path.with_suffix(".csv.tmp").replace(csv_path)
    json_path = output / "summary.json"
    json_path.with_suffix(".json.tmp").write_text(
        json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    json_path.with_suffix(".json.tmp").replace(json_path)
    return summary


def print_table(summary: dict) -> None:
    """Print every required metric with units and a fixed policy ordering."""
    print(f"\n{'Metric':<29} {'static':>13} {'greedy':>13} {'cpsat':>13}")
    columns = (
        ("Completed ROs/day", "completed_ros_per_day"),
        ("Revenue/day", "daily_revenue"),
        ("Waiter SLA (%)", "waiter_sla_pct"),
        ("Urgent SLA (%)", "urgent_sla_pct"),
        ("Waiter+urgent SLA (%)", "waiter_urgent_sla_pct"),
        ("Completed tardiness (min)", "avg_tardiness_mins"),
        ("Tech utilization (%)", "tech_utilization_pct"),
        ("Churn/day", "schedule_churn_per_day"),
        ("Hard violations (total)", "hard_violations"),
        ("Planner median (ms)", "solve_median_ms"),
        ("Planner P95 (ms)", "solve_p95_ms"),
        ("Planning failures (total)", "planning_failures"),
        ("Missed breaks (total)", "missed_breaks"),
    )
    for label, key in columns:
        values = [summary["policies"][p][key] for p in POLICIES]
        cells = [f"{value:13.2f}" if value is not None else f"{'N/A':>13}" for value in values]
        print(f"{label:<29} " + " ".join(cells))
    print("Acceptance:", json.dumps(summary["acceptance"], sort_keys=True), flush=True)


def main() -> int:
    """Default acceptance run: seeds 1001â€“1100, all three policies, output beside script."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=100)
    parser.add_argument("--start-seed", type=int, default=1001)
    parser.add_argument("--workers", type=int, default=min(4, os.cpu_count() or 1))
    parser.add_argument("--output", type=Path, default=ROOT / "benchmarks/output")
    args = parser.parse_args()
    if args.days < 1 or args.workers < 1:
        parser.error("days and workers must be positive")
    seeds = range(args.start_seed, args.start_seed + args.days)
    results: list[DayResult] = []
    started = perf_counter()
    print(
        f"Paired benchmark: {args.days} days, seeds {seeds.start}..{seeds.stop - 1}, "
        f"{args.workers} day workers; no target-based tuning.",
        flush=True,
    )
    if args.workers == 1:
        for index, seed in enumerate(seeds, 1):
            results.extend(paired_day(seed))
            print(f"Completed {index}/{args.days} paired days (seed {seed})", flush=True)
    else:
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            futures = {pool.submit(paired_day, seed): seed for seed in seeds}
            for index, future in enumerate(as_completed(futures), 1):
                results.extend(future.result())
                print(
                    f"Completed {index}/{args.days} paired days (seed {futures[future]})",
                    flush=True,
                )
    summary = write_outputs(results, args.output, args.workers, perf_counter() - started)
    print_table(summary)
    print(f"Outputs: {args.output / 'summary.json'} and {args.output / 'results.csv'}", flush=True)
    # Do not fake a CP-SAT win or fail merely because an honest baseline wins.
    return 0 if summary["acceptance"]["cpsat_zero_hard_violations"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
