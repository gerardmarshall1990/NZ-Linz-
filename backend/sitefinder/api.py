"""Site Finder HTTP API (mounted in backend/app/main.py; the app's login middleware protects every route)."""
from __future__ import annotations
import csv, io, json, threading
from dataclasses import replace
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import HTMLResponse, Response, PlainTextResponse
from pydantic import BaseModel, Field
from psycopg.types.json import Jsonb
from backend.app.db import conn
from pathlib import Path
from . import auckland, deals, feaso, listings, pipeline, report, screen

r = APIRouter()
STATIC = Path(__file__).parent / "static"
_job = {"running": False, "last": None}

SUMMARY = """SELECT site_key, parcel_ids, assemblage_group, address, suburb, area_m2::float, zone_name, title_types, source, rejected, reject_reason, score::float, score_reason,
  headline->>'label' AS typology, (headline->'yield'->>'base')::int AS base_yield, (headline->>'rlv')::float AS rlv, (headline->>'headroom')::float AS headroom,
  headline->>'band' AS band, (feaso->>'margin_on_gdv')::float AS margin_on_gdv, (stress->>'worst_case_margin_on_gdv')::float AS worst_margin,
  (SELECT count(*) FROM jsonb_array_elements(flags) f WHERE f->>'severity' = 'high') AS high_flags, last_checked,
  record->>'lat' AS lat, record->>'lon' AS lon, (SELECT status FROM sitefinder.deals d WHERE d.site_key = s.site_key) AS deal_status
  FROM sitefinder.sites s"""


@r.get("/sitefinder", response_class=HTMLResponse)
def ui(): return (STATIC / "sitefinder.html").read_text()


@r.get("/api/sf/sites")
def sites(rejected: bool = False, zone: str | None = None, band: str | None = None, q: str | None = Query(None, max_length=80), limit: int = Query(500, le=5000)):
    w, p = ["rejected = %(rej)s"], {"rej": rejected, "lim": limit}
    if zone: w.append("zone_name = %(zone)s"); p["zone"] = zone
    if band: w.append("headline->>'band' = %(band)s"); p["band"] = band
    if q: w.append("(address ILIKE %(q)s OR suburb ILIKE %(q)s OR site_key LIKE %(q)s)"); p["q"] = f"%{q}%"
    with conn() as c:
        rows = c.execute(f"{SUMMARY} WHERE {' AND '.join(w)} ORDER BY score DESC NULLS LAST, site_key LIMIT %(lim)s", p).fetchall()
        counts = c.execute("SELECT count(*) FILTER (WHERE NOT rejected) ok, count(*) FILTER (WHERE rejected) rej FROM sitefinder.sites").fetchone()
    return {"sites": rows, "counts": counts}


@r.get("/api/sf/sites.csv", response_class=PlainTextResponse)
def sites_csv(rejected: bool = False):
    with conn() as c: rows = c.execute(f"{SUMMARY} WHERE rejected = %s ORDER BY score DESC NULLS LAST, site_key", (rejected,)).fetchall()
    out = io.StringIO()
    if rows:
        w = csv.DictWriter(out, fieldnames=[k for k in rows[0] if k not in ("lat", "lon")], extrasaction="ignore"); w.writeheader(); w.writerows(rows)
    return Response(out.getvalue(), media_type="text/csv", headers={"Content-Disposition": "attachment; filename=sitefinder_sites.csv"})


@r.get("/api/sf/geojson")
def geojson(rejected: bool = False):
    with conn() as c:
        rows = c.execute("""SELECT site_key, address, score::float, rejected, headline->>'band' band, ST_AsGeoJSON(ST_Transform(ST_SimplifyPreserveTopology(geom, 0.5), 4326), 6)::json g
                            FROM sitefinder.sites WHERE rejected = %s OR %s ORDER BY score DESC NULLS LAST LIMIT 3000""", (rejected, rejected)).fetchall()
    return {"type": "FeatureCollection", "features": [{"type": "Feature", "geometry": x.pop("g"), "properties": x} for x in rows]}


@r.get("/api/sf/sites/{key}")
def site(key: str):
    with conn() as c:
        s = c.execute("SELECT *, ST_AsGeoJSON(ST_Transform(geom, 4326), 6)::json AS geojson FROM sitefinder.sites WHERE site_key=%s", (key,)).fetchone()
    if not s: raise HTTPException(404, "site not found")
    s.pop("geom", None); s["deal"] = deals.get(key); s["footer"] = report.FOOTER
    return s


class FeasoReq(BaseModel):
    typology: str
    inputs: dict = Field(default_factory=dict)
    land_price: float | None = None
    jv: dict | None = None            # {upfront, at_completion, profit_share_pct}
    save: bool = False


@r.post("/api/sf/sites/{key}/feaso")
def live_feaso(key: str, req: FeasoReq):
    """Recompute the feaso with edited inputs. Blank inputs give 'needs input', never a number."""
    cfg = auckland.config(); s = site(key)
    prop = next((p for p in s["proposals"] or [] if p["typology"] == req.typology), None)
    if not prop: raise HTTPException(404, "typology not proposed for this site")
    base = {k: v for k, v in (prop.get("inputs") or {}).items() if v is not None}
    if not base: base = {"units": (prop["yield"] or {}).get("base"), "gfa_per_unit_m2": (prop["yield"] or {}).get("gfa_per_unit_m2")}
    ov = {**base, **{k: v for k, v in req.inputs.items() if v not in ("", None)}}
    for k in ("units",): ov[k] = int(ov[k]) if ov.get(k) is not None else None
    inp, ph = screen.base_inputs(cfg, ov)
    miss = inp.missing()
    if miss: return {"status": "needs_input", "needs_input": miss, "placeholders": ph}
    rlv = feaso.residual_land_value(inp)
    land = req.land_price if req.land_price is not None else (s["record"].get("listing") or {}).get("asking_price") or rlv["rlv"]
    out = {"status": "ok", "inputs": {k: getattr(inp, k) for k in feaso.Inputs.__dataclass_fields__}, "placeholders": ph, "rlv": rlv, "formulas": feaso.FORMULAS}
    if land is not None:
        ev = feaso.evaluate(inp, land); out.update({"feaso": ev, "band": feaso.band(ev["margin_on_gdv"]), "stress": feaso.stress(inp, land, cfg["stress"]), "land_price": land})
        if out["band"].startswith("OUTLIER"): out["margin_drivers"] = feaso.margin_drivers(inp, land)[:3]
        out["headroom"] = feaso.headroom(rlv["rlv"], land if req.land_price is not None else None, "your land price")
    if req.jv: out["jv"] = feaso.jv(inp, feaso.JVTerms(**{k: float(req.jv.get(k) or 0) for k in ("upfront", "at_completion", "profit_share_pct")}))
    if req.save:
        with conn() as c:
            c.execute("INSERT INTO sitefinder.feaso_runs (site_key, typology, inputs, outputs, jv, stress, assumptions) VALUES (%s,%s,%s,%s,%s,%s,%s)",
                      (key, req.typology, Jsonb(out["inputs"]), Jsonb(json.loads(json.dumps(out.get("feaso"), default=str))), Jsonb(out.get("jv")), Jsonb(out.get("stress")), Jsonb(auckland.assumptions(cfg))))
    return out


@r.get("/api/sf/sites/{key}/pdf")
def pdf(key: str):
    try: b = report.build(key)
    except KeyError: raise HTTPException(404, "site not found")
    return Response(b, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="site_{key.replace("+", "_")}.pdf"'})


class AddressReq(BaseModel):
    address: str = Field(min_length=4, max_length=120)
    parcel_id: int | None = None


@r.post("/api/sf/address")
def by_address(req: AddressReq):
    if req.parcel_id: return pipeline.run_site([req.parcel_id], "address")
    hits = pipeline.find_parcels(req.address)
    if not hits: return {"status": "not_found", "reason": "no LINZ address match in the loaded area"}
    if len(hits) > 1 and len({h["parcel_id"] for h in hits}) > 1: return {"status": "choose", "matches": hits}
    return pipeline.run_site([hits[0]["parcel_id"]], "address")


class TextReq(BaseModel):
    text: str = Field(max_length=500_000)


@r.post("/api/sf/listings/paste")
def paste(req: TextReq): return listings.ingest(listings.PasteSource(req.text))


@r.post("/api/sf/listings/csv")
def listings_csv(req: TextReq): return listings.ingest(listings.CsvSource(req.text))


@r.post("/api/sf/titles/import")
def titles_import(req: TextReq):
    """CSV from title searches YOU ordered: title_no, owners (semicolon-separated), estate, legal_access (yes ... / no), easements_covenants, source, search_date."""
    n = 0
    with conn() as c:
        for row in csv.DictReader(io.StringIO(req.text)):
            if not (row.get("title_no") and row.get("source")): continue
            c.execute("""INSERT INTO sitefinder.title_imports (title_no, owners, estate, legal_access, easements_covenants, source, search_date) VALUES (%s,%s,%s,%s,%s,%s,%s)
                         ON CONFLICT (title_no) DO UPDATE SET owners=EXCLUDED.owners, estate=EXCLUDED.estate, legal_access=EXCLUDED.legal_access,
                         easements_covenants=EXCLUDED.easements_covenants, source=EXCLUDED.source, search_date=EXCLUDED.search_date, imported_at=now()""",
                      (row["title_no"].strip(), [o.strip() for o in (row.get("owners") or "").split(";") if o.strip()] or None, row.get("estate"), row.get("legal_access"),
                       [e.strip() for e in (row.get("easements_covenants") or "").split(";") if e.strip()] or None, row["source"], row.get("search_date") or None)); n += 1
    return {"imported": n, "note": "re-run the affected sites to apply legal access and owner grouping"}


@r.get("/api/sf/deals")
def deal_board(): return {"deals": deals.board(), "statuses": deals.STATUSES}


@r.put("/api/sf/deals/{key}")
def deal_put(key: str, data: dict):
    try: return deals.upsert(key, data)
    except ValueError as e: raise HTTPException(400, str(e))


@r.get("/api/sf/config")
def cfg():
    with conn() as c:
        from . import loader
        pv = loader.plan_version(c)
        last = c.execute("SELECT * FROM sitefinder.runs ORDER BY id DESC LIMIT 1").fetchone()
    cf = auckland.config()
    return {"assumptions": auckland.assumptions(cf), "plan_version": pv, "last_run": last, "job": _job, "consent_history_check": cf.get("consent_history_check", False),
            "typologies": {k: v["label"] for k, v in cf["typologies"].items()}, "target_zones": cf["gates"]["target_zones"], "bands": cf["bands"]}


class RunReq(BaseModel):
    bbox: list[float] | None = None
    limit: int | None = Field(None, le=100_000)


@r.post("/api/sf/run")
def run(req: RunReq):
    if _job["running"]: return {"status": "already running"}
    def go():
        _job["running"] = True
        try: _job["last"] = pipeline.run_candidates(tuple(req.bbox) if req.bbox else None, req.limit, progress=lambda m: _job.update(progress=m))
        except Exception as e: _job["last"] = {"error": f"{type(e).__name__}: {e}"}
        finally: _job["running"] = False
    threading.Thread(target=go, daemon=True).start()
    return {"status": "started"}
