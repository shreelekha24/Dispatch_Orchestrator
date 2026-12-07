"""Mock stock lookup; no external inventory calls or invented available parts."""

from dataclasses import dataclass

from .catalog import CATALOG, canonical_part


@dataclass(frozen=True)
class Inventory:
    ready_tick: int
    cost: int
    gated: bool
    oem: bool
    parts: tuple[dict, ...]


class DMSAdapter:
    """A fixed local/sister/OEM catalog with conservative unknown-part behavior."""

    def lookup(self, parts: tuple[str, ...], now_tick: int) -> Inventory:
        rows = []
        for part in dict.fromkeys(canonical_part(p) for p in parts):
            stock = CATALOG.get(part)
            source, delay, cost = (
                (stock.source, stock.lead_ticks, stock.unit_cost) if stock else ("oem", 288, 1000)
            )
            rows.append(
                {
                    "part": part,
                    "source": source,
                    "ready_tick": now_tick + delay,
                    "cost": cost,
                    "unit_cost": cost,
                    "stock_count": stock.stock_count if stock else 0,
                    "transfer_required": source == "sister",
                }
            )
        return Inventory(
            max([now_tick, *(p["ready_tick"] for p in rows)]),
            sum(p["cost"] for p in rows),
            any(p["source"] != "local" for p in rows),
            any(p["source"] == "oem" for p in rows),
            tuple(rows),
        )
