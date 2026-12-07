"""Duration training and parts extraction stay independent and entirely offline."""

import asyncio
import csv
import json
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest

from backend.app.agents.nodes.intake import Intake
from backend.app.agents.nodes.parts import PartsResponse, extract_parts
from backend.app.agents.nodes.triage import RuleEstimator
from backend.app.llm.adapter import LLMAdapter, LLMSettings
from backend.app.ml.features import SCHEMA
from backend.app.ml.predictor import DurationPredictor
from backend.app.ml.train_triage import synthetic_rows, train


def intake():
    return Intake(
        intent="service", customer_type="waiter", symptoms="brake rotors noise", vehicle=""
    )


def test_synthetic_training_and_prediction(tmp_path):
    card = train(tmp_path, data_path="", rows=160)
    assert card["source"] == "synthetic" and card["row_count"] == 160
    assert card["parts_model"] is False
    assert card["dataset_schema"] == SCHEMA
    assert set(card["validation"]) == {"p50", "p80"}
    assert all(v["pinball"] >= 0 and v["mae_minutes"] >= 0 for v in card["validation"].values())
    assert json.loads((tmp_path / "model_card.json").read_text()) == card
    rule = RuleEstimator().predict(intake())
    result = DurationPredictor(tmp_path).predict(intake(), rule)
    assert 0 < result.p50 <= result.p80
    assert result.parts == rule.parts and result.skill == rule.skill
    assert replace(result, p50=rule.p50, p80=rule.p80) == rule


def test_data_path_csv_and_schema_validation(tmp_path, monkeypatch):
    path = tmp_path / "orders.csv"
    records = synthetic_rows(80)
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(SCHEMA))
        writer.writeheader()
        writer.writerows(reversed(records))
    monkeypatch.setenv("DATA_PATH", str(path))
    card = train(tmp_path / "model")
    assert card["source"] == "dataset" and card["split"]["train_rows"] == 64
    path.write_text("parts,labor_minutes\nrotors,50\n")
    with pytest.raises(ValueError, match="columns"):
        train(tmp_path / "invalid")


def test_missing_failed_and_crossed_predictions_fall_back_or_snap(tmp_path):
    rule = RuleEstimator().predict(intake())
    predictor = DurationPredictor(tmp_path)
    assert predictor.predict(intake(), rule) == rule

    class Model:
        def __init__(self, value):
            self.value = value

        def predict(self, *args, **kwargs):
            return np.array([self.value])

    predictor.models = (Model(32), Model(21))
    result = predictor.predict(intake(), rule)
    assert result.p50 == result.p80 == 7
    predictor.models = (Model(float("nan")), Model(10))
    assert predictor.predict(intake(), rule) == rule
    predictor.models = (object(), object())
    assert predictor.predict(intake(), rule) == rule


def test_parts_schema_matches_catalog_and_duration_never_selects_parts(tmp_path):
    from backend.app.adapters.dms import CATALOG

    assert set(PartsResponse.model_json_schema()["properties"]["parts"]["items"]["enum"]) == set(
        CATALOG
    )

    class Adapter:
        async def generate(self, schema, prompt, fallback, **kwargs):
            return schema(parts=["water pump"])

    parts = asyncio.run(extract_parts(Adapter(), "rotors", ("rotors",)))
    assert parts == ("water pump",)
    rule = replace(RuleEstimator().predict(intake()), parts=parts)
    assert DurationPredictor(tmp_path).predict(intake(), rule).parts == ("water pump",)
    disabled = LLMAdapter(LLMSettings(enabled=False))
    assert asyncio.run(extract_parts(disabled, "rotors", ("rotors",))) == ("rotors",)

    class Invalid:
        async def generate(self, *args):
            return SimpleNamespace(parts=["invented part"])

    assert asyncio.run(extract_parts(Invalid(), "rotors", ("rotors",))) == ("rotors",)


def test_graph_combines_model_duration_with_llm_parts(tmp_path):
    from unittest.mock import AsyncMock

    from backend.app.agents.graph import Workflow

    class Adapter:
        async def generate(self, schema, prompt, fallback, **kwargs):
            return schema(parts=["water pump"])

    workflow = Workflow(Adapter(), lambda _: None, AsyncMock(), AsyncMock())

    class Predictor:
        def predict(self, intake, estimate):
            return replace(estimate, p50=9, p80=15)

    workflow.duration_predictor = Predictor()
    result = asyncio.run(workflow.triage({"approval_id": "test", "facts": [intake().model_dump()]}))
    assert result["estimates"][0]["parts"] == ("water pump",)
    assert result["estimates"][0]["p50"] == 9
    assert result["estimates"][0]["p80"] == 15


def test_missing_csv_uses_synthetic_source(tmp_path):
    card = train(tmp_path / "model", data_path=str(tmp_path / "missing.csv"), rows=60)
    assert card["source"] == "synthetic"
