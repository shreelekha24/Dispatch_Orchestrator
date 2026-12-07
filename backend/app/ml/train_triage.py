"""Train two labor-only quantile boosters; no parts labels or external downloads."""

import argparse
import csv
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from random import Random

import lightgbm as lgb
import numpy as np

from .features import CATEGORIES, FEATURES, SCHEMA, SKILLS, TIERS, vector


def synthetic_rows(count: int = 1200) -> list[dict]:
    """Deterministic synthetic work orders with plausible duration variation."""
    rng = Random(2026)
    rows = []
    base = dict(zip(SKILLS, (30, 65, 95, 105, 160, 90, 35), strict=True))
    for i in range(count):
        skill, category, tier = rng.choice(SKILLS), rng.choice(CATEGORIES), rng.choice(TIERS)
        age, mileage = rng.randint(0, 25), rng.randint(1000, 350000)
        labor = base[skill] * (1 + 0.012 * age + mileage / 2000000)
        labor *= {"routine": 0.85, "noise": 1.1, "fault": 1.2, "overheating": 1.3}[category]
        labor *= rng.lognormvariate(0, 0.22)
        rows.append(
            {
                "opened_at": (datetime(2020, 1, 1, tzinfo=UTC) + timedelta(hours=i)).isoformat(),
                "skill": skill,
                "service_category": category,
                "vehicle_age_years": age,
                "mileage_km": mileage,
                "tier": tier,
                "labor_minutes": round(labor, 2),
            }
        )
    return rows


def train(output: Path, data_path: str | None = None, rows: int = 1200) -> dict:
    """Use configured CSV if present; validate and chronologically hold out 20%."""
    path = data_path if data_path is not None else os.getenv("DATA_PATH", "")
    source = "dataset" if path and Path(path).is_file() else "synthetic"
    if source == "dataset":
        with Path(path).open(encoding="utf-8", newline="") as stream:
            reader = csv.DictReader(stream)
            if set(reader.fieldnames or ()) != set(SCHEMA):
                raise ValueError("CSV columns must exactly match dataset_schema")
            records = list(reader)
    else:
        records = synthetic_rows(rows)
    if len(records) < 50:
        raise ValueError("At least 50 rows are required")

    def timestamp(row: dict) -> datetime:
        value = datetime.fromisoformat(row["opened_at"].replace("Z", "+00:00"))
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)

    records.sort(key=timestamp)
    x = np.asarray([vector(row) for row in records], dtype=float)
    y = np.asarray([float(row["labor_minutes"]) for row in records])
    if not np.all(np.isfinite(y)) or np.any(y <= 0):
        raise ValueError("Labor duration must be finite and positive")
    split = int(len(records) * 0.8)
    if timestamp(records[split - 1]) >= timestamp(records[split]):
        raise ValueError("Training and validation timestamps must not overlap")
    output.mkdir(parents=True, exist_ok=True)
    metrics = {}
    for label, alpha in (("p50", 0.5), ("p80", 0.8)):
        model = lgb.train(
            {
                "objective": "quantile",
                "alpha": alpha,
                "verbosity": -1,
                "num_threads": 1,
                "seed": 2026,
                "deterministic": True,
                "force_col_wise": True,
                "num_leaves": 15,
                "min_data_in_leaf": 10,
            },
            lgb.Dataset(x[:split], label=y[:split], feature_name=FEATURES),
            num_boost_round=50,
        )
        prediction = model.predict(x[split:], num_threads=1)
        residual = y[split:] - prediction
        metrics[label] = {
            "pinball": float(np.mean(np.maximum(alpha * residual, (alpha - 1) * residual))),
            "mae_minutes": float(np.mean(np.abs(residual))),
        }
        model.save_model(str(output / f"{label}.txt"))
    card = {
        "source": source,
        "dataset_schema": SCHEMA,
        "row_count": len(records),
        "features": FEATURES,
        "target": "labor_minutes",
        "parts_model": False,
        "split": {
            "method": "chronological",
            "train_rows": split,
            "validation_rows": len(records) - split,
        },
        "validation": metrics,
        "lightgbm_version": lgb.__version__,
        "inference_defaults": {"vehicle_age_years": 5, "mileage_km": 60000},
        "artifact_bytes": sum((output / f"{q}.txt").stat().st_size for q in ("p50", "p80")),
    }
    if card["artifact_bytes"] >= 5 * 1024 * 1024:
        raise ValueError("Duration boosters exceed the 5 MB artifact budget")
    (output / "model_card.json").write_text(json.dumps(card, indent=2) + "\n", encoding="utf-8")
    return card


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("backend/app/ml/artifacts"))
    parser.add_argument("--rows", type=int, default=1200)
    args = parser.parse_args()
    print(json.dumps(train(args.output, rows=args.rows), indent=2))


if __name__ == "__main__":
    main()
