"""Optional duration artifacts; failure always returns the unchanged rule estimate."""

import json
import math
import os
from dataclasses import replace
from pathlib import Path

from ..agents.nodes.intake import Intake
from ..agents.nodes.triage import Estimate
from .features import FEATURES, vector


class DurationPredictor:
    """Load native text boosters without executable pickle artifacts."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.models = None
        location = Path(path or os.getenv("TRIAGE_MODEL_DIR", "backend/app/ml/artifacts"))
        if not (location / "model_card.json").is_file():
            return
        try:
            import lightgbm as lgb

            card = json.loads((location / "model_card.json").read_text(encoding="utf-8"))
            if card["features"] != FEATURES or card["target"] != "labor_minutes":
                return
            self.models = (
                lgb.Booster(model_file=str(location / "p50.txt")),
                lgb.Booster(model_file=str(location / "p80.txt")),
            )
        except Exception:
            self.models = None

    def predict(self, intake: Intake, estimate: Estimate) -> Estimate:
        """Only replace P50/P80; skill, tier, parts and revenue stay outside ML."""
        if self.models is None:
            return estimate
        try:
            import numpy as np

            text = intake.symptoms.lower()
            category = next((c for c in ("overheating", "noise", "fault") if c in text), "routine")
            # Intake currently has no structured age/mileage: explicit model-card defaults.
            values = vector(
                {
                    "skill": estimate.skill,
                    "service_category": category,
                    "vehicle_age_years": 5,
                    "mileage_km": 60000,
                    "tier": intake.customer_type,
                }
            )
            p50, p80 = [
                float(model.predict(np.asarray([values]), num_threads=1)[0])
                for model in self.models
            ]
            if not math.isfinite(p50 + p80) or min(p50, p80) <= 0:
                return estimate
            p50 = max(1, math.ceil(p50 / 5))
            p80 = max(p50, math.ceil(p80 / 5))
            return replace(estimate, p50=p50, p80=p80)
        except Exception:
            return estimate
