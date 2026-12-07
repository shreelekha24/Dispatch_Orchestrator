"""Strict pre-service duration features; parts and post-event fields are excluded."""

import math

SKILLS = ("LUBE", "BRAKES", "SUSPENSION", "ENGINE", "TRANSMISSION", "EV", "GENERAL")
CATEGORIES = ("routine", "noise", "fault", "overheating")
TIERS = ("urgent", "waiter", "dropoff")
SCHEMA = {
    "opened_at": "ISO-8601 timestamp (chronological split)",
    "skill": list(SKILLS),
    "service_category": list(CATEGORIES),
    "vehicle_age_years": "number in [0, 50]",
    "mileage_km": "number in [0, 1000000]",
    "tier": list(TIERS),
    "labor_minutes": "positive labor-only minutes, excluding parts delays",
}
FEATURES = [
    *(f"skill_{v}" for v in SKILLS),
    *(f"category_{v}" for v in CATEGORIES),
    "vehicle_age_years",
    "mileage_km",
    *(f"tier_{v}" for v in TIERS),
]


def vector(row: dict) -> list[float]:
    """Reject unknown categories and non-finite or out-of-range numeric values."""
    if (
        row["skill"] not in SKILLS
        or row["service_category"] not in CATEGORIES
        or row["tier"] not in TIERS
    ):
        raise ValueError("Unknown duration feature category")
    age, mileage = float(row["vehicle_age_years"]), float(row["mileage_km"])
    if not math.isfinite(age + mileage) or not 0 <= age <= 50 or not 0 <= mileage <= 1000000:
        raise ValueError("Invalid vehicle age or mileage")
    return [
        *(float(row["skill"] == v) for v in SKILLS),
        *(float(row["service_category"] == v) for v in CATEGORIES),
        age,
        mileage,
        *(float(row["tier"] == v) for v in TIERS),
    ]
