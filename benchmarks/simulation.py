"""Five-minute execution clock shared by static, greedy, and CP-SAT policies."""

from collections import Counter
from dataclasses import dataclass, field, replace
from fractions import Fraction
from math import ceil
from time import perf_counter
from typing import Literal

from app.solver.cpsat_solver import solve_schedule
from app.solver.greedy_seed import greedy_seed
from app.solver.models import Assignment, BayBlock, Job, Lunch, Schedule, Shop
from app.solver.validator import validate_schedule

from .scenarios import Event, Scenario

Policy = Literal["static", "greedy", "cpsat"]
POLICIES: tuple[Policy, ...] = ("static", "greedy", "cpsat")


@dataclass(frozen=True)
class Segment:
    """Observed physical work; a segment is not necessarily a completed RO."""

    ro_id: str
    assignment: Assignment
    ready_tick: int


@dataclass
class Active:
    """A non-preemptible segment except for an explicit external safety interruption."""

    segment: Segment
    estimated_end: int


@dataclass
class DayResult:
    """Raw records retained for independent audit and aggregation."""

    seed: int
    policy: Policy
    scenario_hash: str
    metrics: dict[str, int | float | None]
    solve_times_ms: list[float]
    segments: list[Segment]
    lunches: list[Lunch]
    event_log: list[Event]
    failures: list[str]
    completion_ticks: dict[str, int]

    def number(self, key: str) -> float:
        """Require a numeric raw count before aggregation; never treat missing as zero."""
        value = self.metrics[key]
        if value is None:
            raise ValueError(f"Required metric {key} is missing for {self.seed}/{self.policy}")
        return float(value)


@dataclass
class Simulator:
    """Policies see public snapshots only; hidden work is consumed by execution."""

    scenario: Scenario
    policy: Policy
    jobs: dict[str, Job] = field(default_factory=dict)
    active: dict[str, Active] = field(default_factory=dict)
    segments: list[Segment] = field(default_factory=list)
    completed: dict[str, int] = field(default_factory=dict)
    cancelled: set[str] = field(default_factory=set)
    absent_at: dict[str, int] = field(default_factory=dict)
    blocks: list[BayBlock] = field(default_factory=list)
    fixed_lunches: dict[str, Lunch] = field(default_factory=dict)
    remaining_work: dict[str, Fraction] = field(default_factory=dict)
    estimated_work: dict[str, Fraction] = field(default_factory=dict)
    plan: Schedule | None = None
    solve_times: list[float] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)
    events_seen: list[Event] = field(default_factory=list)
    counters: Counter = field(default_factory=Counter)
    version: int = 0
    level: int = 0

    def __post_init__(self) -> None:
        """Prepare private work draws separately from the public booking state."""
        for demand in self.scenario.demands:
            jid = demand.job.id
            self.remaining_work[jid] = Fraction(demand.actual_work_ticks)
            self.estimated_work[jid] = Fraction(demand.job.duration_ticks)
            if not demand.walk_in:
                self.jobs[jid] = demand.job

    def _archive(self, jid: str, now: int) -> None:
        """Freeze elapsed work without treating interrupted work as completed revenue."""
        run = self.active.pop(jid)
        a = run.segment.assignment
        if now > a.start_tick:
            self.segments.append(replace(run.segment, assignment=replace(a, end_tick=now)))

    def _pause(self, jid: str, now: int) -> None:
        """An external interruption parks the vehicle and unlocks remaining work."""
        self._archive(jid, now)
        self.jobs[jid] = replace(self.jobs[jid], ready_tick=max(now, self.jobs[jid].ready_tick))
        self.counters["interruptions"] += 1

    def _event(self, event: Event, now: int) -> None:
        """Apply the identical exogenous notification at the identical tick."""
        self.events_seen.append(event)
        jid = event.target
        if event.kind == "WALK_IN":
            self.jobs[jid] = next(d.job for d in self.scenario.demands if d.job.id == jid)
        elif event.kind == "NO_SHOW":
            self.cancelled.add(jid)
        elif event.kind in ("PARTS_DELAY", "OEM_BACKORDER"):
            # At coincident walk-in/parts notices, reveal the booking before updating it.
            if jid not in self.jobs:
                self.jobs[jid] = next(d.job for d in self.scenario.demands if d.job.id == jid)
            if jid in self.active:
                self._pause(jid, now)
            if jid not in self.completed:
                self.jobs[jid] = replace(
                    self.jobs[jid],
                    ready_tick=now + event.value,
                    oem_backorder=event.kind == "OEM_BACKORDER",
                )
        elif event.kind == "IOT_BAY_BLOCK":
            for ro_id, run in list(self.active.items()):
                if run.segment.assignment.bay_id == jid:
                    self._pause(ro_id, now)
            self.blocks.append(BayBlock(jid, now, now + event.value))
        elif event.kind == "TECH_ABSENT":
            for ro_id, run in list(self.active.items()):
                if run.segment.assignment.tech_id == jid:
                    self._pause(ro_id, now)
            self.absent_at[jid] = now
        else:
            raise ValueError(f"Unknown event: {event.kind}")

    def snapshot(self, now: int) -> Shop:
        """Build policy input without revealing true remaining work or future events."""
        jobs: list[Job] = []
        for segment in self.segments:
            a = segment.assignment
            source = self.jobs[segment.ro_id]
            jobs.append(
                replace(
                    source,
                    id=a.job_id,
                    ready_tick=segment.ready_tick,
                    status="completed",
                    locked=a,
                    oem_backorder=False,
                )
            )
        for jid, run in self.active.items():
            a = replace(run.segment.assignment, end_tick=run.estimated_end)
            jobs.append(
                replace(
                    self.jobs[jid],
                    id=a.job_id,
                    ready_tick=run.segment.ready_tick,
                    status="in_progress",
                    locked=a,
                )
            )
        for jid, job in self.jobs.items():
            if jid not in self.completed and jid not in self.cancelled and jid not in self.active:
                jobs.append(replace(job, duration_ticks=max(1, ceil(self.estimated_work[jid]))))
        techs = tuple(replace(t, absent=t.id in self.absent_at) for t in self.scenario.technicians)
        previous = self.plan.assignments if self.plan else ()
        return Shop(
            tuple(jobs),
            techs,
            self.scenario.bays,
            now,
            self.scenario.close_tick,
            tuple(self.blocks),
            previous,
            self.version,
            tuple(self.fixed_lunches.values()),
        )

    def _replan(self, now: int) -> None:
        """Time and independently validate every proposed plan before publishing it."""
        snapshot = self.snapshot(now)
        started = perf_counter()
        schedule = None
        if self.policy == "cpsat":
            result = solve_schedule(snapshot)
            schedule = result.schedule
            self.counters[f"status_{result.status}"] += 1
            if result.error:
                self.failures.append(f"tick {now}: {result.error.code}")
        else:
            for level in range(3):
                schedule = greedy_seed(snapshot, level)
                if schedule is not None:
                    break
            if schedule is None:
                self.failures.append(f"tick {now}: GREEDY_NO_FEASIBLE_SCHEDULE")
        self.solve_times.append((perf_counter() - started) * 1000)
        if schedule is None:
            self.plan = None
            return
        violations = validate_schedule(snapshot, schedule)
        if violations:
            self.counters["rejected_plan_violations"] += len(violations)
            self.failures.extend(f"tick {now}: {v}" for v in violations)
            self.plan = None
            return
        before = {a.job_id: a for a in self.plan.assignments} if self.plan else {}
        pending = {j.id for j in snapshot.jobs if j.status == "pending"}
        for a in schedule.assignments:
            old = before.get(a.job_id)
            if (
                old
                and a.job_id in pending
                and (abs(a.start_tick - old.start_tick) >= 3 or a.tech_id != old.tech_id)
            ):
                self.counters["schedule_churn"] += 1
        self.plan = schedule
        self.level = max(self.level, schedule.relaxation_level)
        self.counters["validated_plans"] += 1

    def _static_admit_walkins(self, now: int) -> None:
        """Append walk-ins into unused calendar gaps without moving any reservation."""
        if self.plan is None:
            return
        assigned = {a.job_id for a in self.plan.assignments}
        walkins = {d.job.id for d in self.scenario.demands if d.walk_in}
        for jid in sorted(walkins & self.jobs.keys() - assigned):
            job = self.jobs[jid]
            if job.oem_backorder:
                continue
            candidates = []
            for tech in self.scenario.technicians:
                if tech.id in self.absent_at or not job.skills <= tech.skills:
                    continue
                length = ceil(job.duration_ticks * tech.efficiency_percent / 100)
                for start in range(max(now, job.ready_tick), tech.shift_end - length + 1):
                    end = start + length
                    if any(
                        a.tech_id == tech.id and a.start_tick < end and start < a.end_tick
                        for a in (*self.plan.assignments, *self.plan.lunches)
                    ):
                        continue
                    for bay in self.scenario.bays:
                        if job.bay_type != "STANDARD" and job.bay_type != bay.kind:
                            continue
                        if any(
                            a.bay_id == bay.id and a.start_tick < end and start < a.end_tick
                            for a in (*self.plan.assignments, *self.blocks)
                        ):
                            continue
                        candidates.append(Assignment(jid, tech.id, bay.id, start, end))
                        break
                    if candidates and candidates[-1].tech_id == tech.id:
                        break
            if candidates:
                choice = min(candidates, key=lambda a: (a.start_tick, a.tech_id, a.bay_id))
                self.plan = replace(self.plan, assignments=(*self.plan.assignments, choice))
                self.counters["static_walkins_admitted"] += 1

    def _can_start(self, jid: str, assignment: Assignment, now: int, planned_end: int) -> bool:
        """Physical-availability guard: occupancy, readiness, shifts, blocks and breaks."""
        job = self.jobs[jid]
        tech = next(t for t in self.scenario.technicians if t.id == assignment.tech_id)
        bay = next(b for b in self.scenario.bays if b.id == assignment.bay_id)
        if (
            job.oem_backorder
            or now < job.ready_tick
            or tech.id in self.absent_at
            or now < tech.shift_start
            or planned_end > tech.shift_end
            or not job.skills <= tech.skills
            or (job.bay_type != "STANDARD" and job.bay_type != bay.kind)
        ):
            return False
        if any(
            run.segment.assignment.tech_id == tech.id or run.segment.assignment.bay_id == bay.id
            for run in self.active.values()
        ):
            return False
        if any(
            b.bay_id == bay.id and b.start_tick < planned_end and now < b.end_tick
            for b in self.blocks
        ):
            return False
        lunches = list(self.fixed_lunches.values())
        if self.plan:
            lunches += [
                lunch for lunch in self.plan.lunches if lunch.tech_id not in self.fixed_lunches
            ]
        return not any(
            lunch.tech_id == tech.id and lunch.start_tick < planned_end and now < lunch.end_tick
            for lunch in lunches
        )

    def _dispatch(self, now: int) -> None:
        """Execute due reservations; static keeps original technicians, bays and starts."""
        if self.plan is None:
            return
        # Once started, lunch is immutable even when a new plan arrives.
        for lunch in self.plan.lunches:
            if (
                lunch.tech_id not in self.fixed_lunches
                and lunch.tech_id not in self.absent_at
                and lunch.start_tick <= now <= 90 - (lunch.end_tick - lunch.start_tick)
                and not any(
                    r.segment.assignment.tech_id == lunch.tech_id for r in self.active.values()
                )
            ):
                self.fixed_lunches[lunch.tech_id] = replace(
                    lunch, start_tick=now, end_tick=now + lunch.end_tick - lunch.start_tick
                )
        for a in sorted(self.plan.assignments, key=lambda a: (a.start_tick, a.job_id)):
            jid = a.job_id
            if (
                jid not in self.jobs
                or jid in self.active
                or jid in self.completed
                or jid in self.cancelled
                or a.start_tick > now
            ):
                continue
            # Fixed static reservations may execute late, but are never shifted on the board.
            tech = next(t for t in self.scenario.technicians if t.id == a.tech_id)
            length = max(
                1, ceil(max(Fraction(1), self.estimated_work[jid]) * tech.efficiency_percent / 100)
            )
            if not self._can_start(jid, a, now, now + length):
                self.counters["guard_blocked_starts"] += 1
                continue
            segment_id = f"{jid}@{self.counters['segments_started']}"
            physical = replace(a, job_id=segment_id, start_tick=now, end_tick=now + length)
            self.active[jid] = Active(
                Segment(jid, physical, self.jobs[jid].ready_tick), now + length
            )
            self.counters["segments_started"] += 1

    def run(self) -> DayResult:
        """Advance every five minutes; schedule only at observed state changes."""
        grouped: dict[int, list[Event]] = {}
        for event in self.scenario.events:
            grouped.setdefault(event.tick, []).append(event)
        for now in range(self.scenario.close_tick + 1):
            dirty = now == 0
            for jid in list(self.active):
                if self.remaining_work[jid] <= 0:
                    self._archive(jid, now)
                    self.completed[jid] = now
                    dirty = True
            # WALK_IN must precede coincident parts events regardless of lexical order.
            events = sorted(grouped.get(now, []), key=lambda e: e.kind != "WALK_IN")
            for event in events:
                self._event(event, now)
                dirty = True
            for run in self.active.values():
                if run.estimated_end <= now and now < self.scenario.close_tick:
                    run.estimated_end = min(now + 6, self.scenario.close_tick)
                    self.counters["overrun_notifications"] += 1
                    dirty = True
            if any(b.end_tick == now for b in self.blocks):
                dirty = True
            if now == self.scenario.close_tick:
                for jid in list(self.active):
                    self._archive(jid, now)
                    self.counters["unfinished_at_close"] += 1
                break
            if dirty:
                self.version += 1
                if self.policy != "static" or now == 0:
                    self._replan(now)
                else:
                    self._static_admit_walkins(now)
            self._dispatch(now)
            for jid, run in self.active.items():
                tech = next(
                    t for t in self.scenario.technicians if t.id == run.segment.assignment.tech_id
                )
                progress = Fraction(100, tech.efficiency_percent)
                self.remaining_work[jid] -= progress
                self.estimated_work[jid] -= progress
        return self._result()

    def _result(self) -> DayResult:
        """Compute outcome metrics from observed work, never from planned completion."""
        from .metrics import summarize_day

        return summarize_day(self)


def simulate_day(scenario: Scenario, policy: Policy) -> DayResult:
    """Run a fresh independent copy of one policy against an immutable scenario."""
    return Simulator(scenario, policy).run()
