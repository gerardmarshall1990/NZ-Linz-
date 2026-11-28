"""Gates, flags, yield and proposals for one candidate site. Pure functions over a site record (a dict), so they are testable without the database.

Site record keys (anything missing or None is treated as UNVERIFIED, never as a pass):
  parcel_ids, address, suburb, area_m2, zone_name, zone_share, overlays [names], flood_plain, flood_prone, flood_sensitive, flood_cover_pct,
  overland_flow (bool), coastal_inundation, landslide_susceptibility (1-5), titles [{title_no, type, estate_description}], road_frontage_m,
  access_lot_share (bool), legal_access_confirmed (True/False/None, from an imported title search), pc120_depends, pc120_proposed_zone,
  pc120_zone_differs, assemblage {group_id, parcel_count, owner_count_known, multiple_titles}, whole_complex (bool), listing {asking_price, source},
  rating_valuation {land_value, capital_value, source}, min_lot_m2 {value, section_ref, owner_verified} (from analytics.rules)
"""
from __future__ import annotations
import math
from dataclasses import replace
from . import auckland, feaso

UNVERIFIED = "unverified"


def _g(gate, result, reason): return {"gate": gate, "result": result, "reason": reason}
def _f(flag, severity, reason): return {"flag": flag, "severity": severity, "reason": reason}


# ---- gates (reject with a one-line reason) ----------------------------------------------------------------------------------------------

def gates(site: dict, cfg: dict | None = None) -> list[dict]:
    cfg = cfg or auckland.config(); G = cfg["gates"]; out = []
    z = site.get("zone_name")
    if not z: out.append(_g("zone", UNVERIFIED, "zone not found for this parcel"))
    elif z not in G["target_zones"]: out.append(_g("zone", "REJECT", f"zone {z} is not a target zone ({', '.join(auckland.short(x) for x in G['target_zones'])})"))
    else: out.append(_g("zone", "PASS", f"zone {auckland.short(z)}"))

    a, mn = site.get("area_m2"), auckland.val(G["min_site_m2"])
    if a is None: out.append(_g("area", UNVERIFIED, "parcel area unknown"))
    elif a < mn: out.append(_g("area", "REJECT", f"site area {a:,.0f} m2 is below the {mn:,.0f} m2 minimum"))
    else: out.append(_g("area", "PASS", f"site area {a:,.0f} m2"))

    fr, share, legal = site.get("road_frontage_m"), site.get("access_lot_share"), site.get("legal_access_confirmed")
    if legal is False: out.append(_g("access", "REJECT", "imported title search shows no legal access (landlocked)"))
    elif fr is None: out.append(_g("access", UNVERIFIED, "road frontage not computed"))
    elif fr > 0: out.append(_g("access", "PASS", f"about {fr:,.1f} m of road frontage (from LINZ road parcels)"))
    elif share: out.append(_g("access", "PASS", "no direct road frontage; access via a shared access lot on the title"))
    else: out.append(_g("access", UNVERIFIED, "no road frontage found: access by right-of-way easement possible but needs the title documents"))

    mn_share = auckland.val(G["blocking_min_share"]); shares = site.get("overlay_shares") or {}
    present = [o for o in (site.get("overlays") or []) if o in G["blocking_overlays"]]
    unknown_share = [o for o in present if shares.get(o) is None]
    blocking = [o for o in present if (shares.get(o) or 0) >= mn_share]
    if site.get("overlays") is None: out.append(_g("overlays", UNVERIFIED, "overlays not checked"))
    elif blocking: out.append(_g("overlays", "REJECT", "major overlay blocks development: " + ", ".join(f"{o} ({shares[o]:.0%} of site)" for o in blocking)))
    elif unknown_share: out.append(_g("overlays", UNVERIFIED, f"major overlay present, share of site not computed: {', '.join(unknown_share)}"))
    else: out.append(_g("overlays", "PASS", "no blocking overlay" + (" (partial overlap flagged)" if present else "")))

    types = [t.get("type") for t in (site.get("titles") or []) if t.get("type")]
    bad = sorted({t for t in types if t in G["reject_title_types"]})
    single = (site.get("assemblage") or {}).get("parcel_count", 1) == 1
    if not types: out.append(_g("title", UNVERIFIED, "title type not found"))
    elif single and types.count("Freehold") >= 2 and "Cross lease" not in types:
        out.append(_g("title", "REJECT", f"shared access or common lot: {types.count('Freehold')} freehold titles each hold a share of this parcel"))
    elif bad and not site.get("whole_complex"): out.append(_g("title", "REJECT", f"title is {' / '.join(bad)} (import as a whole-complex candidate to override)"))
    else: out.append(_g("title", "PASS", f"title type {', '.join(sorted(set(types)))}"))
    return out


def rejected(gs: list[dict]) -> bool: return any(g["result"] == "REJECT" for g in gs)


# ---- flags (do not reject) ----------------------------------------------------------------------------------------------------------------

def flags(site: dict, cfg: dict | None = None) -> list[dict]:
    cfg = cfg or auckland.config(); G = cfg["gates"]; out = []
    pct = site.get("flood_cover_pct")
    for key, label in (("flood_plain", "1% AEP flood plain"), ("flood_prone", "flood-prone area"), ("flood_sensitive", "flood-sensitive area"), ("coastal_inundation", "coastal inundation (1% AEP + 1 m)")):
        if site.get(key): out.append(_f(key, "high", f"site is in a {label}" + (f" ({pct:.0f}% of site in flood layers)" if pct is not None and key == "flood_plain" else "")))
        elif site.get(key) is None: out.append(_f(key, "unverified", f"{label} not checked"))
    if site.get("overland_flow"):
        ln = site.get("overland_flow_m")
        out.append(_f("overland_flow", "high", "an overland flow path crosses the site (Auckland Council layer)" + (f": about {ln:.0f} m of path inside the site" if ln is not None else "")))
    elif site.get("overland_flow") is None: out.append(_f("overland_flow", "unverified", "overland flow paths not checked"))
    shares = site.get("overlay_shares") or {}
    for o in site.get("overlays") or []:
        if o in G["blocking_overlays"]:
            sh = shares.get(o)
            if sh is not None and sh < auckland.val(G["blocking_min_share"]): out.append(_f("overlay_partial", "medium", f"partial overlap: {o} covers {sh:.0%} of the site"))
            continue
        sev = "medium" if ("Heritage" in o or "Special Character" in o or "Viewshaft" in o) else "low"
        out.append(_f("overlay", sev, f"overlay: {o}" + ("; existing buildings may be heritage/character" if ("Heritage" in o or "Character" in o) else "; may limit height" if "Viewshaft" in o else "")))
    ls = site.get("landslide_susceptibility")
    if ls is not None and ls >= 4: out.append(_f("landslide", "medium", f"large-scale landslide susceptibility {ls}/5 (regional model, coarse)"))
    types = {t.get("type") for t in (site.get("titles") or [])}
    if "Cross lease" in types: out.append(_f("cross_lease", "medium", f"cross lease: {len(site.get('titles') or [])} titles share the land; every flat owner must agree"))
    asm = site.get("assemblage") or {}
    if asm.get("parcel_count", 1) > 1 and asm.get("multiple_titles"): out.append(_f("assemblage_owners", "medium", f"assemblage of {asm['parcel_count']} parcels on different titles: likely several owners to approach"))
    a, fp = site.get("area_m2"), site.get("total_footprint_m2")
    if a and fp is not None:
        cov = fp / a * 100
        if cov >= auckland.val(cfg["existing_coverage_flag_pct"]) or fp >= auckland.val(cfg["existing_footprint_flag_m2"]):
            out.append(_f("existing_buildings", "medium", f"existing buildings cover {cov:.0f}% of the site ({fp:,.0f} m2 footprint, {site.get('building_count') or 0} buildings): price likely well above land value"))
    if a and a >= auckland.val(cfg["large_site_m2"]):
        out.append(_f("large_site", "medium", f"masterplan-scale site ({a / 10000:.1f} ha): the area-based yield is not a credible estimate; needs a designer"))
    if site.get("zone_share") is not None and site["zone_share"] < 0.9: out.append(_f("split_zone", "low", f"only {site['zone_share']:.0%} of the site is in its main zone"))
    if site.get("pc120_depends"):
        pz = site.get("pc120_proposed_zone")
        out.append(_f("pc120", "medium", "affected by Plan Change 120 (notified, not operative)" + (f": proposed zone {pz}" if pz and site.get("pc120_zone_differs") else "")))
    out.append(_f("infrastructure", "unverified", "wastewater, stormwater and water capacity unverified (no public capacity data; Watercare letter needed)"))
    out.append(_f("contamination", "unverified", "contaminated land (HAIL) unverified: no open register; check the LIM / council HAIL search"))
    out.append(_f("slope", "unverified", "slope not computed (elevation data not loaded)"))
    if cfg.get("consent_history_check"):   # spec 7c, default OFF. Flags only; never infers owner intentions.
        out.append(_f("consent_history", "unverified", "consent history not checked: no lawful machine-readable Auckland Council consent register identified (only a 2018 snapshot layer)"))
    if site.get("road_frontage_m") == 0 and not site.get("access_lot_share") and site.get("legal_access_confirmed") is None:
        out.append(_f("access", "high", "no road frontage found: confirm right-of-way easement on the title"))
    return out


# ---- yield (rough estimate; a designer refines it) ----------------------------------------------------------------------------------------

def net_area(site: dict, units: int, cfg: dict) -> float:
    a = site["area_m2"]
    return a * (1 - auckland.val(cfg["access_deduction_pct"]) / 100) if units > 2 else a


def yields(site: dict, cfg: dict | None = None) -> dict:
    """Per typology allowed by the zone: low/base/high units or lots. Low case also removes the flooded share of the site."""
    cfg = cfg or auckland.config(); out = {}
    z, a = site.get("zone_name"), site.get("area_m2")
    if not z or a is None: return {}
    flooded = (site.get("flood_cover_pct") or 0) / 100
    for key in auckland.typologies_for_zone(z, cfg):
        t = cfg["typologies"][key]
        if key == "subdivision_lots":
            r = site.get("min_lot_m2") or {}
            if not r.get("value"):
                out[key] = {"status": UNVERIFIED, "reason": f"minimum lot size not loaded from the rules corpus for {auckland.short(z)}; see {auckland.subdivision_rule_ref()}"}
                continue
            m = r["value"]; gross = math.floor(a / m)
            base = math.floor(net_area(site, gross, cfg) / m)
            low = math.floor(net_area(site, gross, cfg) * (1 - flooded) / m)
            out[key] = {"status": "estimate", "low": low, "base": base, "high": gross, "unit": "lots", "basis": f"min net site area {m:g} m2 ({r.get('section_ref')}{'' if r.get('owner_verified') else ', not yet confirmed by you'})",
                        "rule_chapter": auckland.subdivision_rule_ref()}
            continue
        if a < t.get("min_site_m2", 0):
            out[key] = {"status": "not_proposed", "reason": f"site under {t['min_site_m2']:,} m2 for {t['label'].lower()}"}; continue
        lpu = t["land_per_unit_m2"].get(z)
        if not lpu: out[key] = {"status": UNVERIFIED, "reason": f"no land-per-unit figure for {z}"}; continue
        def n(per, extra=0.0):
            g = math.floor(a * (1 - extra) / per)
            return math.floor(net_area(site, g, cfg) * (1 - extra) / per)
        out[key] = {"status": "estimate", "low": n(lpu["low"], flooded), "base": n(lpu["base"]), "high": n(lpu["high"]), "unit": "units",
                    "gfa_per_unit_m2": t["gfa_per_unit_m2"], "basis": f"land per unit {lpu['low']}/{lpu['base']}/{lpu['high']} m2 (placeholder screening figure)", "placeholder": True}
    return out


# ---- proposals: what can be done here ---------------------------------------------------------------------------------------------------

def comparable(site: dict, typology: str, cfg: dict) -> dict | None:
    rows = [c for c in cfg.get("comparables") or [] if c.get("typology") == typology and (c.get("suburb") or "").lower() == (site.get("suburb") or "").lower()]
    return max(rows, key=lambda c: str(c.get("date"))) if rows else None


def base_inputs(cfg: dict, overrides: dict | None = None) -> tuple[feaso.Inputs, list[str]]:
    """Feaso defaults from config, then the user's overrides. Returns the inputs and the names of placeholders that were used."""
    vals, placeholders = {}, []
    for k, e in (cfg.get("feaso_defaults") or {}).items():
        v = auckland.val(e)
        if v is not None:
            vals[k] = v
            if isinstance(e, dict) and e.get("placeholder"): placeholders.append(k)
    for k, v in (overrides or {}).items():
        if v is not None:
            vals[k] = v
            if k in placeholders: placeholders.remove(k)
    known = set(feaso.Inputs.__dataclass_fields__)
    return feaso.Inputs(**{k: v for k, v in vals.items() if k in known}), placeholders


def expected_land_price(site: dict, cfg: dict) -> tuple[float | None, str | None]:
    lst = site.get("listing") or {}
    if lst.get("asking_price"): return lst["asking_price"], f"asking price ({lst.get('source') or 'listing'})"
    rv, f = (site.get("rating_valuation") or {}).get("capital_value"), auckland.val(cfg["expected_land_price"]["rating_valuation_factor"])
    if rv and f: return rv * f, f"rating valuation x {f} ({site['rating_valuation'].get('source')})"
    return None, None


def proposals(site: dict, ylds: dict, fl: list[dict], cfg: dict | None = None, overrides: dict | None = None) -> list[dict]:
    """For each typology with a yield: GDV, residual land value, headroom, key constraint. Ranked best first (by RLV, then base yield)."""
    cfg = cfg or auckland.config(); out = []
    elp, elp_src = expected_land_price(site, cfg)
    high_flags = [f for f in fl if f["severity"] == "high"]
    for key, y in ylds.items():
        t = cfg["typologies"][key]
        p = {"typology": key, "label": t["label"], "yield": y, "gdv_gross": None, "rlv": None, "headroom": None, "band": UNVERIFIED, "needs_input": [], "placeholders": []}
        if y.get("status") != "estimate" or y["base"] < 1:
            p["key_constraint"] = y.get("reason") or "base yield under 1"; out.append(p); continue
        comp = comparable(site, key, cfg)
        ov = dict(overrides or {}); ov["units"] = y["base"]
        if key != "subdivision_lots": ov.setdefault("gfa_per_unit_m2", y.get("gfa_per_unit_m2"))
        else: ov.setdefault("build_cost_per_unit", 0)          # vacant lots: no building; civil works sit in infrastructure_per_lot
        if comp:
            ov["sale_price_per_unit"] = comp["price"]; p["sale_price_source"] = f"{comp.get('source')} ({comp.get('date')})"
            if comp.get("placeholder"): p.setdefault("_extra_ph", []).append("sale_price_per_unit")
        inp, ph = base_inputs(cfg, ov)
        p["placeholders"] = ph + (["land_per_unit_m2"] if y.get("placeholder") else []) + p.pop("_extra_ph", [])
        p["inputs"] = {k: getattr(inp, k) for k in feaso.Inputs.__dataclass_fields__}
        miss = inp.missing()
        if miss:
            p["needs_input"] = miss; p["key_constraint"] = "needs input: " + ", ".join(miss)
            out.append(p); continue
        gross, _ = feaso.revenue(inp); p["gdv_gross"] = gross
        r = feaso.residual_land_value(inp)
        p["rlv"] = r["rlv"]; p["rlv_reason"] = r["reason"]
        h = feaso.headroom(r["rlv"], elp, elp_src); p["headroom"] = h["headroom"]; p["headroom_status"] = h["status"]
        land = elp if elp is not None else (r["rlv"] if r["rlv"] is not None else 0.0)
        p["breakeven_sale_price"] = feaso.breakeven_sale_price(inp, land)
        if land is not None:
            ev = feaso.evaluate(inp, land); p["feaso"] = ev; p["band"] = feaso.band(ev["margin_on_gdv"])
            p["stress"] = feaso.stress(inp, land, cfg["stress"])
            if p["band"].startswith("OUTLIER"): p["margin_drivers"] = feaso.margin_drivers(inp, land)[:3]
            p["land_basis"] = elp_src or ("land at residual land value (no asking price or valuation)" if r["rlv"] is not None else "land at $0: no positive residual land value")
        p["inputs"] = {k: getattr(inp, k) for k in feaso.Inputs.__dataclass_fields__}
        p["key_constraint"] = high_flags[0]["reason"] if high_flags else (f"yield basis: {y['basis']}")
        out.append(p)
    out.sort(key=lambda p: (p["rlv"] is not None, p["rlv"] or 0, p.get("gdv_gross") is not None, (p["yield"].get("base") or 0)), reverse=True)
    return out


def score(gs: list[dict], fl: list[dict], props: list[dict]) -> tuple[float | None, str]:
    """Rank score and its reason. Rejected sites have no score."""
    if rejected(gs): return None, "rejected: " + "; ".join(g["reason"] for g in gs if g["result"] == "REJECT")
    head = props[0] if props else None
    high = sum(f["severity"] == "high" for f in fl); unv = sum(g["result"] == UNVERIFIED for g in gs)
    if head and head.get("headroom") is not None: base, why = head["headroom"], f"headroom ${head['headroom']:,.0f} on {head['label'].lower()}"
    elif head and head.get("rlv") is not None: base, why = head["rlv"], f"residual land value ${head['rlv']:,.0f} on {head['label'].lower()} (no expected price)"
    elif head and head.get("breakeven_sale_price"):
        base, why = 1e12 / head["breakeven_sale_price"] / 1000, f"no positive residual land value; break-even ${head['breakeven_sale_price']:,.0f} per unit ({head['label'].lower()}, lower ranks higher)"
    elif head and head["yield"].get("base"):
        cap = auckland.val(auckland.config().get("rank_yield_cap", 50)) or 50; y = head["yield"]["base"]
        base, why = float(min(y, cap)) / 100, f"no sale price for this suburb/typology; base yield {y} {head['yield']['unit']} ({head['label'].lower()}){f', ranked as {cap} (cap)' if y > cap else ''}; feaso needs input"
    else: return 0.0, "no proposable typology"
    s = base * (0.75 ** high) * (0.9 ** unv)
    return s, f"{why}; {high} high-severity flag(s) (x0.75 each), {unv} unverified gate(s) (x0.9 each)"
