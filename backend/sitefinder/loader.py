"""Build site records (screen.py's input) from core.sites + raw LINZ/Council tables. One query per site; a site may be several touching
parcels (an assemblage). Anything that cannot be read is None (= unverified). Every field gets a confidence entry with its source."""
from __future__ import annotations
import datetime as dt
import re
from backend.app.db import conn
from . import auckland

SITE_SQL = """
WITH p AS (SELECT * FROM core.sites WHERE parcel_id = ANY(%(ids)s)),
u AS (SELECT ST_Multi(ST_Union(geom))::geometry(MultiPolygon,2193) AS geom FROM p),
z AS (SELECT zone_name, sum(area_m2) a FROM p GROUP BY 1 ORDER BY 2 DESC NULLS LAST LIMIT 1),
roads AS (SELECT ST_Union(r.geom) g FROM raw.linz_parcels r, u WHERE r.parcel_intent = 'Road' AND r.geom && ST_Expand(u.geom, 1) AND ST_DWithin(r.geom, u.geom, 0.5))
SELECT (SELECT array_agg(parcel_id ORDER BY parcel_id) FROM p) AS parcel_ids,
       (SELECT string_agg(DISTINCT NULLIF(address,''), '; ') FROM p) AS address,
       (SELECT min(NULLIF(suburb,'')) FROM p) AS suburb,
       (SELECT sum(area_m2)::float FROM p) AS area_m2,
       (SELECT zone_name FROM z) AS zone_name,
       (SELECT sum(CASE WHEN zone_name = (SELECT zone_name FROM z) THEN area_m2 * coalesce(zone_share,1) ELSE 0 END) / NULLIF(sum(area_m2),0) FROM p)::float AS zone_share,
       (SELECT array_agg(DISTINCT o ORDER BY o) FROM p, unnest(overlays) o) AS overlays,
       (SELECT bool_or(flood_plain) FROM p) AS flood_plain, (SELECT bool_or(flood_prone) FROM p) AS flood_prone,
       (SELECT bool_or(flood_sensitive) FROM p) AS flood_sensitive, (SELECT bool_or(coastal_inundation) FROM p) AS coastal_inundation,
       (SELECT (sum(area_m2 * coalesce(flood_cover_pct,0)) / NULLIF(sum(area_m2),0))::float FROM p) AS flood_cover_pct,
       (SELECT max(landslide_susceptibility) FROM p) AS landslide_susceptibility,
       (SELECT sum(building_count)::int FROM p) AS building_count, (SELECT sum(total_footprint_m2)::float FROM p) AS total_footprint_m2,
       (SELECT bool_or(pc120_depends) FROM p) AS pc120_depends, (SELECT min(pc120_proposed_zone) FROM p) AS pc120_proposed_zone,
       (SELECT bool_or(pc120_zone_differs) FROM p) AS pc120_zone_differs,
       (SELECT array_agg(DISTINCT trim(t)) FROM p, unnest(string_to_array(titles_raw, ',')) t) AS title_nos,
       (SELECT CASE WHEN (SELECT g FROM roads) IS NULL THEN 0 ELSE ST_Length(ST_Intersection(ST_Boundary(u.geom), ST_Buffer((SELECT g FROM roads), 0.5)))::float END FROM u) AS road_frontage_m,
       (SELECT ST_AsGeoJSON(ST_Transform(geom, 4326), 6) FROM u) AS geojson,
       (SELECT ST_X(ST_Transform(ST_PointOnSurface(geom),4326)) FROM u) AS lon, (SELECT ST_Y(ST_Transform(ST_PointOnSurface(geom),4326)) FROM u) AS lat,
       (SELECT geom FROM u) AS geom
"""


def _table_exists(c, name: str) -> bool:
    return c.execute("SELECT to_regclass(%s) IS NOT NULL AS ok", (name,)).fetchone()["ok"]


def _titles(c, nos: list[str]) -> list[dict]:
    if not nos: return []
    return c.execute("SELECT title_no, type, status, estate_description, number_owners FROM raw.linz_titles WHERE title_no = ANY(%s) ORDER BY title_no", (nos,)).fetchall()


def access_lot_share(titles: list[dict]) -> bool:
    """A freehold title that also holds a fractional fee simple share of another lot (typically a shared access lot)."""
    for t in titles:
        if t.get("type") != "Freehold": continue
        lines = re.split(r"[\r\n]+", t.get("estate_description") or "")
        if len(lines) > 1 and any(re.match(r"\s*Fee Simple,\s*\d+/\d+", l) and not re.match(r"\s*Fee Simple,\s*1/1", l) for l in lines): return True
    return False


def _overlay_shares(c, geom, overlays: list[str], cfg: dict) -> dict:
    out = {}
    for name, table in cfg["gates"]["blocking_overlays"].items():
        if name not in (overlays or []) or not _table_exists(c, table): continue
        r = c.execute(f"""SELECT (ST_Area(ST_Intersection(%(g)s::geometry, ST_Union(o.geom))) / NULLIF(ST_Area(%(g)s::geometry),0))::float s
                          FROM {table} o WHERE o.geom && %(g)s::geometry AND ST_Intersects(o.geom, %(g)s::geometry)""", {"g": geom}).fetchone()
        out[name] = r["s"] if r and r["s"] is not None else 0.0
    return out


def _min_lot(c, zone: str | None) -> dict | None:
    if not zone: return None
    r = c.execute("""SELECT value_num::float v, section_ref, owner_verified, last_verified FROM analytics.rules WHERE zone=%s AND status='operative'
                     AND parameter='min_net_site_area_vacant_site_parent_lt_1ha' AND value_num IS NOT NULL ORDER BY section_ref LIMIT 1""", (zone,)).fetchone()
    return {"value": r["v"], "section_ref": r["section_ref"], "owner_verified": bool(r["owner_verified"]), "last_verified": str(r["last_verified"])} if r else None


def plan_version(c) -> dict:
    if not _table_exists(c, "analytics.plan_versions"): return {"status": "unverified", "note": "plan versions not loaded"}
    rows = c.execute("SELECT plan_name, status, version_label, effective_date, last_verified FROM analytics.plan_versions ORDER BY id").fetchall()
    last = max((r["last_verified"] for r in rows if r["last_verified"]), default=None)
    return {"plans": [{k: (str(v) if isinstance(v, (dt.date,)) else v) for k, v in r.items()} for r in rows], "last_verified": str(last) if last else None,
            "stale": bool(last and (dt.date.today() - last).days > 30)}


def record(parcel_ids: list[int], extra: dict | None = None, cfg: dict | None = None) -> dict | None:
    """Site record for one site (one or more parcels). Returns None if none of the parcels are in core.sites."""
    cfg = cfg or auckland.config(); today = str(dt.date.today())
    with conn() as c:
        r = c.execute(SITE_SQL, {"ids": list(parcel_ids)}).fetchone()
        if not r or not r["parcel_ids"]: return None
        titles = _titles(c, r["title_nos"] or [])
        imports = c.execute("SELECT title_no, legal_access, owners FROM sitefinder.title_imports WHERE title_no = ANY(%s)", (r["title_nos"] or [],)).fetchall() if _table_exists(c, "sitefinder.title_imports") else []
        ofp = ofp_m = None
        if _table_exists(c, "raw.ac_hz_overland_flow"):
            o = c.execute("""SELECT count(*) n, coalesce(sum(ST_Length(ST_Intersection(o.geom, %(g)s::geometry))), 0)::float len FROM raw.ac_hz_overland_flow o
                             WHERE o.geom && %(g)s::geometry AND ST_Intersects(o.geom, %(g)s::geometry)""", {"g": r["geom"]}).fetchone()
            ofp, ofp_m = o["n"] > 0, o["len"]
        shares = _overlay_shares(c, r["geom"], r["overlays"] or [], cfg)
        mlot = _min_lot(c, r["zone_name"])
        lst = c.execute("""SELECT asking_price::float p, source, coalesce(url, address) ref FROM sitefinder.listings WHERE parcel_id = ANY(%s) AND asking_price IS NOT NULL
                           ORDER BY imported_at DESC LIMIT 1""", (list(parcel_ids),)).fetchone() if _table_exists(c, "sitefinder.listings") else None
    legal = None
    if imports:
        vals = [(i["legal_access"] or "").strip().lower() for i in imports]
        legal = False if vals and all(v.startswith("no") for v in vals) else (True if any(v.startswith("yes") for v in vals) else None)
    rec = {k: r[k] for k in ("parcel_ids", "address", "suburb", "area_m2", "zone_name", "zone_share", "overlays", "flood_plain", "flood_prone", "flood_sensitive",
                             "coastal_inundation", "flood_cover_pct", "landslide_susceptibility", "pc120_depends", "pc120_proposed_zone", "pc120_zone_differs",
                             "road_frontage_m", "geojson", "lon", "lat", "building_count", "total_footprint_m2")}
    rec["overlays"] = rec["overlays"] or []
    rec.update({"titles": [dict(t) for t in titles], "access_lot_share": access_lot_share(titles), "legal_access_confirmed": legal, "overland_flow": ofp, "overland_flow_m": ofp_m if ofp else None,
                "overlay_shares": shares, "min_lot_m2": mlot, "owners_imported": bool(imports and any(i["owners"] for i in imports)),
                "assemblage": {"parcel_count": len(r["parcel_ids"]), "multiple_titles": len({t["title_no"] for t in titles}) > 1}, "_geom": r["geom"]})
    if lst and len(parcel_ids) == 1: rec["listing"] = {"asking_price": lst["p"], "source": f"{lst['source']} listing {lst['ref']}"}
    rec.update(extra or {})
    linz, ac = f"LINZ Data Service (loaded; checked {today})", f"Auckland Council open data (loaded; checked {today})"
    def cf(key, src): return {"status": "verified" if rec.get(key) not in (None, []) or key == "overlays" else "unverified", "source": src}
    rec["confidence"] = {
        "area_m2": cf("area_m2", "LINZ primary parcels"), "zone_name": cf("zone_name", "Auckland Council Unitary_Plan_Base_Zone (largest overlap)"),
        "overlays": cf("overlays", ac), "flood": {"status": "verified" if rec["flood_plain"] is not None else "unverified", "source": "Auckland Council Flood_Plains / Flood_Prone_Areas / Flood_Sensitive_Areas"},
        "overland_flow": cf("overland_flow", "Auckland Council Overland_Flow_Paths"), "titles": cf("titles", "LINZ NZ Property Titles (type and estate; no owner names)"),
        "road_frontage_m": cf("road_frontage_m", "LINZ road parcels touching the site (approximate)"),
        "legal_access": {"status": "verified" if legal is not None else "unverified", "source": "imported title search" if legal is not None else "needs title documents"},
        "min_lot_m2": {"status": "verified" if mlot and mlot["owner_verified"] else "unverified", "source": f"analytics.rules {mlot['section_ref']}" if mlot else "not loaded"},
        "pc120": cf("pc120_depends", "Auckland Council PC120 property summary layers"),
        "infrastructure_capacity": {"status": "unverified", "source": "no public capacity data"}, "contamination": {"status": "unverified", "source": "no open HAIL register"},
        "slope": {"status": "unverified", "source": "elevation not loaded"}, "rating_valuation": {"status": "unverified", "source": "not openly published"},
        "checked": today}
    return rec
