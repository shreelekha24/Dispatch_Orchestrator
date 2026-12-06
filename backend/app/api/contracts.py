"""Strict API inputs; event_tick uses five-minute units from 08:00."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Timed(Input):
    event_tick: int | None = Field(default=None, ge=0, le=10000)


class Chaos(Timed):
    type: Literal[
        "URGENT_WALK_IN", "PARTS_DELAY", "NO_SHOW", "JOB_OVERRUN", "TECH_ABSENT", "IOT_BAY_BLOCK"
    ]
    job_id: str | None = None
    tech_id: str | None = None
    bay_id: str | None = None
    delay_minutes: int = Field(default=30, gt=0, le=10080)
    can_move: bool = True
    oem_backorder: bool = False


class TechAction(Timed):
    action: Literal["START", "COMPLETE", "OVERRUN", "ADD_30M_OVERRUN"]
    job_id: str
    tech_id: str | None = None
    delay_minutes: int = Field(default=30, gt=0, le=1440)


class Inbound(Timed):
    channel: Literal["chat", "telegram"] = "chat"
    thread_id: str = Field(min_length=1, max_length=100)
    customer_id: str = Field(min_length=1, max_length=100)
    text: str = Field(min_length=1, max_length=4000)
    vehicle_hint: str | None = None
    job_id: str | None = None
    option: int | Literal["next_day"] | None = None
    offer_version: int | None = Field(default=None, ge=0)


class Decision(Timed):
    decision: Literal["approve", "edit", "reject"]
    modified_parts: list[str] | None = None
    priority_override: Literal["urgent", "waiter", "dropoff"] | None = None


class Policy(Input):
    max_auto_shift_mins: int | None = Field(default=None, ge=0, le=540)
    auto_approve_parts_usd: int | None = Field(default=None, ge=0, le=100000)
    protect_waiter_sla: bool | None = None


class RescheduleRequest(Input):
    customer_id: str = Field(min_length=1, max_length=100)
