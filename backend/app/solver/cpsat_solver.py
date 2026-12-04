"""Anytime CP-SAT scheduling, exact bay repair, and validated circuit breaker."""

from collections.abc import Callable
from dataclasses import dataclass
from time import perf_counter

from ortools.sat.python import cp_model as cp

from .coloring import color_bays
from .greedy_seed import greedy_seed
from .models import (
    DEFAULT_WEIGHTS,
    Assignment,
    Lunch,
    Schedule,
    Shop,
    SolveError,
    SolveResult,
    SolverWeights,
    duration,
    movable_bay,
)
from .validator import validate_schedule


@dataclass
class Model:
    model: cp.CpModel
    starts: dict
    ends: dict
    present: dict
    tech_choices: dict
    bay_choices: dict
    breaks: dict


def build_model(
    shop: Shop,
    level: int,
    weights: SolverWeights,
    seed: Schedule | None = None,
    exact_bays: bool = False,
) -> Model:
    """Build three cumulative pools; add per-bay intervals only for exact repair."""
    m = cp.CpModel()
    horizon = max(
        [
            shop.close_tick,
            shop.now_tick,
            *(j.locked.end_tick + 12 for j in shop.jobs if j.locked),
            *(t.shift_end for t in shop.technicians),
            *(b.end_tick for b in shop.blocks),
        ]
    )
    starts, ends, present, choices, bay_choices, breaks = {}, {}, {}, {}, {}, {}
    tech_intervals = {t.id: [] for t in shop.technicians}
    bay_intervals = {b.id: [] for b in shop.bays}
    pools = {k: [] for k in ("EV_CHARGER", "HEAVY_LIFT", "TOTAL")}
    bays = {b.id: b for b in shop.bays}
    previous = {a.job_id: a for a in shop.previous}
    objective = []

    def add_pool(iv: cp.IntervalVar, kind: str) -> None:
        pools["TOTAL"].append(iv)
        if kind in pools and kind != "TOTAL":
            pools[kind].append(iv)

    # Union overlapping blocks per physical bay: one blocked bay consumes one unit.
    for bid in bays:
        spans: list[list[int]] = []
        for block in sorted(
            (b for b in shop.blocks if b.bay_id == bid), key=lambda b: b.start_tick
        ):
            if spans and block.start_tick <= spans[-1][1]:
                spans[-1][1] = max(spans[-1][1], block.end_tick)
            else:
                spans.append([block.start_tick, block.end_tick])
        for s, e in spans:
            iv = m.new_fixed_size_interval_var(s, e - s, f"block_{bid}_{s}")
            add_pool(iv, bays[bid].kind)
            bay_intervals[bid].append(iv)
    for j in shop.jobs:
        y = present[j.id] = m.new_bool_var(f"y_{j.id}")
        s = starts[j.id] = m.new_int_var(0, horizon, f"s_{j.id}")
        e = ends[j.id] = m.new_int_var(0, horizon, f"e_{j.id}")
        locked = j.status != "pending"
        if locked:
            a = j.locked
            assert a is not None
            m.add(y == 1)
            m.add(s == a.start_tick)
            m.add(e == a.end_tick)
            iv = m.new_fixed_size_interval_var(
                a.start_tick, a.end_tick - a.start_tick, f"locked_{j.id}"
            )
            tech_intervals[a.tech_id].append(iv)
            # A locked standard job on a specialist bay consumes that specialist pool.
            pool_kind = j.bay_type if movable_bay(j, shop, level) else bays[a.bay_id].kind
            add_pool(iv, pool_kind)
            compatible = [t for t in shop.technicians if t.id == a.tech_id]
        else:
            compatible = [t for t in shop.technicians if not t.absent and j.skills <= t.skills]
            m.add(s == 0).only_enforce_if(y.Not())
            m.add(e == 0).only_enforce_if(y.Not())
            if j.oem_backorder:
                m.add(y == 0)
        xs = []
        sizes = []
        for t in compatible:
            x = choices[j.id, t.id] = m.new_bool_var(f"x_{j.id}_{t.id}")
            xs.append(x)
            length = j.locked.end_tick - j.locked.start_tick if locked else duration(j, t)
            sizes.append(length * x)
            if not locked:
                iv = m.new_optional_interval_var(s, length, e, x, f"iv_{j.id}_{t.id}")
                tech_intervals[t.id].append(iv)
                add_pool(iv, j.bay_type)
                m.add(s >= max(shop.now_tick, j.ready_tick, t.shift_start)).only_enforce_if(x)
            else:
                m.add(s >= max(j.ready_tick, t.shift_start)).only_enforce_if(x)
                if not j.skills <= t.skills:
                    m.add(x == 0)
            m.add(e <= t.shift_end).only_enforce_if(x)
            if exact_bays:
                zs = []
                for b in shop.bays:
                    if j.bay_type != "STANDARD" and j.bay_type != b.kind:
                        continue
                    if locked and not movable_bay(j, shop, level) and b.id != j.locked.bay_id:
                        continue
                    z = bay_choices[j.id, t.id, b.id] = m.new_bool_var(f"z_{j.id}_{t.id}_{b.id}")
                    zs.append(z)
                    bay_intervals[b.id].append(
                        m.new_optional_interval_var(s, length, e, z, f"bay_{j.id}_{t.id}_{b.id}")
                    )
                m.add(sum(zs) == x)
        m.add(sum(xs) == y)
        m.add(e == s + sum(sizes))
        if locked:
            if j.status == "completed":
                m.add(e <= shop.now_tick)
            continue
        reward = weights.revenue * j.revenue + weights.priority.for_tier(j.tier)
        flow = m.new_int_var(0, horizon, f"flow_{j.id}")
        m.add(flow == e - j.ready_tick).only_enforce_if(y)
        m.add(flow == 0).only_enforce_if(y.Not())
        late = m.new_int_var(0, horizon, f"late_{j.id}")
        m.add_max_equality(late, [0, e - j.promised_tick])
        objective.extend(
            [
                reward * y,
                -weights.earliness.for_tier(j.tier) * flow,
                -weights.tardiness.for_tier(j.tier) * late,
            ]
        )
        if j.id in previous:
            old = previous[j.id]
            delta = m.new_int_var(0, max(horizon, old.start_tick), f"delta_{j.id}")
            absolute = m.new_int_var(0, max(horizon, old.start_tick), f"abs_{j.id}")
            m.add_abs_equality(absolute, s - old.start_tick)
            m.add(delta == absolute).only_enforce_if(y)
            m.add(delta == 0).only_enforce_if(y.Not())
            same = choices.get((j.id, old.tech_id), 0)
            objective.extend([-weights.nervousness * delta, -weights.tech_switch * (y - same)])
    for t in shop.technicians:
        fixed = next((lunch for lunch in shop.fixed_lunches if lunch.tech_id == t.id), None)
        if fixed is not None:
            s, p = m.new_constant(fixed.start_tick), m.new_constant(1)
            tech_intervals[t.id].append(
                m.new_fixed_size_interval_var(
                    fixed.start_tick, t.break_duration, f"fixed_lunch_{t.id}"
                )
            )
            breaks[t.id] = (s, p)
        elif not t.absent:
            lo, hi = (t.break_start, t.break_end) if level == 0 else (36, 90)
            lo, hi = max(lo, t.shift_start, shop.now_tick), min(hi, t.shift_end) - t.break_duration
            p = m.new_bool_var(f"lunch_present_{t.id}")
            s = m.new_int_var(max(0, lo), max(0, lo, hi), f"lunch_start_{t.id}")
            if hi < lo:
                m.add(p == 0)
            if level == 0:
                m.add(p == 1)
            tech_intervals[t.id].append(
                m.new_optional_fixed_size_interval_var(s, t.break_duration, p, f"lunch_{t.id}")
            )
            breaks[t.id] = (s, p)
            objective.append(-weights.missed_break * (1 - p))
        m.add_no_overlap(tech_intervals[t.id])
    for kind, intervals in pools.items():
        capacity = len(shop.bays) if kind == "TOTAL" else sum(b.kind == kind for b in shop.bays)
        m.add_cumulative(intervals, [1] * len(intervals), capacity)
    if exact_bays:
        for intervals in bay_intervals.values():
            m.add_no_overlap(intervals)
    m.maximize(sum(objective))
    if seed:
        assigned = {a.job_id: a for a in seed.assignments}
        for j in shop.jobs:
            a = assigned.get(j.id)
            m.add_hint(present[j.id], int(a is not None))
            m.add_hint(starts[j.id], a.start_tick if a else 0)
            m.add_hint(ends[j.id], a.end_tick if a else 0)
        for (jid, tid), x in choices.items():
            m.add_hint(x, int(jid in assigned and assigned[jid].tech_id == tid))
        for (jid, tid, bid), z in bay_choices.items():
            m.add_hint(
                z,
                int(
                    jid in assigned and (assigned[jid].tech_id, assigned[jid].bay_id) == (tid, bid)
                ),
            )
        lunch_map = {lunch.tech_id: lunch for lunch in seed.lunches}
        for tid, (s, p) in breaks.items():
            if any(lunch.tech_id == tid for lunch in shop.fixed_lunches):
                continue
            m.add_hint(p, int(tid in lunch_map))
            if tid in lunch_map:
                m.add_hint(s, lunch_map[tid].start_tick)
    return Model(m, starts, ends, present, choices, bay_choices, breaks)


def _run(model: Model, seconds: float) -> tuple[cp.CpSolver, int]:
    """One bounded attempt; a single worker makes seeded runs reproducible."""
    solver = cp.CpSolver()
    solver.parameters.max_time_in_seconds = seconds
    solver.parameters.relative_gap_limit = 0.015
    solver.parameters.num_search_workers = 1
    solver.parameters.random_seed = 0
    return solver, solver.solve(model.model)


def _extract(
    shop: Shop, model: Model, solver: cp.CpSolver, level: int, exact: bool
) -> Schedule | None:
    """Read concrete values and color the aggregate solution when needed."""
    assignments = []
    missing = []
    for j in shop.jobs:
        if not solver.value(model.present[j.id]):
            missing.append(j.id)
            continue
        tid = next(
            t for (jid, t), x in model.tech_choices.items() if jid == j.id and solver.value(x)
        )
        bid = j.locked.bay_id if j.locked else ""
        if exact:
            bid = next(
                b
                for (jid, t, b), z in model.bay_choices.items()
                if jid == j.id and t == tid and solver.value(z)
            )
        assignments.append(
            Assignment(
                j.id, tid, bid, solver.value(model.starts[j.id]), solver.value(model.ends[j.id])
            )
        )
    colored = tuple(assignments) if exact else color_bays(shop, tuple(assignments), level)
    if colored is None:
        return None
    techs = {t.id: t for t in shop.technicians}
    lunches = tuple(
        Lunch(tid, solver.value(s), solver.value(s) + techs[tid].break_duration)
        for tid, (s, p) in model.breaks.items()
        if solver.value(p)
    )
    return Schedule(
        tuple(sorted(colored, key=lambda a: a.job_id)),
        lunches,
        tuple(sorted(missing)),
        level,
        shop.state_version,
    )


def _input_errors(shop: Shop) -> list[str]:
    """Reject malformed references before constructing native solver objects."""
    errors = []
    for name, items in (("job", shop.jobs), ("tech", shop.technicians), ("bay", shop.bays)):
        if len({x.id for x in items}) != len(items):
            errors.append(f"duplicate {name} id")
    tids, bids = {t.id for t in shop.technicians}, {b.id for b in shop.bays}
    if shop.now_tick < 0 or shop.close_tick <= 0:
        errors.append("invalid shop time")
    for j in shop.jobs:
        if (
            j.duration_ticks <= 0
            or j.ready_tick < 0
            or j.promised_tick < 0
            or j.revenue < 0
            or j.status not in ("pending", "in_progress", "completed")
            or j.tier not in ("urgent", "waiter", "dropoff")
            or j.bay_type not in ("STANDARD", "HEAVY_LIFT", "EV_CHARGER")
        ):
            errors.append(f"invalid job: {j.id}")
        if j.status != "pending" and (
            j.locked is None
            or j.locked.job_id != j.id
            or j.locked.tech_id not in tids
            or j.locked.bay_id not in bids
            or j.locked.start_tick < 0
            or j.locked.end_tick <= j.locked.start_tick
        ):
            errors.append(f"invalid locked reference: {j.id}")
    for t in shop.technicians:
        if (
            t.efficiency_percent <= 0
            or t.shift_start < 0
            or t.shift_end <= t.shift_start
            or t.break_duration <= 0
            or t.break_start < 0
            or t.break_end < t.break_start
        ):
            errors.append(f"invalid technician: {t.id}")
    for b in shop.blocks:
        if b.bay_id not in bids or b.start_tick < 0 or b.end_tick <= b.start_tick:
            errors.append("invalid bay block")
    return errors


def solve_schedule(
    shop: Shop,
    weights: SolverWeights = DEFAULT_WEIGHTS,
    *,
    time_limit: float = 0.5,
    current_version: Callable[[], int] | None = None,
) -> SolveResult:
    """Return only validated schedules, or a structured Manager HITL error.

    This pure solver never commits state. A caller must atomically compare the
    returned version when committing; STALE_STATE tells it to obtain a new snapshot.
    """
    started = perf_counter()
    attempts: list[str] = []

    def finish(
        schedule: Schedule | None,
        status: str,
        gap: float | None = None,
        errors: tuple[str, ...] = (),
    ) -> SolveResult:
        if schedule and current_version and current_version() != shop.state_version:
            return SolveResult(
                None,
                "STALE_STATE",
                (perf_counter() - started) * 1000,
                None,
                tuple(attempts),
                SolveError("STALE_STATE", "Re-solve latest state.", manager_hitl_required=False),
            )
        error = (
            None
            if schedule
            else SolveError(status, "No schedule committed; manager review required.", errors)
        )
        return SolveResult(
            schedule, status, (perf_counter() - started) * 1000, gap, tuple(attempts), error
        )

    invalid = _input_errors(shop)
    if invalid:
        return finish(None, "INVALID_INPUT", errors=tuple(invalid))
    for level in range(3):
        seed = greedy_seed(shop, level, weights)
        for exact in (False, True):
            model = build_model(shop, level, weights, seed, exact)
            solver, status = _run(model, time_limit)
            attempts.append(f"level={level} exact={exact} {solver.status_name(status)}")
            if status == cp.UNKNOWN:
                solver, status = _run(model, time_limit * 3)
                attempts.append(f"level={level} exact={exact} retry {solver.status_name(status)}")
            if status == cp.MODEL_INVALID:
                return finish(None, "MODEL_INVALID", errors=(model.model.validate(),))
            if status in (cp.OPTIMAL, cp.FEASIBLE):
                schedule = _extract(shop, model, solver, level, exact)
                if schedule is not None and not validate_schedule(shop, schedule):
                    gap = (
                        100
                        * abs(solver.best_objective_bound - solver.objective_value)
                        / max(1, abs(solver.objective_value))
                    )
                    return finish(
                        schedule, "EXACT_REPAIR" if exact else solver.status_name(status), gap
                    )
                attempts.append("coloring/validation failed; exact repair required")
                continue
            if status == cp.UNKNOWN:
                if seed is not None:
                    return finish(seed, "GREEDY_FALLBACK")
                return finish(None, "TIMEOUT_NO_VALID_SEED")
            if status == cp.INFEASIBLE:
                break
        else:
            if seed is not None:
                return finish(seed, "GREEDY_FALLBACK")
    # Level 3 is a circuit breaker; no additional hard constraints are relaxed.
    attempts.append("level=3 validated greedy circuit breaker")
    seed = greedy_seed(shop, 3, weights)
    if seed is not None:
        return finish(seed, "GREEDY_FALLBACK")
    return finish(None, "INFEASIBLE_LOCKED", errors=("Locked work cannot be safely scheduled.",))
