"""Deterministic, JSON-ready schedule deltas for grounded explanations."""

from dataclasses import asdict

from .models import Assignment


def schedule_diff(
    previous: tuple[Assignment, ...], current: tuple[Assignment, ...]
) -> dict[str, list[dict]]:
    """Include exact old/new assignments; convert tick shifts to minutes explicitly."""
    old = {a.job_id: a for a in previous}
    new = {a.job_id: a for a in current}
    return {
        "newly_scheduled": [asdict(new[k]) for k in sorted(new.keys() - old.keys())],
        "bumped": [asdict(old[k]) for k in sorted(old.keys() - new.keys())],
        "moved": [
            {
                "job_id": k,
                "old": asdict(old[k]),
                "new": asdict(new[k]),
                "delta_mins": 5 * (new[k].start_tick - old[k].start_tick),
            }
            for k in sorted(old.keys() & new.keys())
            if old[k] != new[k]
        ],
    }
