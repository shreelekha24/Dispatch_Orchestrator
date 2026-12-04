"""Generate immutable workloads before any policy runs; no policy consumes RNG."""

import json
from dataclasses import asdict, dataclass
from hashlib import sha256
from math import ceil
from random import Random

from app.solver.models import Bay, BayType, Job, Technician, Tier


@dataclass(frozen=True)
class Demand:
    """Public booking and private realized work, in standard-technician ticks."""

    job: Job
    arrival_tick: int
    walk_in: bool
    actual_work_ticks: int


@dataclass(frozen=True)
class Event:
    """An exogenous notification shared by every policy at the same timestamp."""

    tick: int
    kind: str
    target: str
    value: int = 0


@dataclass(frozen=True)
class Scenario:
    """A whole paired day, with future information hidden from scheduling policies."""

    seed: int
    demands: tuple[Demand, ...]
    events: tuple[Event, ...]
    technicians: tuple[Technician, ...]
    bays: tuple[Bay, ...]
    close_tick: int = 108

    def fingerprint(self) -> str:
        """Hash inputs, including latent duration draws, for pairing verification."""
        payload = json.dumps(asdict(self), sort_keys=True, default=lambda x: sorted(x))
        return sha256(payload.encode()).hexdigest()


def resources() -> tuple[tuple[Technician, ...], tuple[Bay, ...]]:
    """Use the six technicians and eight equipment bays in SSOT sections 3/8."""
    specifications = (
        ("EV TRANSMISSION ENGINE BRAKES LUBE", 85, 45, 66),
        ("ENGINE BRAKES SUSPENSION LUBE", 95, 45, 66),
        ("TRANSMISSION BRAKES LUBE", 100, 51, 72),
        ("BRAKES SUSPENSION LUBE", 105, 51, 72),
        ("LUBE", 115, 45, 66),
        ("LUBE", 115, 51, 72),
    )
    techs = tuple(
        Technician(f"T{i}", frozenset(skills.split()), efficiency, break_start=lo, break_end=hi)
        for i, (skills, efficiency, lo, hi) in enumerate(specifications, 1)
    )
    bays = tuple(
        Bay(f"B{i}", "STANDARD" if i <= 5 else "HEAVY_LIFT" if i <= 7 else "EV_CHARGER")
        for i in range(1, 9)
    )
    return techs, bays


# Synthetic catalog, fixed before observing results: (skill, equipment, P80, revenue).
CATALOG: tuple[tuple[str, BayType, int, int], ...] = (
    ("LUBE", "STANDARD", 6, 80),
    ("LUBE", "STANDARD", 12, 180),
    ("BRAKES", "STANDARD", 18, 360),
    ("SUSPENSION", "HEAVY_LIFT", 18, 450),
    ("TRANSMISSION", "HEAVY_LIFT", 28, 900),
    ("ENGINE", "STANDARD", 24, 650),
    ("EV", "EV_CHARGER", 18, 550),
)


def generate_day(seed: int) -> Scenario:
    """Draw 20–24 bookings, 2–4 walk-ins and the SSOT disruption distribution."""
    rng = Random(seed)
    techs, bays = resources()
    demands: list[Demand] = []
    events: list[Event] = []
    counts = (rng.randint(20, 24), rng.randint(2, 4))
    for walk_in, count in enumerate(counts):
        for i in range(count):
            skill, equipment, p80, revenue = rng.choice(CATALOG)
            tier: Tier = "urgent" if walk_in else "waiter" if rng.random() < 0.4 else "dropoff"
            arrival = (
                rng.randint(12, 84) if walk_in else rng.randint(0, 60) if tier == "waiter" else 0
            )
            due = arrival + p80 + (9 if walk_in else rng.randint(7, 13))
            jid = f"{'WK' if walk_in else 'RO'}-{i + 1:02}"
            booking = Job(
                jid,
                frozenset({skill}),
                p80,
                equipment,
                tier,
                revenue,
                arrival,
                108 if tier == "dropoff" else due,
            )
            # Continuous lognormal draw has 20% mass above P80; round upward to ticks.
            actual = max(1, ceil(p80 * rng.lognormvariate(-0.8416212336 * 0.25, 0.25)))
            demands.append(Demand(booking, arrival, bool(walk_in), actual))
            if walk_in:
                events.append(Event(arrival, "WALK_IN", jid))
            elif rng.random() < 0.12:
                events.append(Event(arrival, "NO_SHOW", jid))
            # Incidence is an explicit synthetic assumption; 75/25 source split is SSOT.
            if rng.random() < 0.20:
                notice = arrival if walk_in else max(0, arrival - 6)
                if rng.random() < 0.75:
                    events.append(Event(notice, "PARTS_DELAY", jid, rng.randint(12, 24)))
                else:
                    events.append(Event(notice, "OEM_BACKORDER", jid, 288))
    if rng.random() < 0.25:
        events.append(Event(rng.randint(24, 84), "IOT_BAY_BLOCK", rng.choice(bays).id, 12))
    if rng.random() < 0.15:
        events.append(Event(rng.randint(36, 72), "TECH_ABSENT", rng.choice(techs).id))
    return Scenario(
        seed,
        tuple(demands),
        tuple(sorted(events, key=lambda e: (e.tick, e.kind, e.target))),
        techs,
        bays,
    )
