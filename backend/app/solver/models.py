"""Immutable solver contracts; all times and durations are five-minute ticks."""

from dataclasses import dataclass, field
from typing import Literal

Tier = Literal["urgent", "waiter", "dropoff"]
Skill = Literal["LUBE", "BRAKES", "SUSPENSION", "ENGINE", "TRANSMISSION", "EV", "GENERAL"]
BayType = Literal["STANDARD", "HEAVY_LIFT", "EV_CHARGER"]
Status = Literal["pending", "in_progress", "completed"]


@dataclass(frozen=True)
class Assignment:
    job_id: str
    tech_id: str
    bay_id: str
    start_tick: int
    end_tick: int


@dataclass(frozen=True)
class Job:
    id: str
    skills: frozenset[str]
    duration_ticks: int
    bay_type: BayType = "STANDARD"
    tier: Tier = "dropoff"
    revenue: int = 0
    ready_tick: int = 0
    promised_tick: int = 108
    status: Status = "pending"
    locked: Assignment | None = None
    oem_backorder: bool = False
    description: str = ""


@dataclass(frozen=True)
class Technician:
    id: str
    skills: frozenset[str]
    efficiency_percent: int = 100
    shift_start: int = 0
    shift_end: int = 108
    break_start: int = 45
    break_end: int = 66
    break_duration: int = 9
    absent: bool = False


@dataclass(frozen=True)
class Bay:
    id: str
    kind: BayType = "STANDARD"


@dataclass(frozen=True)
class BayBlock:
    bay_id: str
    start_tick: int
    end_tick: int
    new: bool = True


@dataclass(frozen=True)
class Lunch:
    tech_id: str
    start_tick: int
    end_tick: int


@dataclass(frozen=True)
class Shop:
    jobs: tuple[Job, ...]
    technicians: tuple[Technician, ...]
    bays: tuple[Bay, ...]
    now_tick: int = 0
    close_tick: int = 108
    blocks: tuple[BayBlock, ...] = ()
    previous: tuple[Assignment, ...] = ()
    state_version: int = 0
    fixed_lunches: tuple[Lunch, ...] = ()


@dataclass(frozen=True)
class Schedule:
    assignments: tuple[Assignment, ...]
    lunches: tuple[Lunch, ...]
    unscheduled_ids: tuple[str, ...]
    relaxation_level: int = 0
    state_version: int = 0


@dataclass(frozen=True)
class TierWeights:
    urgent: int
    waiter: int
    dropoff: int

    def for_tier(self, tier: Tier) -> int:
        """Return the configured integer weight for a customer tier."""
        return getattr(self, tier)


@dataclass(frozen=True)
class SolverWeights:
    """Integer weights per tick, with revenue in whole currency units.

    Flow/earliness breaks ties toward early completion; tardiness protects SLAs.
    These are tunable engineering defaults, not empirically calibrated claims.
    """

    revenue: int = 100
    priority: TierWeights = field(default_factory=lambda: TierWeights(180000, 90000, 15000))
    nervousness: int = 250
    tech_switch: int = 3500
    tardiness: TierWeights = field(default_factory=lambda: TierWeights(6000, 3000, 100))
    earliness: TierWeights = field(default_factory=lambda: TierWeights(300, 150, 5))
    missed_break: int = 80000


@dataclass(frozen=True)
class SolveError:
    code: str
    message: str
    violations: tuple[str, ...] = ()
    manager_hitl_required: bool = True


DEFAULT_WEIGHTS = SolverWeights()


@dataclass(frozen=True)
class SolveResult:
    schedule: Schedule | None
    status: str
    solve_time_ms: float
    optimality_gap_pct: float | None
    attempts: tuple[str, ...]
    error: SolveError | None = None


def duration(job: Job, tech: Technician) -> int:
    """Round efficiency-scaled P80 upward, never shortening required work."""
    return (job.duration_ticks * tech.efficiency_percent + 99) // 100


def movable_bay(job: Job, shop: Shop, level: int) -> bool:
    """Level 2 releases only active bays colliding with newly injected blocks."""
    a = job.locked
    return bool(
        level >= 2
        and job.status == "in_progress"
        and a
        and any(
            b.new
            and b.bay_id == a.bay_id
            and b.start_tick < a.end_tick
            and a.start_tick < b.end_tick
            for b in shop.blocks
        )
    )
