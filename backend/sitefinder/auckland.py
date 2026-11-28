"""All Auckland-specific logic lives here (the spec: Auckland only, zone logic in one module). Reads config/sitefinder.yaml; no density rule is hard-coded."""
from __future__ import annotations
from functools import lru_cache
from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = ROOT / "config" / "sitefinder.yaml"

SHORT = {"Residential - Terrace Housing and Apartment Building Zone": "THAB", "Residential - Mixed Housing Urban Zone": "MHU",
         "Residential - Mixed Housing Suburban Zone": "MHS", "Residential - Single House Zone": "SH", "Business - Mixed Use Zone": "Mixed Use",
         "Business - Town Centre Zone": "Town Centre", "Business - Local Centre Zone": "Local Centre", "Business - Metropolitan Centre Zone": "Metro Centre"}

# Where each subdivision/zone rule lives in the AUP (spec 4b: cite the chapter, do not assume). Section refs are re-read from analytics.rules at run time.
SUBDIVISION_CHAPTER = {"default": "AUP(OP) Chapter E38 Subdivision - Urban (activity table E38.4; standards E38.8)"}


@lru_cache
def config() -> dict:
    return yaml.safe_load(CONFIG_PATH.read_text())


def reload() -> dict:
    config.cache_clear(); return config()


def val(entry):
    """Config entries are either plain values or {value, placeholder, source}."""
    return entry.get("value") if isinstance(entry, dict) and "value" in entry else entry


def short(zone: str | None) -> str | None:
    return SHORT.get(zone, zone) if zone else None


def typologies_for_zone(zone: str | None, cfg: dict | None = None) -> list[str]:
    cfg = cfg or config()
    return [k for k, t in cfg["typologies"].items() if zone in t["zones"]]


def subdivision_rule_ref() -> str:
    return SUBDIVISION_CHAPTER["default"]


def assumptions(cfg: dict | None = None) -> list[dict]:
    """Flat list of every assumption used, for printing on reports: name, value, placeholder flag, source."""
    cfg = cfg or config(); out = []
    def walk(prefix, node):
        if isinstance(node, dict) and "value" in node: out.append({"name": prefix, "value": node["value"], "placeholder": bool(node.get("placeholder")), "source": node.get("source")})
        elif isinstance(node, dict):
            for k, v in node.items(): walk(f"{prefix}.{k}" if prefix else k, v)
        else: out.append({"name": prefix, "value": node, "placeholder": prefix.endswith("land_per_unit_m2") or ".land_per_unit_m2." in prefix or prefix.endswith("gfa_per_unit_m2"), "source": "config/sitefinder.yaml"})
    for key in ("gates", "bands", "stress", "feaso_defaults", "expected_land_price", "typologies", "access_deduction_pct"):
        walk(key, cfg.get(key))
    return out
