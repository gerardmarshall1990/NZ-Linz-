"""Listing sources, deal money-at-risk, assumptions printing, title access-lot detection (no database)."""
from backend.sitefinder import auckland, deals, listings, loader


def test_paste_source_parses_and_never_guesses_price():
    src = listings.PasteSource("22 Highland Road, Mount Albert | $1.25m | https://example.org/a\n\n5 Some St | by negotiation\n7 Other Rd | 980,000")
    ls = src.listings()
    assert [l.address for l in ls] == ["22 Highland Road, Mount Albert", "5 Some St", "7 Other Rd"]
    assert ls[0].asking_price == 1_250_000 and ls[0].url == "https://example.org/a"
    assert ls[1].asking_price is None            # "by negotiation": left blank
    assert ls[2].asking_price == 980_000


def test_csv_source_and_api_stub():
    ls = listings.CsvSource("address,price,url\n1 A St,850k,\n,1,\n").listings()
    assert len(ls) == 1 and ls[0].asking_price == 850_000
    assert listings.ApiSource().listings() == []
    assert listings.norm("22 Highland Road, Mount Albert.") == "22 highland road mount albert"


def test_money_at_risk_before_consent_only():
    d = {"status": "consent lodged", "consent_costs_paid_by": "me", "consent_spent": 40_000, "deposit_at_risk": 50_000, "consent_budget": 100_000}
    r = deals.money_at_risk(d)
    assert r["money_at_risk"] == 90_000 and r["consent_budget_remaining"] == 60_000 and r["pre_consent"]
    assert deals.money_at_risk({**d, "consent_costs_paid_by": "landowner"})["money_at_risk"] == 50_000
    assert deals.money_at_risk({**d, "status": "consent granted"})["money_at_risk"] == 0


def test_assumptions_list_marks_placeholders():
    a = {x["name"]: x for x in auckland.assumptions()}
    assert a["feaso_defaults.prelim_pct"]["placeholder"] is True
    assert a["feaso_defaults.gst_rate_pct"]["placeholder"] is False
    assert a["gates.min_site_m2"]["value"] == 600
    assert any(k.startswith("typologies.townhouses.land_per_unit_m2") and v["placeholder"] for k, v in a.items())


def test_access_lot_share_from_title_estates():
    # Papatoetoe NA126C/786 as read from LINZ on 2026-11-28: own lot 1/1 plus a 1/3 share of Lot 4 (shared access lot)
    t = [{"type": "Freehold", "estate_description": "Fee Simple, 1/1, Lot 3 Deposited Plan 197304, 346 m2\r\nFee Simple, 1/3, Lot 4 Deposited Plan 197304, 140 m2"}]
    assert loader.access_lot_share(t) is True
    assert loader.access_lot_share([{"type": "Freehold", "estate_description": "Fee Simple, 1/1, Lot 40 Deposited Plan 17576, 690 m2"}]) is False
    cross = [{"type": "Cross lease", "estate_description": "Fee Simple, 1/2, Lot 4 Deposited Plan 36435, 1,012 m2\r\nLeasehold, 1/1, Flat 1 Deposited Plan 308027"}]
    assert loader.access_lot_share(cross) is False       # a cross-lease share is not an access lot


def test_typologies_by_zone():
    assert auckland.typologies_for_zone("Residential - Single House Zone") == []
    assert "low_rise_apartments" in auckland.typologies_for_zone("Residential - Terrace Housing and Apartment Building Zone")
    assert auckland.short("Residential - Mixed Housing Urban Zone") == "MHU"
