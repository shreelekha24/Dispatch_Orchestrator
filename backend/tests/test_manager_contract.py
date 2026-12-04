"""Cross-check the Manager fixture against live API keys and independent validation."""

import json
from pathlib import Path

from fastapi.testclient import TestClient
from pydantic import TypeAdapter

from backend.app.main import create_app
from backend.app.solver.models import Schedule, Shop
from backend.app.solver.validator import validate_schedule


def test_manager_fixture_matches_live_contract_and_has_valid_schedule() -> None:
    path = Path(__file__).resolve().parents[2] / "frontend/src/lib/mock-state.json"
    fixture = json.loads(path.read_text(encoding="utf-8"))
    with TestClient(create_app()) as client:
        live = client.get("/api/shop/state").json()
    assert fixture.keys() == live.keys()
    assert fixture["schedule"].keys() == live["schedule"].keys()
    shop_keys = Shop.__dataclass_fields__
    shop = TypeAdapter(Shop).validate_python({k: fixture[k] for k in shop_keys})
    plan = fixture["schedule"]
    schedule = TypeAdapter(Schedule).validate_python(
        {
            "assignments": plan["assignments"],
            "lunches": plan["tech_lunches"],
            "unscheduled_ids": plan["unscheduled_ids"],
            "relaxation_level": plan["relaxation_level"],
            "state_version": plan["state_version"],
        }
    )
    assert not validate_schedule(shop, schedule)
    from dataclasses import replace

    from backend.app.solver.models import Assignment

    for offer in fixture["offers"].values():
        for slot in offer["slots"]:
            assignment = Assignment(**{k: v for k, v in slot.items() if k != "option"})
            assert not validate_schedule(
                shop,
                replace(
                    schedule,
                    assignments=tuple(
                        a for a in schedule.assignments if a.job_id != assignment.job_id
                    )
                    + (assignment,),
                ),
            )
