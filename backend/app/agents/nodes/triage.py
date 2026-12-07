"""Deterministic estimator interface; future ML can replace this rule table."""

import re
from dataclasses import dataclass
from typing import Protocol

from ...solver.models import BayType
from .intake import Intake


@dataclass(frozen=True)
class Estimate:
    """Synthetic engineering estimates, in five-minute ticks."""

    p50: int
    p80: int
    skill: str
    bay_type: BayType
    parts: tuple[str, ...]
    revenue: int
    review_note: str = ""


class Estimator(Protocol):
    def predict(self, intake: Intake) -> Estimate: ...


class RuleEstimator:
    """Stable ordered rules; these values are not trained ML predictions."""

    def predict(self, intake: Intake) -> Estimate:
        text = intake.symptoms.lower()
        if not any(
            word in text
            for word in (
                "high voltage",
                "high-voltage",
                "ev ",
                "electric vehicle",
                "valve body",
                "transmission",
                "engine",
                "overheat",
                "smoking",
                "brake",
            )
        ):
            general = (
                (("window", "windshield"), ("window glass",)),
                (("headlight", "taillight", "tail light", "bulb"), ("headlight bulb",)),
                (("wiper",), ("wiper blades",)),
                (("battery",), ("12v battery",)),
                (("alternator",), ("alternator",)),
                (("air conditioning", "a/c"), ("ac compressor",)),
                (("fuse", "horn"), ("fuse kit",)),
                (("mirror", "starter", "door lock", "glass", "body"), ()),
            )
            if re.search(r"\bac\b", text):
                return Estimate(6, 10, "GENERAL", "STANDARD", ("ac compressor",), 150)
            for words, parts in general:
                if any(word in text for word in words):
                    return Estimate(3, 6, "GENERAL", "STANDARD", parts, 75)
        rules = (
            (
                ("valve body", "transmission"),
                Estimate(18, 24, "TRANSMISSION", "HEAVY_LIFT", ("valve body",), 900),
            ),
            (("water pump",), Estimate(12, 18, "ENGINE", "STANDARD", ("water pump",), 450)),
            (("rotor",), Estimate(10, 14, "BRAKES", "STANDARD", ("rotors",), 400)),
            (("brake",), Estimate(8, 12, "BRAKES", "STANDARD", ("brake pads",), 300)),
            (
                ("ev ", "electric vehicle", "charger", "voltage"),
                Estimate(8, 12, "EV", "EV_CHARGER", (), 400),
            ),
            (
                ("overheat", "smoking", "coolant"),
                Estimate(8, 12, "ENGINE", "STANDARD", ("coolant hose",), 350),
            ),
            (("engine", "no start"), Estimate(6, 8, "ENGINE", "STANDARD", (), 200)),
            (
                ("suspension", "wheel bearing", "axle"),
                Estimate(10, 16, "SUSPENSION", "STANDARD", (), 250),
            ),
            (
                (
                    "headlight",
                    "taillight",
                    "tail light",
                    "bulb",
                    "wiper",
                    "mirror",
                    "battery",
                    "fuse",
                    "horn",
                ),
                Estimate(3, 6, "GENERAL", "STANDARD", (), 50),
            ),
            (("oil", "filter", "lube"), Estimate(4, 6, "LUBE", "STANDARD", ("oil filter",), 80)),
            (("tire",), Estimate(4, 6, "LUBE", "STANDARD", ("tires",), 100)),
        )
        return next(
            (value for words, value in rules if any(w in text for w in words)),
            Estimate(
                3,
                6,
                "GENERAL",
                "STANDARD",
                (),
                50,
                "Unrecognized symptoms: general inspection requires manager review",
            ),
        )
