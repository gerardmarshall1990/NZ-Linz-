"""The workbook's closed-form residual land value, finance and break-even price must equal feaso.py's bisection (same model)."""
from dataclasses import replace
import pytest
from backend.sitefinder import feaso as F

I = F.Inputs(units=7, sale_price_per_unit=950_000, gfa_per_unit_m2=120, build_cost_per_m2=4_300, prelim_pct=0, prof_fees_pct=12, contingency_pct=10,
             contributions_per_dwelling=46_000, infrastructure_per_lot=60_000, consenting_legal_survey=180_000, finance_rate_pct=10, loan_to_cost_pct=65,
             programme_months=30, drawdown_factor=0.6, selling_pct=4, target_margin_pct=20, margin_basis="gdv", gst_registered=True)


def closed_form(i, land=None):
    """Exactly the Sites-tab formulas."""
    g = 1 + i.gst_rate_pct / 100 if i.gst_registered else 1
    k = i.loan_to_cost_pct / 100 * i.finance_rate_pct / 100 * i.programme_months / 12; b = k / (1 - k / 2)
    gdv_net = i.units * i.sale_price_per_unit / g
    cons = i.units * i.gfa_per_unit_m2 * i.build_cost_per_m2
    pfc = cons * i.prelim_pct / 100 + cons * (1 + i.prelim_pct / 100) * (i.prof_fees_pct + i.contingency_pct) / 100
    costs = cons + pfc + i.units * (i.contributions_per_dwelling + i.infrastructure_per_lot) + i.consenting_legal_survey + gdv_net * i.selling_pct / 100
    fin0 = b * i.drawdown_factor * (costs - gdv_net * i.selling_pct / 100)
    m = i.target_margin_pct / 100
    rlv = (gdv_net * (1 - m) - costs - fin0) / (1 + b)
    be = (costs - gdv_net * i.selling_pct / 100 + fin0) / (1 - i.selling_pct / 100 - m) * g / i.units
    margin_at = None if land is None else (gdv_net - costs - fin0 - (1 + b) * land) / gdv_net
    return rlv, be, fin0, margin_at


@pytest.mark.parametrize("price", [950_000, 1_300_000, 1_600_000])
def test_workbook_formulas_match_feaso(price):
    i = replace(I, sale_price_per_unit=price)
    rlv, be, fin0, _ = closed_form(i)
    assert F.evaluate(i, 0)["finance"] == pytest.approx(fin0, abs=0.01)
    assert F.breakeven_sale_price(i, 0) == pytest.approx(be, abs=2)
    r = F.residual_land_value(i)
    if rlv > 0: assert r["rlv"] == pytest.approx(rlv, abs=0.05)
    else: assert r["rlv"] is None


def test_workbook_margin_at_land_price_matches_feaso():
    i = replace(I, sale_price_per_unit=1_600_000)
    *_, m = closed_form(i, 1_500_000)
    assert F.evaluate(i, 1_500_000)["margin_on_gdv"] == pytest.approx(m, abs=1e-9)


def test_export_rank_margin_matches_feaso():
    from backend.sitefinder import auckland, workbook
    cfg = auckland.config(); d = {k: auckland.val(v) for k, v in cfg["feaso_defaults"].items()}
    i = F.Inputs(units=7, sale_price_per_unit=950_000, gfa_per_unit_m2=120, **{k: d[k] for k in ("build_cost_per_m2", "prelim_pct", "prof_fees_pct", "contingency_pct",
                 "contributions_per_dwelling", "infrastructure_per_lot", "consenting_legal_survey", "finance_rate_pct", "loan_to_cost_pct", "programme_months",
                 "drawdown_factor", "selling_pct", "target_margin_pct", "margin_basis", "gst_registered")})
    assert workbook.margin_free_land(7, 950_000, 120, cfg) == pytest.approx(F.evaluate(i, 0)["margin_on_gdv"], abs=1e-9)
    assert workbook.site_class("masterplan-scale site (6.2 ha)") == "Masterplan-scale (1 ha+)" and workbook.site_class("") == "Lot-scale"
