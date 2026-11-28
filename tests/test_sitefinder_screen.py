"""Gates, flags, yield and proposals on site records (no database). Covers the spec's fixture types: development-ready, flood-affected,
cross-lease, landlocked, plus unit title, leasehold, wrong zone, small site, major/partial overlay and missing data (never a crash)."""
import copy
import pytest
from backend.sitefinder import auckland, screen

MHU = "Residential - Mixed Housing Urban Zone"
CFG = copy.deepcopy(auckland.config())
CFG["comparables"] = [{"suburb": "Mt Albert", "typology": "townhouses", "price": 1_150_000, "source": "test comparable", "date": "2026-11-01"}]
for _k in ("build_cost_per_m2", "contributions_per_dwelling", "infrastructure_per_lot", "consenting_legal_survey", "finance_rate_pct", "loan_to_cost_pct", "programme_months"):
    CFG["feaso_defaults"][_k] = {"value": None, "placeholder": False, "source": "blank for the test"}
FULL = dict(build_cost_per_m2=3_500, contributions_per_dwelling=35_000, infrastructure_per_lot=40_000, consenting_legal_survey=120_000,
            finance_rate_pct=9, loan_to_cost_pct=65, programme_months=24)

READY = {"parcel_ids": [1], "address": "1 Test St", "suburb": "Mt Albert", "area_m2": 1_200, "zone_name": MHU, "zone_share": 1.0, "overlays": [],
         "overlay_shares": {}, "flood_plain": False, "flood_prone": False, "flood_sensitive": False, "coastal_inundation": False, "overland_flow": False,
         "titles": [{"title_no": "NA1/1", "type": "Freehold"}], "road_frontage_m": 20.1, "access_lot_share": False}


def site(**kw): s = copy.deepcopy(READY); s.update(kw); return s
def result(gs, gate): return next(g for g in gs if g["gate"] == gate)


def test_development_ready_passes_every_gate():
    gs = screen.gates(READY, CFG)
    assert all(g["result"] == "PASS" for g in gs), gs
    assert all(g["reason"] for g in gs)


@pytest.mark.parametrize("kw,gate,reason_part", [
    ({"zone_name": "Residential - Single House Zone"}, "zone", "not a target zone"),
    ({"area_m2": 450}, "area", "below the 600 m2 minimum"),
    ({"titles": [{"type": "Unit Title"}]}, "title", "Unit Title"),
    ({"titles": [{"type": "Leasehold"}]}, "title", "Leasehold"),
    ({"legal_access_confirmed": False, "road_frontage_m": 0}, "access", "landlocked"),
    ({"overlays": ["Significant Ecological Area"], "overlay_shares": {"Significant Ecological Area": 0.7}}, "overlays", "70% of site"),
])
def test_rejects_carry_a_reason(kw, gate, reason_part):
    g = result(screen.gates(site(**kw), CFG), gate)
    assert g["result"] == "REJECT" and reason_part in g["reason"]


def test_whole_complex_unit_title_is_not_rejected():
    assert result(screen.gates(site(titles=[{"type": "Unit Title"}], whole_complex=True), CFG), "title")["result"] == "PASS"


def test_no_frontage_without_title_evidence_is_unverified_not_rejected():
    s = site(road_frontage_m=0)
    assert result(screen.gates(s, CFG), "access")["result"] == "unverified"
    assert any(f["flag"] == "access" and f["severity"] == "high" for f in screen.flags(s, CFG))
    assert result(screen.gates(site(road_frontage_m=0, access_lot_share=True), CFG), "access")["result"] == "PASS"


def test_flood_affected_is_flagged_high_not_rejected():
    s = site(flood_plain=True, flood_cover_pct=30, overland_flow=True)
    assert not screen.rejected(screen.gates(s, CFG))
    fl = {f["flag"]: f for f in screen.flags(s, CFG)}
    assert fl["flood_plain"]["severity"] == "high" and "30%" in fl["flood_plain"]["reason"]
    assert fl["overland_flow"]["severity"] == "high"
    y = screen.yields(s, CFG)["townhouses"]
    assert y["low"] < y["base"]                       # low case drops the flooded share


def test_cross_lease_is_flagged_as_multiple_owners():
    s = site(titles=[{"title_no": "A", "type": "Cross lease"}, {"title_no": "B", "type": "Cross lease"}])
    assert result(screen.gates(s, CFG), "title")["result"] == "PASS"
    f = next(f for f in screen.flags(s, CFG) if f["flag"] == "cross_lease")
    assert "2 titles" in f["reason"]


def test_partial_major_overlay_is_a_flag():
    s = site(overlays=["Significant Ecological Area"], overlay_shares={"Significant Ecological Area": 0.1})
    assert result(screen.gates(s, CFG), "overlays")["result"] == "PASS"
    assert any(f["flag"] == "overlay_partial" and "10%" in f["reason"] for f in screen.flags(s, CFG))


def test_missing_data_is_unverified_and_never_crashes():
    s = {"parcel_ids": [9]}
    gs = screen.gates(s, CFG); fl = screen.flags(s, CFG); y = screen.yields(s, CFG)
    assert {g["result"] for g in gs} == {"unverified"} and y == {}
    assert screen.proposals(s, y, fl, CFG) == []
    sc, why = screen.score(gs, fl, [])
    assert why == "no proposable typology"
    assert any(f["flag"] == "infrastructure" and f["severity"] == "unverified" for f in fl)


def test_yield_by_hand():
    # MHU townhouses on 1,200 m2: land per unit 250/200/160 -> gross 4/6/7; >2 units so 15% access deduction: 1,020 m2 -> 4/5/6
    y = screen.yields(READY, CFG)
    assert (y["townhouses"]["low"], y["townhouses"]["base"], y["townhouses"]["high"]) == (4, 5, 6)
    assert y["subdivision_lots"]["status"] == "unverified"     # no min lot size given -> not guessed
    y2 = screen.yields(site(min_lot_m2={"value": 300, "section_ref": "H5.6.x", "owner_verified": False}), CFG)["subdivision_lots"]
    assert (y2["low"], y2["base"], y2["high"]) == (3, 3, 4) and "not yet confirmed" in y2["basis"]


def test_proposals_need_input_without_rates_then_run_with_them():
    s = site()
    fl = screen.flags(s, CFG); y = screen.yields(s, CFG)
    p = {x["typology"]: x for x in screen.proposals(s, y, fl, CFG)}
    assert p["townhouses"]["rlv"] is None and "build_cost_per_m2" in p["townhouses"]["needs_input"]
    p = {x["typology"]: x for x in screen.proposals(s, y, fl, CFG, FULL)}
    t = p["townhouses"]
    assert t["rlv"] is not None and t["sale_price_source"].startswith("test comparable")
    assert "prelim_pct" in t["placeholders"] and "land_per_unit_m2" in t["placeholders"]
    assert set(t["stress"]["cases"]) >= {"base", "all combined"}
    assert t["land_basis"].startswith("land at residual")   # no asking price: tested at RLV, so margin == target
    assert t["feaso"]["margin_on_gdv"] == pytest.approx(0.20, abs=1e-6)


def test_asking_price_sets_headroom_and_ranks():
    s = site(listing={"asking_price": 1_000_000, "source": "pasted listing"})
    fl = screen.flags(s, CFG); y = screen.yields(s, CFG); gs = screen.gates(s, CFG)
    props = screen.proposals(s, y, fl, CFG, FULL)
    head = props[0]
    assert head["headroom"] == pytest.approx(head["rlv"] - 1_000_000)
    sc, why = screen.score(gs, fl, props)
    assert "headroom" in why and sc is not None


def test_rejected_site_has_no_score():
    gs = screen.gates(site(area_m2=100), CFG)
    sc, why = screen.score(gs, [], [])
    assert sc is None and why.startswith("rejected: site area")


def test_shared_access_lot_is_rejected():
    # A parcel carrying several freehold titles (each townhouse title holds a share of the common lot)
    s = site(titles=[{"title_no": "A", "type": "Freehold"}, {"title_no": "B", "type": "Freehold"}, {"title_no": "C", "type": "Freehold"}])
    g = result(screen.gates(s, CFG), "title")
    assert g["result"] == "REJECT" and "shared access or common lot" in g["reason"]
    # an assemblage of parcels on different single titles is not a common lot
    s2 = site(titles=s["titles"], assemblage={"parcel_count": 3, "multiple_titles": True})
    assert result(screen.gates(s2, CFG), "title")["result"] == "PASS"


def test_overland_flow_reason_includes_length():
    f = next(f for f in screen.flags(site(overland_flow=True, overland_flow_m=12.4), CFG) if f["flag"] == "overland_flow")
    assert "12 m of path inside the site" in f["reason"]


def test_existing_buildings_and_large_site_flags_and_rank_cap():
    big = site(area_m2=61_712, total_footprint_m2=33_154, building_count=2, zone_name="Business - Town Centre Zone")
    fl = {f["flag"]: f for f in screen.flags(big, CFG)}
    assert "54%" in fl["existing_buildings"]["reason"] and "6.2 ha" in fl["large_site"]["reason"]
    props = screen.proposals(big, screen.yields(big, CFG), list(fl.values()), CFG)
    sc, why = screen.score(screen.gates(big, CFG), list(fl.values()), props)
    assert "ranked as 50 (cap)" in why
