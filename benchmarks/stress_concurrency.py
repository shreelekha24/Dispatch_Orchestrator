"""Offline six-request/five-second stress test using real FastAPI and solver code."""

import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from fastapi.testclient import TestClient

from backend.app.llm.adapter import LLMAdapter, LLMSettings
from backend.app.main import create_app
from backend.app.state.memory import InMemoryStateStore
from backend.app.state.seed import load_seed
from scripts.run_demo import call, settle, validate_state


def run_stress() -> dict:
    with TestClient(
        create_app(store=InMemoryStateStore(load_seed()), adapter=LLMAdapter(LLMSettings()))
    ) as client:
        call(
            client,
            "POST",
            "/api/comms/inbound",
            {"thread_id": "stress-owner", "customer_id": "stress", "text": "oil change"},
        )
        initial = settle(client)
        committed_versions = [initial["state_version"]]
        original_publish = client.app.state.service.hub.publish

        async def record(kind, payload):
            if kind == "SCHEDULE_UPDATED":
                committed_versions.append(payload["state_version"])
            await original_publish(kind, payload)

        client.app.state.service.hub.publish = record
        jid = next(
            j["id"]
            for j in initial["jobs"]
            if initial["customers"].get(j["id"], {}).get("customer_id") == "stress"
        )
        offer = call(
            client,
            "POST",
            f"/api/customer/orders/{jid}/reschedule-options",
            {"customer_id": "stress"},
        )
        locks = {j["id"]: j["locked"] for j in initial["jobs"] if j["status"] == "in_progress"}
        requests = [
            (
                "/api/comms/inbound",
                {"thread_id": "stress-1", "customer_id": "stress", "text": "headlight is broken"},
            ),
            (
                "/api/comms/inbound",
                {"thread_id": "stress-2", "customer_id": "stress", "text": "oil change"},
            ),
            ("/api/events/chaos", {"type": "IOT_BAY_BLOCK", "bay_id": "B5", "delay_minutes": 30}),
            (f"/api/customer/orders/{jid}/reschedule-options", {"customer_id": "stress"}),
            (
                "/api/comms/inbound",
                {
                    "thread_id": "stress-accept",
                    "customer_id": "stress",
                    "text": "Option 1",
                    "job_id": jid,
                    "option": 1,
                    "offer_version": offer["offer_version"],
                },
            ),
            (f"/api/customer/orders/{jid}/cancel", {"customer_id": "stress"}),
        ]
        barrier = Barrier(6)

        def send(item):
            barrier.wait(timeout=5)
            started = time.monotonic()
            response = client.post(item[0], json=item[1])
            return {
                "path": item[0],
                "status": response.status_code,
                "seconds": time.monotonic() - started,
            }

        started = time.monotonic()
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(send, requests))
        elapsed = time.monotonic() - started
        assert elapsed < 5, results
        canceled = results[5]["status"] == 200
        for index, r in enumerate(results):
            allowed = (200, 202, 409, 404) if index == 3 and canceled else (200, 202, 409)
            assert r["status"] in allowed, results
        final = settle(client)
        validate_state(final)
        assert final["state_version"] > initial["state_version"]
        assert all(b > a for a, b in zip(committed_versions, committed_versions[1:], strict=False))
        assert locks == {
            j["id"]: j["locked"] for j in final["jobs"] if j["status"] == "in_progress"
        }
        for index in (0, 1):
            if results[index]["status"] == 202:
                description = requests[index][1]["text"]
                assert any(j.get("description") == description for j in final["jobs"]), results
        for index, result in enumerate(results):
            if result["status"] not in (200, 202):
                continue
            if index == 2:
                assert any(b["bay_id"] == "B5" for b in final["blocks"])
            if index == 4 and not canceled:
                assert any(
                    a["job_id"] == jid and a["start_tick"] == offer["slots"][0]["start_tick"]
                    for a in final["schedule"]["assignments"]
                )
            if index == 5:
                assert next(j for j in final["jobs"] if j["id"] == jid)["status"] == "canceled"
                assert all(a["job_id"] != jid for a in final["schedule"]["assignments"])
        report = {
            "committed_versions": committed_versions,
            "requests": results,
            "elapsed_seconds": elapsed,
            "initial_version": initial["state_version"],
            "final_version": final["state_version"],
            "hard_violations": 0,
            "locked_jobs_unchanged": True,
            "accepted_intakes_retained": True,
        }
        print(json.dumps(report, indent=2))
        return report


def main() -> None:
    os.environ.update(
        LLM_ENABLED="false",
        STATE_STORE="memory",
        TELEGRAM_BOT_TOKEN="",
        TELEGRAM_WEBHOOK_SECRET="",
        TRIAGE_MODEL_DIR="__missing_stress_model__",
    )
    run_stress()


if __name__ == "__main__":
    main()
