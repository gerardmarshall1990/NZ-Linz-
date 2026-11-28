"""Candidate generation (off-market, from LINZ parcels in core.sites), assemblage detection, screening and idempotent upsert into sitefinder.sites."""
from __future__ import annotations
import json, traceback
from psycopg.types.json import Jsonb
from backend.app.db import conn
from . import auckland, loader, screen


def site_key(parcel_ids) -> str: return "+".join(str(p) for p in sorted(parcel_ids))


def evaluate(parcel_ids: list[int], extra: dict | None = None, overrides: dict | None = None, cfg: dict | None = None) -> dict | None:
    """Load, screen and return the full result for one site (not stored)."""
    cfg = cfg or auckland.config()
    rec = loader.record(parcel_ids, extra, cfg)
    if rec is None: return None
    gs = screen.gates(rec, cfg); fl = screen.flags(rec, cfg)
    ys = screen.yields(rec, cfg) if not screen.rejected(gs) else {}
    props = screen.proposals(rec, ys, fl, cfg, overrides) if ys else []
    sc, why = screen.score(gs, fl, props)
    head = props[0] if props else None
    with conn() as c: pv = loader.plan_version(c)
    return {"record": rec, "gates": gs, "flags": fl, "yields": ys, "proposals": props, "headline": head, "score": sc, "score_reason": why,
            "assumptions": auckland.assumptions(cfg), "plan_version": pv}


def _clean(rec: dict) -> dict: return {k: v for k, v in rec.items() if not k.startswith("_") and k != "geojson"}


UPSERT = """
INSERT INTO sitefinder.sites (site_key, parcel_ids, assemblage_group, address, suburb, area_m2, zone_name, zone_share, overlays, overlay_shares, title_refs, title_types,
  source, listing_id, record, confidence, gates, flags, rejected, reject_reason, yields, proposals, headline, proposable_typologies, feaso, stress, score, score_reason,
  assumptions, plan_version, geom, last_checked)
VALUES (%(site_key)s, %(parcel_ids)s, %(assemblage_group)s, %(address)s, %(suburb)s, %(area_m2)s, %(zone_name)s, %(zone_share)s, %(overlays)s, %(overlay_shares)s, %(title_refs)s,
  %(title_types)s, %(source)s, %(listing_id)s, %(record)s, %(confidence)s, %(gates)s, %(flags)s, %(rejected)s, %(reject_reason)s, %(yields)s, %(proposals)s, %(headline)s,
  %(proposable)s, %(feaso)s, %(stress)s, %(score)s, %(score_reason)s, %(assumptions)s, %(plan_version)s, %(geom)s, now())
ON CONFLICT (site_key) DO UPDATE SET assemblage_group = CASE WHEN EXCLUDED.source = 'linz' THEN EXCLUDED.assemblage_group ELSE sitefinder.sites.assemblage_group END, address = EXCLUDED.address,
  suburb = EXCLUDED.suburb, area_m2 = EXCLUDED.area_m2, zone_name = EXCLUDED.zone_name, zone_share = EXCLUDED.zone_share, overlays = EXCLUDED.overlays,
  overlay_shares = EXCLUDED.overlay_shares, title_refs = EXCLUDED.title_refs, title_types = EXCLUDED.title_types,
  source = CASE WHEN sitefinder.sites.source = 'listing' THEN 'listing' ELSE EXCLUDED.source END, listing_id = coalesce(EXCLUDED.listing_id, sitefinder.sites.listing_id),
  record = EXCLUDED.record, confidence = EXCLUDED.confidence, gates = EXCLUDED.gates, flags = EXCLUDED.flags, rejected = EXCLUDED.rejected, reject_reason = EXCLUDED.reject_reason,
  yields = EXCLUDED.yields, proposals = EXCLUDED.proposals, headline = EXCLUDED.headline, proposable_typologies = EXCLUDED.proposable_typologies, feaso = EXCLUDED.feaso,
  stress = EXCLUDED.stress, score = EXCLUDED.score, score_reason = EXCLUDED.score_reason, assumptions = EXCLUDED.assumptions, plan_version = EXCLUDED.plan_version,
  geom = EXCLUDED.geom, last_checked = now()
"""


def store(res: dict, source: str = "linz", listing_id: int | None = None, assemblage_group: str | None = None) -> str:
    rec = res["record"]; key = site_key(rec["parcel_ids"]); head = res["headline"] or {}
    rej = [g["reason"] for g in res["gates"] if g["result"] == "REJECT"]
    J = lambda v: Jsonb(json.loads(json.dumps(v, default=str)))
    with conn() as c:
        c.execute(UPSERT, {"site_key": key, "parcel_ids": rec["parcel_ids"], "assemblage_group": assemblage_group, "address": rec.get("address"), "suburb": rec.get("suburb"),
                           "area_m2": rec.get("area_m2"), "zone_name": rec.get("zone_name"), "zone_share": rec.get("zone_share"), "overlays": rec.get("overlays"),
                           "overlay_shares": J(rec.get("overlay_shares")), "title_refs": [t["title_no"] for t in rec["titles"]], "title_types": sorted({t["type"] for t in rec["titles"] if t.get("type")}),
                           "source": source, "listing_id": listing_id, "record": J(_clean(rec)), "confidence": J(rec["confidence"]), "gates": J(res["gates"]), "flags": J(res["flags"]),
                           "rejected": bool(rej), "reject_reason": "; ".join(rej) or None, "yields": J(res["yields"]), "proposals": J(res["proposals"]), "headline": J(head or None),
                           "proposable": [p["typology"] for p in res["proposals"] if (p["yield"].get("base") or 0) >= 1], "feaso": J(head.get("feaso")), "stress": J(head.get("stress")),
                           "score": res["score"], "score_reason": res["score_reason"], "assumptions": J(res["assumptions"]), "plan_version": J(res["plan_version"]), "geom": rec["_geom"]})
    return key


def run_site(parcel_ids: list[int], source: str = "address", extra: dict | None = None, listing_id: int | None = None, assemblage_group: str | None = None) -> dict:
    res = evaluate(parcel_ids, extra)
    if res is None: return {"status": "not_found", "parcel_ids": parcel_ids, "reason": "parcel not in core.sites (outside Auckland, a road/hydro parcel, or not loaded)"}
    key = store(res, source, listing_id, assemblage_group)
    return {"status": "ok", "site_key": key, **{k: res[k] for k in ("score", "score_reason")}, "rejected": screen.rejected(res["gates"])}


# ---- off-market candidate generation -------------------------------------------------------------------------------------------------------

def candidate_parcels(cfg: dict | None = None, bbox: tuple | None = None, limit: int | None = None) -> list[int]:
    """Parcels in target zones, at or above the minimum site area, within the configured local boards / suburbs (or bbox)."""
    cfg = cfg or auckland.config(); G = cfg["gates"]; sc = cfg.get("scope") or {}
    q = ["zone_name = ANY(%(zones)s)", "area_m2 >= %(min)s", "NOT coalesce(is_reserve, false)"]
    p = {"zones": G["target_zones"], "min": auckland.val(G["min_site_m2"])}
    if sc.get("suburbs"): q.append("suburb = ANY(%(sub)s)"); p["sub"] = sc["suburbs"]
    if sc.get("local_boards"):
        q.append("EXISTS (SELECT 1 FROM raw.ac_boundary_local_board lb WHERE lb.local_board_name = ANY(%(lb)s) AND ST_Intersects(lb.geom, ST_PointOnSurface(s.geom)))"); p["lb"] = sc["local_boards"]
    if bbox: q.append("s.geom && ST_MakeEnvelope(%(x0)s,%(y0)s,%(x1)s,%(y1)s,2193)"); p.update(dict(zip(("x0", "y0", "x1", "y1"), bbox)))
    sql = f"SELECT parcel_id FROM core.sites s WHERE {' AND '.join(q)} ORDER BY parcel_id" + (f" LIMIT {int(limit)}" if limit else "")
    with conn() as c: return [r["parcel_id"] for r in c.execute(sql, p).fetchall()]


def assemblages(cfg: dict | None = None, bbox: tuple | None = None, min_shared_m: float = 3.0) -> list[dict]:
    """Touching parcels (shared boundary >= min_shared_m) in target zones that are on the same title record, or whose imported title
    searches show the same owner. Returns connected groups with combined area. Owner names are never bulk-loaded: only imported ones."""
    cfg = cfg or auckland.config(); p = {"zones": cfg["gates"]["target_zones"], "min": min_shared_m}
    box = ""
    if bbox: box = "AND a.geom && ST_MakeEnvelope(%(x0)s,%(y0)s,%(x1)s,%(y1)s,2193)"; p.update(dict(zip(("x0", "y0", "x1", "y1"), bbox)))
    sql = f"""
      WITH e AS (
        SELECT a.parcel_id a, b.parcel_id b, a.titles_raw ta, b.titles_raw tb FROM core.sites a JOIN core.sites b ON a.parcel_id < b.parcel_id AND a.geom && b.geom
        WHERE a.zone_name = ANY(%(zones)s) AND b.zone_name = ANY(%(zones)s) {box} AND ST_Touches(a.geom, b.geom)
          AND ST_Length(ST_CollectionExtract(ST_Intersection(ST_Boundary(a.geom), ST_Boundary(b.geom)), 2)) >= %(min)s)
      -- one title covering both parcels (one owner, adjacent lots on one title). A title holding only a share of a common access lot does not count:
      -- each parcel must carry exactly one title and it must be the same one.
      SELECT a, b, 'same title record' why FROM e WHERE ta IS NOT NULL AND position(',' IN ta) = 0 AND position(',' IN tb) = 0 AND trim(ta) = trim(tb)
      UNION ALL
      SELECT e.a, e.b, 'same owner (imported title search)' FROM e
      JOIN sitefinder.title_imports ia ON ia.title_no = ANY(SELECT trim(x) FROM unnest(string_to_array(e.ta, ',')) x)
      JOIN sitefinder.title_imports ib ON ib.title_no = ANY(SELECT trim(y) FROM unnest(string_to_array(e.tb, ',')) y)
      WHERE ia.owners IS NOT NULL AND ia.owners = ib.owners"""
    with conn() as c: edges = c.execute(sql, p).fetchall()
    parent = {}
    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x: parent[x] = parent[parent[x]]; x = parent[x]
        return x
    why = {}
    for e in edges:
        ra, rb = find(e["a"]), find(e["b"])
        if ra != rb: parent[ra] = rb
        why.setdefault(e["a"], set()).add(e["why"]); why.setdefault(e["b"], set()).add(e["why"])
    groups = {}
    for x in list(parent): groups.setdefault(find(x), []).append(x)
    return [{"parcel_ids": sorted(g), "group": site_key(g), "basis": sorted(set().union(*(why[x] for x in g)))} for g in groups.values() if len(g) > 1]


def _screen_one(t) -> dict:
    pids, grp = t
    try:
        r = run_site(pids, "linz", assemblage_group=grp)
        return {"ok": int(r["status"] == "ok"), "rejected": int(bool(r.get("rejected")))}
    except Exception as e:
        return {"error": {"parcel_ids": pids, "error": f"{type(e).__name__}: {e}", "trace": traceback.format_exc(limit=2)}}


def run_candidates(bbox: tuple | None = None, limit: int | None = None, progress=print, workers: int = 1, skip_checked_since: str | None = None) -> dict:
    """Off-market run: every candidate parcel, then every assemblage group. Idempotent (upsert by site_key). Errors are logged per site, never fatal."""
    cfg = auckland.reload()
    with conn() as c: run_id = c.execute("INSERT INTO sitefinder.runs (kind, params) VALUES ('candidates', %s) RETURNING id", (Jsonb({"bbox": bbox, "limit": limit}),)).fetchone()["id"]
    ids = candidate_parcels(cfg, bbox, limit); groups = assemblages(cfg, bbox)
    member = {pid: g["group"] for g in groups for pid in g["parcel_ids"]}
    errors, n, rej = [], 0, 0
    todo = [([pid], member.get(pid)) for pid in ids] + [(g["parcel_ids"], g["group"]) for g in groups]
    if skip_checked_since:   # resume an interrupted run: skip sites already screened since that time
        with conn() as c:
            done = {r["site_key"] for r in c.execute("SELECT site_key FROM sitefinder.sites WHERE source = 'linz' AND last_checked >= %s", (skip_checked_since,))}
        skipped = len(todo); todo = [t for t in todo if site_key(t[0]) not in done]; skipped -= len(todo)
        progress(f"resume: skipping {skipped} sites screened since {skip_checked_since}")
    if workers > 1:
        import multiprocessing as mp
        with mp.get_context("fork").Pool(workers) as pool:
            for i, out in enumerate(pool.imap_unordered(_screen_one, todo, chunksize=20), 1):
                n += out.get("ok", 0); rej += out.get("rejected", 0)
                if "error" in out: errors.append(out["error"])
                if i % 200 == 0: progress(f"{i}/{len(todo)} sites")
    else:
        for i, t in enumerate(todo, 1):
            out = _screen_one(t); n += out.get("ok", 0); rej += out.get("rejected", 0)
            if "error" in out: errors.append(out["error"])
            if i % 200 == 0: progress(f"{i}/{len(todo)} sites")
    with conn() as c:
        if not bbox and not limit:   # full run: drop assemblage candidates this run no longer produces (unless you are tracking a deal on one)
            gone = c.execute("""DELETE FROM sitefinder.sites s WHERE s.site_key LIKE '%%+%%' AND s.source = 'linz' AND NOT (s.site_key = ANY(%s))
                                AND NOT EXISTS (SELECT 1 FROM sitefinder.deals d WHERE d.site_key = s.site_key) RETURNING site_key""", ([g["group"] for g in groups],)).fetchall()
            progress(f"removed {len(gone)} assemblage rows no longer produced")
        c.execute("UPDATE sitefinder.runs SET finished_at=now(), candidates=%s, rejected=%s, upserted=%s, errors=%s WHERE id=%s", (len(todo), rej, n, Jsonb(errors[:50]), run_id))
    return {"run_id": run_id, "parcels": len(ids), "assemblages": len(groups), "screened": n, "rejected": rej, "errors": len(errors)}


# ---- parcel by address -----------------------------------------------------------------------------------------------------------------------

def find_parcels(address: str) -> list[dict]:
    """Address -> parcel(s) via LINZ NZ Addresses (loaded), case-insensitive, unit-less match first."""
    a = " ".join(address.replace(",", " ").split()).lower()
    with conn() as c:
        rows = c.execute("""SELECT DISTINCT s.parcel_id, ad.full_address, s.area_m2::float area_m2, s.zone_name FROM raw.linz_addresses ad
                            JOIN core.sites s ON s.geom && ad.geom AND ST_Intersects(s.geom, ad.geom)
                            WHERE lower(regexp_replace(ad.full_address, '[,]', ' ', 'g')) LIKE %s || '%%' ORDER BY ad.full_address LIMIT 10""", (a,)).fetchall()
    return rows
