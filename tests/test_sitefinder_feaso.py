"""Hand-calculated feaso cases (spec section 6: at least 5, including the bisection solve and the JV share).
Every expected number below is worked by hand in the comments, not by calling the module."""
import pytest
from dataclasses import replace
from backend.sitefinder import feaso as F

A = pytest.approx

# Case 1 inputs: 4 townhouses, no finance cost (rate 0), not GST-registered.
BASE = F.Inputs(units=4, sale_price_per_unit=1_000_000, gfa_per_unit_m2=100, build_cost_per_m2=3_000, prelim_pct=10, prof_fees_pct=10,
                contingency_pct=5, contributions_per_dwelling=30_000, infrastructure_per_lot=20_000, consenting_legal_survey=50_000,
                finance_rate_pct=0, loan_to_cost_pct=65, programme_months=18, drawdown_factor=0.6, selling_pct=3,
                target_margin_pct=20, margin_basis="gdv", gst_registered=False, land_price=1_000_000)

# Cases 3-6 inputs: one unit, all-in build cost 800,000, nothing else, 10% interest for 12 months.
FIN = F.Inputs(units=1, sale_price_per_unit=2_000_000, build_cost_per_unit=800_000, prelim_pct=0, prof_fees_pct=0, contingency_pct=0,
               contributions_per_dwelling=0, infrastructure_per_lot=0, consenting_legal_survey=0, finance_rate_pct=10, loan_to_cost_pct=100,
               programme_months=12, drawdown_factor=0.6, selling_pct=0, target_margin_pct=20, margin_basis="cost", gst_registered=False, land_price=500_000)


def test_case1_cost_lines_profit_and_margins():
    # construction 4x100x3000 = 1,200,000; prelims 10% = 120,000; base 1,320,000; fees 10% of base = 132,000; contingency 5% of base = 66,000
    # contributions 4x30,000 = 120,000; infrastructure 4x20,000 = 80,000; consenting 50,000; selling 3% of 4,000,000 = 120,000
    # costs_ex_land = 1,888,000; finance 0; profit = 4,000,000 - 1,888,000 - 1,000,000 = 1,112,000
    r = F.evaluate(BASE)
    assert r["costs"] == {"construction": 1_200_000, "prelims": 120_000, "prof_fees": 132_000, "contingency": 66_000, "contributions": 120_000,
                          "infrastructure": 80_000, "consenting_legal_survey": 50_000, "selling": 120_000}
    assert r["costs_ex_land"] == A(1_888_000) and r["finance"] == 0
    assert r["profit"] == A(1_112_000)
    assert r["margin_on_gdv"] == A(0.278)                       # 1,112,000 / 4,000,000
    assert r["margin_on_cost"] == A(1_112_000 / 2_888_000)      # 0.38504
    assert F.band(r["margin_on_gdv"]) == "viable"


def test_case1_rlv_without_finance_both_bases():
    # No finance, so RLV is closed-form. On GDV: L = G(1-m) - C = 3,200,000 - 1,888,000 = 1,312,000
    # On cost: L + C = G / 1.2 = 3,333,333.33, so L = 1,445,333.33
    assert F.residual_land_value(BASE)["rlv"] == A(1_312_000, abs=0.05)
    assert F.residual_land_value(BASE, basis="cost")["rlv"] == A(1_445_333.33, abs=0.05)


def test_case2_gst_registered_lowers_gdv_and_margin():
    # GDV_net = 4,000,000 / 1.15 = 3,478,260.87; selling 3% of that = 104,347.83; costs_ex_land = 1,768,000 + 104,347.83 = 1,872,347.83
    # profit = 3,478,260.87 - 1,872,347.83 - 1,000,000 = 605,913.04; margin on GDV = 0.17420: drops from "viable" to "reject"
    r = F.evaluate(replace(BASE, gst_registered=True))
    assert r["gdv_gross"] == 4_000_000 and r["gdv_net"] == A(3_478_260.87, abs=0.01)
    assert r["costs"]["selling"] == A(104_347.83, abs=0.01)
    assert r["profit"] == A(605_913.04, abs=0.01)
    assert r["margin_on_gdv"] == A(0.174200, abs=1e-6)
    assert F.band(r["margin_on_gdv"]) == "reject"


def test_case3_finance_on_average_drawn_balance_iterates_with_land():
    # k = LTC x rate x years = 1.0 x 0.10 x 1 = 0.1
    # F = 0.1 x (500,000 land + 0.6 x 800,000 + 0.5F) -> 0.95F = 98,000 -> F = 103,157.89
    # profit = 2,000,000 - 800,000 - 500,000 - 103,157.89 = 596,842.11
    r = F.evaluate(FIN)
    assert r["finance"] == A(103_157.89, abs=0.01)
    assert r["average_drawn_balance"] == A(1_031_578.95, abs=0.01)    # 500,000 + 480,000 + 51,578.95
    assert r["finance_iterations"] > 1                                 # really iterated
    assert r["profit"] == A(596_842.11, abs=0.01)
    assert r["margin_on_cost"] == A(596_842.11 / 1_403_157.89, abs=1e-6)
    # 70% loan to cost: k = 0.07, F = 0.07 x 980,000 / (1 - 0.035) = 71,088.08 (equity carries no interest)
    assert F.evaluate(replace(FIN, loan_to_cost_pct=70))["finance"] == A(71_088.08, abs=0.01)


def test_case4_rlv_bisection_with_finance_in_the_loop():
    # Land is in the drawn balance, so F = a + bL with b = 0.1/0.95 = 2/19 and a = b x 480,000 = 50,526.32.
    # 20% on cost: L + C + F = G / 1.2 -> L(21/19) = 1,666,666.67 - 800,000 - 50,526.32 = 816,140.35 -> L = 738,412.70
    r = F.residual_land_value(FIN)
    assert r["rlv"] == A(738_412.70, abs=0.05) and r["iterations"] > 10
    assert F.margin(FIN, r["rlv"]) == A(0.20, abs=1e-7)
    # 20% on GDV: L(21/19) = 1,600,000 - 800,000 - 50,526.32 = 749,473.68 -> L = 678,095.24
    assert F.residual_land_value(FIN, basis="gdv")["rlv"] == A(678_095.24, abs=0.05)
    # Headroom against an asking price of 650,000 = 88,412.70
    assert F.headroom(r["rlv"], 650_000, "asking price")["headroom"] == A(88_412.70, abs=0.05)
    assert F.headroom(r["rlv"], None, None)["status"].startswith("unverified")


def test_case5_jv_profit_share():
    # 70% LTC. Landowner puts in the land, no land payment: F = 0.07 x 480,000 / 0.965 = 34,818.65
    # project profit = 2,000,000 - 800,000 - 34,818.65 = 1,165,181.35; landowner 40% = 466,072.54; developer 60% = 699,108.81
    # developer equity = 30% x 800,000 = 240,000; equity multiple = (240,000 + 699,108.81) / 240,000 = 3.91295
    r = F.jv(replace(FIN, loan_to_cost_pct=70), F.JVTerms(profit_share_pct=40))
    assert r["finance"] == A(34_818.65, abs=0.01)
    assert r["landowner_profit_share"] == A(466_072.54, abs=0.01)
    assert r["developer_net_profit"] == A(699_108.81, abs=0.01)
    assert r["developer_equity"] == A(240_000)
    assert r["equity_multiple"] == A(3.91295, abs=1e-5)


def test_case6_jv_deferred_land_payment():
    # 200,000 now (drawn at day 0, carries interest) + 400,000 at completion (from proceeds, no interest)
    # F = (2/19) x (200,000 + 480,000) = 71,578.95; developer profit = 2,000,000 - 800,000 - 200,000 - 400,000 - 71,578.95 = 528,421.05
    r = F.jv(FIN, F.JVTerms(upfront=200_000, at_completion=400_000))
    assert r["finance"] == A(71_578.95, abs=0.01)
    assert r["developer_net_profit"] == A(528_421.05, abs=0.01)
    assert r["landowner_total"] == A(600_000)
    assert r["equity_multiple"] is None     # 100% LTC: no equity in


def test_jv_loss_stays_with_developer():
    r = F.jv(replace(FIN, sale_price_per_unit=700_000), F.JVTerms(profit_share_pct=50))
    assert r["project_profit_after_land_payments"] < 0 and r["landowner_profit_share"] == 0


def test_case7_stress_cases_and_worst_case():
    # From case 1 at land 1,000,000.
    # construction +15%: 1,380,000 + 138,000 + 151,800 + 75,900 + 250,000 + 120,000 = 2,115,700; profit 884,300; 22.1075%
    # sale -10%: GDV 3,600,000, selling 108,000, costs 1,876,000; profit 724,000; 20.1111%
    # programme +6 months at 0% interest: no change. Rate +1 pt: k = 0.65 x 0.01 x 1.5 = 0.00975;
    #   F = 0.00975 x (1,000,000 + 0.6 x 1,768,000) / (1 - 0.004875) = 20,191.23; profit 1,091,808.77; 27.2952%
    # all combined: GDV 3,600,000; costs 2,103,700; funded 1,995,700; k = 0.65 x 0.01 x 2 = 0.013;
    #   F = 0.013 x (1,000,000 + 1,197,420) / 0.9935 = 28,753.36; profit 467,546.64; 12.9874%
    s = F.stress(BASE, 1_000_000)
    c = s["cases"]
    assert c["base"]["profit"] == A(1_112_000)
    assert c["construction +15%"]["profit"] == A(884_300, abs=0.01)
    assert c["sale prices -10%"]["profit"] == A(724_000, abs=0.01)
    assert c["programme +6 months"]["profit"] == A(1_112_000)
    assert c["interest rate +1 pt"]["profit"] == A(1_091_808.77, abs=0.01)
    assert c["all combined"]["profit"] == A(467_546.64, abs=0.01)
    assert s["worst_case_margin_on_gdv"] == A(0.129874, abs=1e-6)
    assert s["worst_single"] == "sale prices -10%"
    assert c["all combined"]["band"] == "reject"


def test_bands_boundaries():
    assert F.band(0.50) == "OUTLIER: verify inputs" and F.band(0.4999) == "strong"
    assert F.band(0.30) == "strong" and F.band(0.2999) == "viable"
    assert F.band(0.20) == "viable" and F.band(0.1999) == "reject"
    assert F.band(None) == "unverified"


def test_outlier_names_biggest_contributor():
    cheap_land = replace(BASE, land_price=100_000)          # margin 0.503 -> outlier
    assert F.band(F.evaluate(cheap_land)["margin_on_gdv"]) == "OUTLIER: verify inputs"
    drivers = F.margin_drivers(cheap_land, 100_000)
    assert drivers[0]["input"] == "sale_price_per_unit"     # price is the biggest lever on margin


def test_no_positive_residual():
    r = F.residual_land_value(replace(FIN, sale_price_per_unit=900_000))
    assert r["rlv"] is None and "no positive residual" in r["reason"]


def test_blank_inputs_need_input_not_numbers():
    with pytest.raises(F.NeedsInput) as e:
        F.evaluate(F.Inputs(units=3))
    assert "sale_price_per_unit" in e.value.missing and "build_cost_per_m2" in e.value.missing
    assert F.Inputs(units=3, build_cost_per_unit=1).missing().count("gfa_per_unit_m2") == 0
    with pytest.raises(F.NeedsInput):
        F.evaluate(replace(BASE, land_price=None))


def test_breakeven_sale_price():
    # FIN at land 0, 20% on cost: costs = 800,000 + F, F = (2/19) x 480,000 = 50,526.32 -> total 850,526.32
    # price P with P - 850,526.32 = 0.2 x 850,526.32 -> P = 1,020,631.58
    assert F.breakeven_sale_price(FIN, 0) == A(1_020_631.58, abs=1.5)
