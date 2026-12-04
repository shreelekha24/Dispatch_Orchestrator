"""Schema-bound language intake with mandatory safety keyword overrides."""

from typing import Literal

from pydantic import BaseModel, ConfigDict

from ...llm.adapter import LLMAdapter

SAFETY = ("overheating", "no brakes", "no start", "high-voltage", "high voltage", "smoking")


class Intake(BaseModel):
    """Only these language facts may influence deterministic triage."""

    model_config = ConfigDict(extra="forbid", strict=True)
    intent: Literal["service", "reschedule"]
    customer_type: Literal["urgent", "waiter", "dropoff"]
    symptoms: str
    vehicle: str


def keywords(text: str, vehicle: str = "") -> Intake:
    """Unknown language defaults to a conservative engine inspection."""
    lower = text.lower()
    tier = (
        "urgent"
        if any(word in lower for word in SAFETY)
        else ("waiter" if "wait" in lower else "dropoff")
    )
    return Intake(intent="service", customer_type=tier, symptoms=text, vehicle=vehicle)


async def extract(adapter: LLMAdapter, text: str, vehicle: str = "") -> Intake:
    """LLM failure cannot disable a safety-critical classification."""
    result = await adapter.generate(
        Intake,
        f"Extract service intent and symptoms from: {text}\nVehicle hint: {vehicle}",
        lambda: keywords(text, vehicle),
    )
    if any(word in text.lower() for word in SAFETY):
        return result.model_copy(update={"customer_type": "urgent", "symptoms": text})
    return result
