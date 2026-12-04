"""Closed-set diff narration: only exact solver-derived facts may be emitted."""

import json

from pydantic import BaseModel, ConfigDict

from ...llm.adapter import LLMAdapter


class Explanation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    sentences: list[str]


def clock(tick: int) -> str:
    """Format an actual solver tick without changing its value."""
    minutes = 480 + tick * 5
    return f"{minutes // 60:02}:{minutes % 60:02}"


def facts(diff: dict) -> list[str]:
    """Render the complete vocabulary of allowed factual sentences."""
    output = []
    for a in diff["newly_scheduled"]:
        output.append(
            f"{a['job_id']} scheduled on {a['bay_id']} with {a['tech_id']} "
            f"from {clock(a['start_tick'])} to {clock(a['end_tick'])}."
        )
    for move in diff["moved"]:
        a, old = move["new"], move["old"]
        output.append(
            f"{a['job_id']} moved from {old['bay_id']}/{old['tech_id']} "
            f"at {clock(old['start_tick'])} to {a['bay_id']}/{a['tech_id']} "
            f"from {clock(a['start_tick'])} to {clock(a['end_tick'])}."
        )
    for a in diff["bumped"]:
        output.append(
            f"{a['job_id']} removed from {a['bay_id']}/{a['tech_id']} "
            f"from {clock(a['start_tick'])} to {clock(a['end_tick'])}."
        )
    return output or ["No assignment changes."]


async def explain(adapter: LLMAdapter, diff: dict) -> str:
    """An exact sentence allowlist prevents invented IDs, times and causal claims."""
    allowed = facts(diff)
    try:
        result = await adapter.generate(
            Explanation,
            "Select/order sentences verbatim; invent nothing: " + json.dumps(allowed),
            lambda: Explanation(sentences=allowed),
        )
        if result.sentences and all(sentence in allowed for sentence in result.sentences):
            return " ".join(dict.fromkeys(result.sentences))
    except Exception:
        # Narration must not turn an already committed dispatch into a failed run.
        pass
    return " ".join(allowed)
