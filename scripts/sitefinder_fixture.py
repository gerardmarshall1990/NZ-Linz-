"""Build the spec's ~20-site fixture (section 6) from REAL parcels in the loaded database, grouped by type, with the tool's gate results.
You hand-check each row and fill in `owner_expected` (PASS / REJECT / unverified per gate, or a note). tests/test_sitefinder_fixture.py then
fails whenever the tool disagrees with a row you have filled in. Run:  python3 scripts/sitefinder_fixture.py  (writes tests/fixtures/sitefinder_sites.yaml;
rows you already filled in are kept)."""
import sys
from pathlib import Path
import yaml
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.app.db import conn
from backend.sitefinder import auckland, loader, screen

OUT = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "sitefinder_sites.yaml"
T = "zone_name = ANY(%(z)s)"
PICKS = {  # category -> SQL WHERE on core.sites (s), parcels per category
    "development-ready": (f"{T} AND area_m2 BETWEEN 800 AND 2500 AND NOT coalesce(flood_plain,false) AND NOT coalesce(flood_prone,false) AND coalesce(array_length(overlays,1),0)=0 AND title_type='Freehold' AND address <> ''", 4),
    "flood-affected": (f"{T} AND area_m2 >= 700 AND flood_plain AND title_type='Freehold'", 3),
    "cross-lease": (f"{T} AND area_m2 >= 700 AND title_type='Cross lease'", 3),
    "landlocked / rear (no road parcel touching)": (f"{T} AND area_m2 >= 600 AND title_type='Freehold' AND NOT EXISTS (SELECT 1 FROM raw.linz_parcels r WHERE r.parcel_intent='Road' AND r.geom && ST_Expand(s.geom,1) AND ST_DWithin(r.geom, s.geom, 0.5))", 3),
    "unit title": (f"{T} AND area_m2 >= 600 AND title_type='Unit Title'", 2),
    "major overlay": (f"{T} AND area_m2 >= 600 AND overlays && ARRAY['Significant Ecological Area','Historic Heritage Extent of Place']", 2),
    "non-target zone": ("zone_name = 'Residential - Single House Zone' AND area_m2 >= 700", 2),
    "too small": (f"{T} AND area_m2 < 500 AND area_m2 > 200 AND title_type='Freehold'", 1),
}


def main():
    cfg = auckland.config(); old = {}
    if OUT.exists():
        for r in yaml.safe_load(OUT.read_text()) or []: old[r["parcel_id"]] = r
    rows = []
    with conn() as c:
        for cat, (where, n) in PICKS.items():
            ids = [r["parcel_id"] for r in c.execute(f"SELECT parcel_id FROM core.sites s WHERE {where} ORDER BY md5(parcel_id::text) LIMIT {n}", {"z": cfg["gates"]["target_zones"]}).fetchall()]
            for pid in ids:
                rec = loader.record([pid], cfg=cfg)
                gs = screen.gates(rec, cfg)
                prev = old.get(pid, {})
                rows.append({"parcel_id": pid, "category": cat, "address": rec.get("address"), "area_m2": round(rec["area_m2"] or 0), "zone": auckland.short(rec.get("zone_name")),
                             "titles": [f"{t['title_no']} ({t['type']})" for t in rec["titles"]], "tool_gates": {g["gate"]: g["result"] for g in gs},
                             "tool_reasons": [f"{g['gate']}: {g['reason']}" for g in gs if g["result"] != "PASS"],
                             "owner_expected": prev.get("owner_expected") or {}, "owner_note": prev.get("owner_note") or ""})
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("# Fill owner_expected per gate (zone/area/access/overlays/title: PASS, REJECT or unverified) after checking each site yourself.\n"
                   "# Rows you fill are enforced by tests/test_sitefinder_fixture.py.\n" + yaml.safe_dump(rows, sort_keys=False, allow_unicode=True))
    print(f"{len(rows)} sites -> {OUT}")


if __name__ == "__main__": main()
