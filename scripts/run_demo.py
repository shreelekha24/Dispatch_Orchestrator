"""Deterministic local showcase; use the same driver with TestClient for offline tests."""

import json
import os
import time
from urllib.request import Request, urlopen

from pydantic import TypeAdapter

from backend.app.solver.models import Schedule, Shop
from backend.app.solver.validator import validate_schedule


class LocalClient:
    """Small HTTP client for an already-running, explicitly configured demo backend."""

    def __init__(self, base: str) -> None:
        self.base = base.rstrip("/")

    def request(self, method: str, path: str, json: dict | None = None):
        import json as codec

        headers = {"Content-Type": "application/json"}
        secret = os.getenv("TELEGRAM_WEBHOOK_SECRET", "")
        if path == "/api/comms/telegram" and secret:
            headers["X-Telegram-Bot-Api-Secret-Token"] = secret
        req = Request(
            self.base + path,
            data=codec.dumps(json).encode() if json is not None else None,
            headers=headers,
            method=method,
        )
        with urlopen(req, timeout=15) as response:
            value = codec.loads(response.read())
        return type("Response", (), {"status_code": 200, "json": lambda self: value})()


def call(client, method: str, path: str, body: dict | None = None) -> dict:
    response = (
        client.request(method, path, json=body)
        if body is not None
        else client.request(method, path)
    )
    assert response.status_code in (200, 202), (path, response.status_code, response.json())
    return response.json()


def validate_state(state: dict) -> None:
    """Validate real committed assignments, excluding terminal archived records."""
    data = {k: state[k] for k in Shop.__dataclass_fields__}
    data["jobs"] = [
        j for j in data["jobs"] if j["status"] in ("pending", "in_progress", "completed")
    ]
    shop = TypeAdapter(Shop).validate_python(data)
    plan = state["schedule"]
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


def settle(client, delay: float = 0) -> dict:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        state = call(client, "GET", "/api/shop/state")
        if not state["solving"]:
            pending = [
                (aid, t)
                for aid, t in state["threads"].items()
                if t["status"] == "pending" and t["base_version"] == state["state_version"]
            ]
            if not pending:
                validate_state(state)
                if delay:
                    time.sleep(delay)
                return state
            for aid, thread in pending:
                diff = thread["review"]["diff"]
                timed = sum(
                    (m["old"]["start_tick"], m["old"]["end_tick"])
                    != (m["new"]["start_tick"], m["new"]["end_tick"])
                    for m in diff["moved"]
                )
                print(
                    json.dumps(
                        {
                            "approval": aid,
                            "time_changes": timed,
                            "internal_swaps": len(diff["moved"]) - timed,
                        }
                    )
                )
                call(client, "POST", f"/api/hitl/{aid}/resume", {"decision": "approve"})
        time.sleep(0.02)
    raise AssertionError("Demo planning timed out")


def run_demo(client, delay: float = 0) -> dict:
    """Run deterministic inputs; no target metrics or version zero are fabricated."""
    before = call(client, "GET", "/api/shop/state")["state_version"]
    # The script is deterministic only when the backend was started with LLM_ENABLED=false.
    call(client, "POST", "/api/shop/reset", {})
    state = settle(client, delay)
    assert state["now_tick"] == 30 and state["state_version"] > before
    call(client, "PATCH", "/api/settings/autonomy", {"auto_approve_parts_usd": 0})
    description = "my car window is broken"
    call(
        client,
        "POST",
        "/api/comms/inbound",
        {
            "thread_id": f"demo-window-{state['state_version']}",
            "customer_id": "demo-customer",
            "text": description,
            "channel": "chat",
        },
    )
    state = settle(client, delay)
    job = next(j for j in state["jobs"] if j.get("description") == description)
    assert job["skills"] == ["GENERAL"]
    version = state["state_version"]
    offer = call(
        client,
        "POST",
        f"/api/customer/orders/{job['id']}/reschedule-options",
        {"customer_id": "demo-customer"},
    )
    assert call(client, "GET", "/api/shop/state")["state_version"] == version
    assert offer["slots"], "Demo requires available same-day capacity"
    call(
        client,
        "POST",
        "/api/comms/inbound",
        {
            "thread_id": "demo-slot",
            "customer_id": "demo-customer",
            "text": "Option 1",
            "job_id": job["id"],
            "option": 1,
            "offer_version": offer["offer_version"],
        },
    )
    state = settle(client, delay)
    assert state["state_version"] > version
    call(
        client, "POST", f"/api/customer/orders/{job['id']}/cancel", {"customer_id": "demo-customer"}
    )
    settle(client, delay)
    call(
        client,
        "POST",
        "/api/events/chaos",
        {"type": "IOT_BAY_BLOCK", "bay_id": "B5", "delay_minutes": 30},
    )
    settle(client, delay)
    call(
        client,
        "POST",
        "/api/comms/inbound",
        {
            "thread_id": f"demo-oem-{version}",
            "customer_id": "demo-customer",
            "text": "transmission valve body",
            "channel": "chat",
        },
    )
    state = settle(client, delay)
    oem = next(j for j in state["jobs"] if j.get("description") == "transmission valve body")
    call(client, "POST", f"/api/manager/orders/{oem['id']}/retry-slot", {})
    settle(client, delay)
    call(client, "POST", f"/api/manager/orders/{oem['id']}/confirm-followup", {})
    state = settle(client, delay)
    call(
        client,
        "POST",
        "/api/comms/telegram",
        {
            "update_id": state["state_version"],
            "message": {"chat": {"id": 42001}, "text": "oil change"},
        },
    )
    state = settle(client, delay)
    ignored = call(
        client, "POST", "/api/comms/telegram", {"message": {"chat": {"id": 42001}, "sticker": {}}}
    )
    assert ignored["ignored"]
    assert call(client, "GET", "/api/shop/state")["state_version"] == state["state_version"]
    assignments = state["schedule"]["assignments"]
    jobs = {j["id"]: j for j in state["jobs"]}
    capacity = sum(
        t["shift_end"] - t["shift_start"] - t["break_duration"]
        for t in state["technicians"]
        if not t["absent"]
    )
    report = {
        "state_version": state["state_version"],
        "scheduled_ros": len(assignments),
        "planned_utilization_pct": round(
            100 * sum(a["end_tick"] - a["start_tick"] for a in assignments) / capacity, 2
        ),
        "scheduled_revenue": sum(jobs[a["job_id"]]["revenue"] for a in assignments),
        "hard_violations": 0,
    }
    print(json.dumps(report, indent=2))
    return report


def main() -> None:
    run_demo(
        LocalClient(os.getenv("DEMO_API_URL", "http://localhost:8000")),
        max(0, float(os.getenv("DEMO_DELAY", "2"))),
    )


if __name__ == "__main__":
    main()
