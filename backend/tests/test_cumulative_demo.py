"""Cumulative showcase, canonical catalog and archived-order lifecycle regressions."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient

from backend.app.adapters.catalog import CATALOG
from backend.app.adapters.dms import DMSAdapter
from backend.app.agents.nodes.intake import keywords
from backend.app.agents.nodes.parts import extract_parts
from backend.app.agents.nodes.triage import RuleEstimator
from backend.app.llm.adapter import LLMAdapter, LLMSettings
from backend.app.main import create_app
from backend.app.state.memory import InMemoryStateStore
from backend.app.state.redis_store import RedisStateStore
from backend.app.state.seed import load_seed
from backend.tests.test_state_stores import FakeRedis
from benchmarks.stress_concurrency import run_stress
from scripts.run_demo import call, run_demo


@pytest.mark.parametrize(
    "text,parts",
    [
        ("my car window is broken", ("window glass",)),
        ("headlight is broken", ("headlight bulb",)),
        ("unrecognizable xyz", ()),
    ],
)
def test_general_triage(text, parts):
    result = RuleEstimator().predict(keywords(text))
    assert result.skill == "GENERAL" and result.parts == parts
    assert bool(result.review_note) == (not parts)
    assert len(CATALOG) == 34
    assert DMSAdapter().lookup(("filters", "oil filter"), 30).cost == 20


@pytest.mark.parametrize(
    "content,expected",
    [
        ("I cannot diagnose. Parts include rotors, water pump and headlight bulb.", ()),
        ('{"parts":["headlight bulb"]}', ("headlight bulb",)),
    ],
)
def test_parts_parser_never_extracts_names_from_prose(content, expected):
    create = AsyncMock(
        return_value=SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=content))]
        )
    )
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    adapter = LLMAdapter(
        LLMSettings(enabled=True, api_key="mock", model="mock"), Mock(return_value=client)
    )
    assert asyncio.run(extract_parts(adapter, "headlight broken", ("headlight bulb",))) == expected


@pytest.mark.parametrize("redis", [False, True])
def test_description_cancel_and_followup(redis):
    store = RedisStateStore(load_seed(), FakeRedis()) if redis else InMemoryStateStore(load_seed())
    with TestClient(create_app(store=store)) as client:
        report = run_demo(client, 0)
        assert report["hard_violations"] == 0
        state = call(client, "GET", "/api/shop/state")
        canceled = next(j for j in state["jobs"] if j["status"] == "canceled")
        assert canceled["description"] == "my car window is broken"
        assert canceled["id"] not in state["offers"]
        assert canceled["id"] not in {a["job_id"] for a in state["schedule"]["assignments"]}
        assert any(
            t.get("review", {}).get("description") == canceled["description"]
            for t in state["threads"].values()
        )
        assert any(
            m.get("status") == "followup_confirmed" and m.get("customer_id") == "demo-customer"
            for m in state["messages"]
        )
        assert (
            client.post(
                f"/api/customer/orders/{canceled['id']}/cancel", json={"customer_id": "wrong"}
            ).status_code
            == 404
        )
        assert (
            client.post(
                f"/api/customer/orders/{canceled['id']}/cancel",
                json={"customer_id": "demo-customer"},
            ).status_code
            == 409
        )


def test_stress_six_in_five_seconds():
    assert run_stress()["elapsed_seconds"] < 5
