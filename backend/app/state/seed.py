"""Load the deterministic demo day without database or LLM access."""

import json
from pathlib import Path

from ..solver.models import Assignment, Bay, Job, Shop, Technician


def load_seed() -> Shop:
    """Construct immutable solver inputs at 10:30 from the checked-in seed."""
    data = json.loads(Path(__file__).with_name("seed.json").read_text(encoding="utf-8"))
    technicians = tuple(
        Technician(**{**t, "skills": frozenset(t["skills"])}) for t in data["technicians"]
    )
    jobs = []
    for row in data["jobs"]:
        jobs.append(
            Job(
                id=row["id"],
                description=row.get("description", row.get("name", "")),
                skills=frozenset(row["skills"]),
                duration_ticks=row["p80_ticks"],
                bay_type=row["bay_type"],
                tier=row["tier"],
                revenue=row["revenue"],
                ready_tick=max(row["arrival_tick"], row["parts_eta_tick"]),
                promised_tick=row["promised_tick"],
                status=row["status"],
                locked=Assignment(**row["locked"]) if row.get("locked") else None,
            )
        )
    return Shop(tuple(jobs), technicians, tuple(Bay(**b) for b in data["bays"]), now_tick=30)


def main() -> None:
    """Reset the running local backend through its public endpoint."""
    from urllib.request import Request, urlopen

    request = Request("http://127.0.0.1:8000/api/shop/reset", data=b"", method="POST")
    with urlopen(request, timeout=10) as response:
        print(response.read().decode("utf-8"))


if __name__ == "__main__":
    main()
