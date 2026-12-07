"""Strict structured parts selection; prose and catalog dumps are never extracted."""

import json
from typing import Literal

from pydantic import BaseModel, ConfigDict

from ...adapters.catalog import CATALOG, canonical_part
from ...llm.adapter import LLMAdapter

Part = Literal[
    "oil filter",
    "engine oil",
    "air filter",
    "cabin air filter",
    "drain plug gasket",
    "brake pads",
    "rotors",
    "brake caliper",
    "brake fluid",
    "brake line",
    "tires",
    "shocks and struts",
    "control arm",
    "wheel bearing",
    "tie rod end",
    "coolant hose",
    "water pump",
    "spark plugs",
    "timing belt",
    "radiator",
    "oxygen sensor",
    "valve body",
    "transmission fluid",
    "clutch kit",
    "hv inverter module",
    "charging port assembly",
    "window glass",
    "window regulator",
    "headlight bulb",
    "wiper blades",
    "12v battery",
    "alternator",
    "ac compressor",
    "fuse kit",
]


class PartsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    parts: list[Part]


async def extract_parts(
    adapter: LLMAdapter, symptoms: str, fallback: tuple[str, ...]
) -> tuple[str, ...]:
    """Use offline rule parts; never turn invalid output into a catalog."""
    fallback = tuple(
        dict.fromkeys(canonical_part(p) for p in fallback if canonical_part(p) in CATALOG)
    )
    try:
        result = await adapter.generate(
            PartsResponse,
            "Select only required parts. Return an empty parts list if none apply. "
            "Never repeat the catalog. Catalog: "
            + json.dumps(list(CATALOG))
            + "\nSymptoms: "
            + symptoms,
            lambda: PartsResponse(parts=list(fallback)),
            invalid_fallback=lambda: PartsResponse(parts=[]),
        )
        validated = PartsResponse.model_validate({"parts": result.parts}, strict=True)
        if len(validated.parts) == len(CATALOG):
            return ()
        return tuple(dict.fromkeys(validated.parts))
    except Exception:
        return fallback
