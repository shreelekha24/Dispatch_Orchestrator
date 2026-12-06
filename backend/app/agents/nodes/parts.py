"""Validated language-model parts extraction, independent of duration prediction."""

import json
from typing import Literal

from pydantic import BaseModel, ConfigDict

from ...adapters.dms import CATALOG
from ...llm.adapter import LLMAdapter

Part = Literal[
    "brake pads", "filters", "coolant hose", "tires", "rotors", "water pump", "valve body"
]


class PartsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    parts: list[Part]


async def extract_parts(
    adapter: LLMAdapter, symptoms: str, fallback: tuple[str, ...]
) -> tuple[str, ...]:
    """A missing key, disabled LLM or invalid catalog entry selects deterministic parts."""
    try:
        result = await adapter.generate(
            PartsResponse,
            "Extract required parts only from this catalog: "
            + json.dumps(list(CATALOG))
            + "\nSymptoms: "
            + symptoms,
            lambda: PartsResponse(parts=list(fallback)),
        )
        if any(part not in CATALOG for part in result.parts):
            return fallback
        return tuple(dict.fromkeys(result.parts))
    except Exception:
        return fallback
