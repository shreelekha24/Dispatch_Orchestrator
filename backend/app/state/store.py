"""Contracts for atomic, versioned shop storage."""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from ..solver.models import Assignment, BayBlock, Shop, SolveResult


@dataclass
class Snapshot:
    """Owned copy of live inputs and the last published plan."""

    shop: Shop
    result: SolveResult | None = None
    solving: bool = False
    policy: dict = field(
        default_factory=lambda: {
            "max_auto_shift_mins": 15,
            "auto_approve_parts_usd": 500,
            "protect_waiter_sla": True,
        }
    )
    threads: dict = field(default_factory=dict)
    messages: list = field(default_factory=list)
    error: dict | None = None
    history: list[Assignment] = field(default_factory=list)
    committed_blocks: tuple[BayBlock, ...] = ()
    offers: dict[str, dict] = field(default_factory=dict)
    deferred: dict[str, dict] = field(default_factory=dict)
    bookings: dict[str, Assignment] = field(default_factory=dict)
    customers: dict[str, dict] = field(default_factory=dict)
    archived_orders: dict[str, dict] = field(default_factory=dict)


class StateStore(Protocol):
    """Mutations and compare-and-commit must be atomic."""

    async def read(self) -> Snapshot: ...
    async def update_policy(self, values: dict) -> Snapshot: ...
    async def close_order(self, version: int, job_id: str, status: str) -> Snapshot | None: ...
    async def save_offer(self, version: int, customer_id: str, offer: dict) -> Snapshot | None: ...
    async def update(self, change: Callable[[Snapshot], None]) -> Snapshot: ...
    async def commit(self, version: int, result: SolveResult) -> Snapshot | None: ...
    async def promote(self, version: int, candidate: Snapshot) -> Snapshot | None: ...
    async def touch_debounce(self) -> None: ...
    async def debounce_remaining(self) -> float: ...
    async def save_threads(self, threads: dict) -> None: ...
    async def load_threads(self) -> dict: ...
    async def close(self) -> None: ...
