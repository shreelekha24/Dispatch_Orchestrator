"""Mock stock lookup; no external inventory calls or invented available parts."""

from dataclasses import dataclass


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
        catalog = {
            "brake pads": ("local", 0, 100),
            "filters": ("local", 0, 20),
            "coolant hose": ("local", 0, 60),
            "tires": ("local", 0, 200),
            "rotors": ("sister", 18, 250),
            "water pump": ("sister", 24, 300),
            "valve body": ("oem", 288, 800),
        }
        rows = []
        for part in dict.fromkeys(parts):
            source, delay, cost = catalog.get(part.lower(), ("oem", 288, 1000))
            rows.append(
                {
                    "part": part,
                    "source": source,
                    "ready_tick": now_tick + delay,
                    "cost": cost,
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
