"""Canonical 34-part mock inventory; aliases do not add catalog entries."""

from dataclasses import dataclass


@dataclass(frozen=True)
class PartStock:
    skill: str
    unit_cost: int
    stock_count: int
    source: str
    lead_ticks: int


CATALOG = {
    "oil filter": PartStock("LUBE", 20, 8, "local", 0),
    "engine oil": PartStock("LUBE", 45, 8, "local", 0),
    "air filter": PartStock("LUBE", 25, 8, "local", 0),
    "cabin air filter": PartStock("LUBE", 30, 8, "local", 0),
    "drain plug gasket": PartStock("LUBE", 3, 8, "local", 0),
    "brake pads": PartStock("BRAKES", 100, 8, "local", 0),
    "rotors": PartStock("BRAKES", 250, 0, "sister", 18),
    "brake caliper": PartStock("BRAKES", 180, 8, "local", 0),
    "brake fluid": PartStock("BRAKES", 20, 8, "local", 0),
    "brake line": PartStock("BRAKES", 40, 8, "local", 0),
    "tires": PartStock("SUSPENSION", 200, 8, "local", 0),
    "shocks and struts": PartStock("SUSPENSION", 300, 8, "local", 0),
    "control arm": PartStock("SUSPENSION", 150, 8, "local", 0),
    "wheel bearing": PartStock("SUSPENSION", 100, 8, "local", 0),
    "tie rod end": PartStock("SUSPENSION", 60, 8, "local", 0),
    "coolant hose": PartStock("ENGINE", 60, 8, "local", 0),
    "water pump": PartStock("ENGINE", 300, 0, "sister", 24),
    "spark plugs": PartStock("ENGINE", 50, 8, "local", 0),
    "timing belt": PartStock("ENGINE", 150, 8, "local", 0),
    "radiator": PartStock("ENGINE", 280, 8, "local", 0),
    "oxygen sensor": PartStock("ENGINE", 100, 8, "local", 0),
    "valve body": PartStock("TRANSMISSION", 800, 0, "oem", 288),
    "transmission fluid": PartStock("TRANSMISSION", 65, 8, "local", 0),
    "clutch kit": PartStock("TRANSMISSION", 500, 0, "sister", 18),
    "hv inverter module": PartStock("EV", 2200, 0, "oem", 288),
    "charging port assembly": PartStock("EV", 600, 0, "sister", 18),
    "window glass": PartStock("GENERAL", 120, 8, "local", 0),
    "window regulator": PartStock("GENERAL", 90, 0, "sister", 18),
    "headlight bulb": PartStock("GENERAL", 15, 8, "local", 0),
    "wiper blades": PartStock("GENERAL", 25, 8, "local", 0),
    "12v battery": PartStock("GENERAL", 130, 8, "local", 0),
    "alternator": PartStock("GENERAL", 240, 8, "local", 0),
    "ac compressor": PartStock("GENERAL", 400, 0, "sister", 18),
    "fuse kit": PartStock("GENERAL", 10, 8, "local", 0),
}
ALIASES = {"filters": "oil filter"}


def canonical_part(name: str) -> str:
    """Normalize only explicit known aliases, never match arbitrary prose."""
    normalized = name.strip().lower()
    return ALIASES.get(normalized, normalized)
