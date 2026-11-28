"""Database integration: screening a real parcel, re-runs do not duplicate, unknown parcels do not crash, PDF and API render.
Uses Lot 40 DP 17576, Mount Albert (parcel 5158550), checked against LINZ and Auckland Council on 2026-11-28. Skips if that parcel is not loaded."""
import pytest

PID = 5158550


def _loaded():
    try:
        from backend.app.db import conn
        with conn() as c: return bool(c.execute("SELECT 1 FROM core.sites WHERE parcel_id=%s", (PID,)).fetchone()) and \
            bool(c.execute("SELECT to_regclass('sitefinder.sites') IS NOT NULL ok").fetchone()["ok"])
    except Exception: return False


pytestmark = pytest.mark.skipif(not _loaded(), reason="database or test parcel not loaded")


def test_real_parcel_screen_matches_sources_and_reruns_do_not_duplicate():
    from backend.app.db import conn
    from backend.sitefinder import pipeline
    a = pipeline.run_site([PID]); b = pipeline.run_site([PID])
    assert a["status"] == b["status"] == "ok" and a["site_key"] == b["site_key"] == str(PID)
    with conn() as c:
        assert c.execute("SELECT count(*) n FROM sitefinder.sites WHERE site_key=%s", (str(PID),)).fetchone()["n"] == 1
        s = c.execute("SELECT * FROM sitefinder.sites WHERE site_key=%s", (str(PID),)).fetchone()
    assert s["zone_name"] == "Residential - Mixed Housing Suburban Zone"          # matches the live layer at the parcel centroid
    assert s["title_refs"] == ["NA818/147"] and s["title_types"] == ["Freehold"]  # matches LINZ titles
    assert 680 <= float(s["area_m2"]) <= 700                                       # LINZ calc_area 693
    assert s["confidence"]["infrastructure_capacity"]["status"] == "unverified"
    assert all(g["reason"] for g in s["gates"]) and all(f["reason"] for f in s["flags"])
    assert s["plan_version"]["plans"]


def test_unknown_parcel_is_not_a_crash():
    from backend.sitefinder import pipeline
    assert pipeline.run_site([-1])["status"] == "not_found"


def test_pdf_and_api():
    from fastapi.testclient import TestClient
    from backend.app.main import app
    from backend.sitefinder import pipeline, report
    pipeline.run_site([PID])
    pdf = report.build(str(PID))
    assert pdf[:4] == b"%PDF" and len(pdf) > 5_000
    c = TestClient(app)
    assert c.get("/sitefinder").status_code == 200
    d = c.get(f"/api/sf/sites/{PID}").json()
    assert d["site_key"] == str(PID) and "Council decides" in d["footer"]
    rows = c.get("/api/sf/sites", params={"rejected": "true", "q": str(PID)}).json()["sites"] + c.get("/api/sf/sites", params={"q": str(PID)}).json()["sites"]
    assert sum(r["site_key"] == str(PID) for r in rows) == 1
    assert c.get("/api/sf/sites.csv").status_code == 200
