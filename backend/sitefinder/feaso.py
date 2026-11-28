"""Residual land value feasibility: pure functions, no network, no database. Every formula is in FORMULAS and printed in reports.

Conventions (stated in every report):
- Money in NZD. If gst_registered, sale prices are entered GST-inclusive and GDV_net = GDV_gross / (1 + gst_rate); cost inputs are entered GST-exclusive.
  If not registered, no GST adjustment is made and cost inputs should be entered GST-inclusive. Land is treated as carrying no GST.
- Finance: interest on the average drawn debt over the programme, capitalised (it accrues on itself, so the solve iterates).
  Average drawn debt = loan_to_cost x (land_upfront + drawdown_factor x funded_dev_costs + 0.5 x finance).
  Land is drawn in full at day 0; development costs are drawn progressively (drawdown_factor, default 0.6, is the average share drawn);
  capitalised interest builds up roughly linearly, so half of it is in the average balance. Selling costs come out of sale proceeds and are not funded.
  The equity share (1 - loan_to_cost) carries no interest: the return on equity is the margin.
- Margin basis is "gdv" (profit / GDV_net) or "cost" (profit / (land + costs_ex_land + finance)).
"""
from __future__ import annotations
from dataclasses import dataclass, field, replace, asdict

REQUIRED = ["units", "sale_price_per_unit", "gfa_per_unit_m2", "build_cost_per_m2", "prelim_pct", "prof_fees_pct", "contingency_pct",
            "contributions_per_dwelling", "infrastructure_per_lot", "consenting_legal_survey", "finance_rate_pct", "loan_to_cost_pct",
            "programme_months", "drawdown_factor", "selling_pct", "target_margin_pct", "margin_basis"]

FORMULAS = {
    "gdv_gross": "units x sale_price_per_unit",
    "gdv_net": "gdv_gross / (1 + gst_rate) if gst_registered else gdv_gross",
    "construction": "units x gfa_per_unit_m2 x build_cost_per_m2 (or units x build_cost_per_unit when given)",
    "prelims": "construction x prelim_pct",
    "prof_fees": "(construction + prelims) x prof_fees_pct",
    "contingency": "(construction + prelims) x contingency_pct",
    "contributions": "units x contributions_per_dwelling (development contributions + Watercare charges)",
    "infrastructure": "units x infrastructure_per_lot (roads, services, earthworks)",
    "selling": "gdv_net x selling_pct",
    "costs_ex_land": "construction + prelims + prof_fees + contingency + contributions + infrastructure + consenting_legal_survey + selling",
    "funded_dev_costs": "costs_ex_land - selling",
    "finance": "k x (land_upfront + drawdown_factor x funded_dev_costs + 0.5 x finance), k = loan_to_cost x rate x months / 12 (iterated to convergence)",
    "profit": "gdv_net - costs_ex_land - land_price - finance",
    "margin_on_gdv": "profit / gdv_net",
    "margin_on_cost": "profit / (land_price + costs_ex_land + finance)",
    "residual_land_value": "land price at which the margin equals the target margin (bisection)",
    "headroom": "residual_land_value - expected_land_price (asking price if listed, else rating valuation x factor)",
}


class NeedsInput(ValueError):
    def __init__(self, missing: list[str]):
        super().__init__("needs input: " + ", ".join(missing)); self.missing = missing


@dataclass(frozen=True)
class Inputs:
    units: int | None = None
    sale_price_per_unit: float | None = None
    gfa_per_unit_m2: float | None = None
    build_cost_per_m2: float | None = None
    prelim_pct: float | None = None
    prof_fees_pct: float | None = None
    contingency_pct: float | None = None
    contributions_per_dwelling: float | None = None
    infrastructure_per_lot: float | None = None
    consenting_legal_survey: float | None = None
    finance_rate_pct: float | None = None
    loan_to_cost_pct: float | None = None
    programme_months: float | None = None
    drawdown_factor: float | None = None
    selling_pct: float | None = None
    target_margin_pct: float | None = None
    margin_basis: str | None = None            # "gdv" or "cost"
    gst_registered: bool = True
    gst_rate_pct: float = 15.0
    build_cost_per_unit: float | None = None   # overrides gfa x rate when given
    land_price: float | None = None            # price actually paid (or tested)

    def missing(self) -> list[str]:
        miss = [k for k in REQUIRED if getattr(self, k) is None]
        if "gfa_per_unit_m2" in miss and "build_cost_per_m2" in miss and self.build_cost_per_unit is not None:
            miss = [k for k in miss if k not in ("gfa_per_unit_m2", "build_cost_per_m2")]
        if self.margin_basis not in (None, "gdv", "cost"): miss.append("margin_basis (gdv or cost)")
        if self.units is not None and self.units <= 0: miss.append("units (at least 1)")
        return miss

    def require(self) -> None:
        m = self.missing()
        if m: raise NeedsInput(m)


def revenue(i: Inputs) -> tuple[float, float]:
    gross = i.units * i.sale_price_per_unit
    net = gross / (1 + i.gst_rate_pct / 100) if i.gst_registered else gross
    return gross, net


def costs_ex_land(i: Inputs) -> dict:
    """Cost lines excluding land and finance. Returns each line plus totals."""
    _, gdv_net = revenue(i)
    construction = i.units * i.build_cost_per_unit if i.build_cost_per_unit is not None else i.units * i.gfa_per_unit_m2 * i.build_cost_per_m2
    prelims = construction * i.prelim_pct / 100
    base = construction + prelims
    lines = {"construction": construction, "prelims": prelims, "prof_fees": base * i.prof_fees_pct / 100, "contingency": base * i.contingency_pct / 100,
             "contributions": i.units * i.contributions_per_dwelling, "infrastructure": i.units * i.infrastructure_per_lot,
             "consenting_legal_survey": i.consenting_legal_survey, "selling": gdv_net * i.selling_pct / 100}
    total = sum(lines.values())
    return {"lines": lines, "total": total, "funded_dev_costs": total - lines["selling"]}


def finance_cost(i: Inputs, land_upfront: float, funded_dev_costs: float, tol: float = 1e-6, max_iter: int = 200) -> dict:
    """Capitalised interest on the average drawn balance, iterated because interest is itself part of the balance."""
    k = (i.loan_to_cost_pct / 100) * (i.finance_rate_pct / 100) * (i.programme_months / 12)
    if k >= 2: raise ValueError("finance does not converge: loan_to_cost x rate x years must be below 2")
    f, it = 0.0, 0
    for it in range(1, max_iter + 1):
        nxt = k * (land_upfront + i.drawdown_factor * funded_dev_costs + 0.5 * f)
        if abs(nxt - f) < tol: f = nxt; break
        f = nxt
    avg_balance = (i.loan_to_cost_pct / 100) * (land_upfront + i.drawdown_factor * funded_dev_costs + 0.5 * f)
    return {"finance": f, "average_drawn_balance": avg_balance, "iterations": it, "k": k}


def evaluate(i: Inputs, land_price: float | None = None) -> dict:
    """Full feasibility at a given land price (defaults to i.land_price). Raises NeedsInput if anything required is blank."""
    i.require()
    land = i.land_price if land_price is None else land_price
    if land is None: raise NeedsInput(["land_price"])
    gross, net = revenue(i)
    c = costs_ex_land(i)
    fin = finance_cost(i, land, c["funded_dev_costs"])
    profit = net - c["total"] - land - fin["finance"]
    total_cost = land + c["total"] + fin["finance"]
    return {"gdv_gross": gross, "gdv_net": net, "costs": c["lines"], "costs_ex_land": c["total"], "funded_dev_costs": c["funded_dev_costs"],
            "land_price": land, "finance": fin["finance"], "average_drawn_balance": fin["average_drawn_balance"], "finance_iterations": fin["iterations"],
            "total_cost": total_cost, "profit": profit, "margin_on_gdv": profit / net if net else None,
            "margin_on_cost": profit / total_cost if total_cost else None, "equity_required": (1 - i.loan_to_cost_pct / 100) * (land + c["funded_dev_costs"])}


def margin(i: Inputs, land_price: float, basis: str | None = None) -> float:
    r = evaluate(i, land_price)
    return r["margin_on_gdv"] if (basis or i.margin_basis) == "gdv" else r["margin_on_cost"]


def residual_land_value(i: Inputs, target_margin_pct: float | None = None, basis: str | None = None, tol: float = 0.01, max_iter: int = 200) -> dict:
    """Land price at which margin == target, by bisection. Margin falls as land price rises, so the root is unique.
    Returns rlv None (with a reason) when even free land does not reach the target."""
    i.require()
    tm = (i.target_margin_pct if target_margin_pct is None else target_margin_pct) / 100
    b = basis or i.margin_basis
    _, net = revenue(i)
    lo, hi = 0.0, max(net, 1.0)
    if margin(i, lo, b) < tm:
        return {"rlv": None, "reason": f"margin at zero land cost is below the {tm:.0%} target on {b}: no positive residual land value", "iterations": 0, "basis": b, "target": tm}
    while margin(i, hi, b) > tm: hi *= 2
    it = 0
    for it in range(1, max_iter + 1):
        mid = (lo + hi) / 2
        if margin(i, mid, b) > tm: lo = mid
        else: hi = mid
        if hi - lo < tol: break
    return {"rlv": (lo + hi) / 2, "reason": None, "iterations": it, "basis": b, "target": tm}


def breakeven_sale_price(i: Inputs, land_price: float = 0.0, tol: float = 1.0) -> float:
    """Sale price per unit (as entered, GST-inclusive if registered) at which the target margin is met at this land price. Bisection."""
    i.require(); lo, hi = 0.0, max(i.sale_price_per_unit, 1.0)
    while margin(replace(i, sale_price_per_unit=hi), land_price) < i.target_margin_pct / 100: hi *= 2
    while hi - lo > tol:
        mid = (lo + hi) / 2
        if margin(replace(i, sale_price_per_unit=mid), land_price) < i.target_margin_pct / 100: lo = mid
        else: hi = mid
    return hi


def headroom(rlv: float | None, expected_land_price: float | None, source: str | None) -> dict:
    if rlv is None: return {"headroom": None, "status": "no residual land value"}
    if expected_land_price is None: return {"headroom": None, "status": "unverified: no asking price and no rating valuation"}
    return {"headroom": rlv - expected_land_price, "status": "ok", "expected_land_price": expected_land_price, "source": source}


# ---- margin bands -------------------------------------------------------------------------------------------------------------------------

DEFAULT_BANDS = [  # (lower bound on margin_on_gdv, label), checked top-down; configurable in config/sitefinder.yaml
    (0.50, "OUTLIER: verify inputs"), (0.30, "strong"), (0.20, "viable"), (float("-inf"), "reject")]


def band(m: float | None, bands=DEFAULT_BANDS) -> str:
    if m is None: return "unverified"
    for lo, label in bands:
        if m >= lo: return label
    return bands[-1][1]


def margin_drivers(i: Inputs, land_price: float, shock_pct: float = 10.0) -> list[dict]:
    """For each main input, the margin drop if it moved `shock_pct` against the project. Largest first: used to show
    'the biggest contributor' when a margin looks too good."""
    base = margin(i, land_price, "gdv")
    s = shock_pct / 100
    moves = {"sale_price_per_unit": {"sale_price_per_unit": i.sale_price_per_unit * (1 - s)},
             "build_cost": ({"build_cost_per_unit": i.build_cost_per_unit * (1 + s)} if i.build_cost_per_unit is not None else {"build_cost_per_m2": i.build_cost_per_m2 * (1 + s)}),
             "gfa_per_unit_m2": ({"gfa_per_unit_m2": i.gfa_per_unit_m2 * (1 + s)} if i.build_cost_per_unit is None else {}),
             "units": {"units": max(1, round(i.units * (1 - s)))},
             "land_price": {"land_price": land_price * (1 + s)},
             "contributions_per_dwelling": {"contributions_per_dwelling": i.contributions_per_dwelling * (1 + s)},
             "infrastructure_per_lot": {"infrastructure_per_lot": i.infrastructure_per_lot * (1 + s)},
             "programme_months": {"programme_months": i.programme_months * (1 + s)}}
    out = []
    for name, ch in moves.items():
        if not ch: continue
        j = replace(i, **ch)
        m = margin(j, j.land_price if "land_price" in ch else land_price, "gdv")
        out.append({"input": name, "margin_drop_pts": (base - m) * 100})
    return sorted(out, key=lambda d: -d["margin_drop_pts"])


# ---- stress cases --------------------------------------------------------------------------------------------------------------------------

DEFAULT_STRESS = {"construction_pct": 15.0, "sale_price_pct": -10.0, "programme_months": 6.0, "rate_pts": 1.0}


def _stressed(i: Inputs, construction_pct=0.0, sale_price_pct=0.0, programme_months=0.0, rate_pts=0.0) -> Inputs:
    ch = {"sale_price_per_unit": i.sale_price_per_unit * (1 + sale_price_pct / 100),
          "programme_months": i.programme_months + programme_months, "finance_rate_pct": i.finance_rate_pct + rate_pts}
    if i.build_cost_per_unit is not None: ch["build_cost_per_unit"] = i.build_cost_per_unit * (1 + construction_pct / 100)
    else: ch["build_cost_per_m2"] = i.build_cost_per_m2 * (1 + construction_pct / 100)
    return replace(i, **ch)


def stress(i: Inputs, land_price: float, s: dict = DEFAULT_STRESS) -> dict:
    """Each stress alone, then all combined. Land price is held fixed (the price you would pay)."""
    cases = {"base": {},
             f"construction +{s['construction_pct']:g}%": {"construction_pct": s["construction_pct"]},
             f"sale prices {s['sale_price_pct']:+g}%": {"sale_price_pct": s["sale_price_pct"]},
             f"programme +{s['programme_months']:g} months": {"programme_months": s["programme_months"]},
             f"interest rate +{s['rate_pts']:g} pt": {"rate_pts": s["rate_pts"]},
             "all combined": dict(construction_pct=s["construction_pct"], sale_price_pct=s["sale_price_pct"], programme_months=s["programme_months"], rate_pts=s["rate_pts"])}
    rows = {}
    for name, kw in cases.items():
        r = evaluate(_stressed(i, **kw), land_price)
        rows[name] = {"profit": r["profit"], "margin_on_gdv": r["margin_on_gdv"], "margin_on_cost": r["margin_on_cost"], "band": band(r["margin_on_gdv"])}
    singles = {k: v for k, v in rows.items() if k not in ("base", "all combined")}
    worst_single = min(singles, key=lambda k: singles[k]["margin_on_gdv"])
    return {"cases": rows, "worst_single": worst_single, "worst_case_margin_on_gdv": rows["all combined"]["margin_on_gdv"], "land_price": land_price}


# ---- JV ------------------------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class JVTerms:
    """Landowner contributes the land. They receive `upfront` at day 0 (funded, carries interest), `at_completion` from proceeds
    (no interest), and `profit_share_pct` of the profit left after those payments. Any mix is allowed:
    pure profit share = (0, 0, s); deferred land payment = (X, Y, 0); hybrid = (X, Y, s)."""
    upfront: float = 0.0
    at_completion: float = 0.0
    profit_share_pct: float = 0.0


def jv(i: Inputs, t: JVTerms) -> dict:
    i.require()
    gross, net = revenue(i)
    c = costs_ex_land(i)
    fin = finance_cost(i, t.upfront, c["funded_dev_costs"])
    project_profit = net - c["total"] - t.upfront - t.at_completion - fin["finance"]
    share = t.profit_share_pct / 100
    owner_share = share * project_profit if project_profit > 0 else 0.0     # owner shares upside only; a loss stays with the developer
    dev_net = project_profit - owner_share
    equity = (1 - i.loan_to_cost_pct / 100) * (t.upfront + c["funded_dev_costs"])
    return {"terms": asdict(t), "gdv_net": net, "costs_ex_land": c["total"], "finance": fin["finance"], "project_profit_after_land_payments": project_profit,
            "landowner_profit_share": owner_share, "landowner_total": t.upfront + t.at_completion + owner_share, "developer_net_profit": dev_net,
            "developer_equity": equity, "equity_multiple": (equity + dev_net) / equity if equity > 0 else None,
            "developer_margin_on_gdv": dev_net / net if net else None,
            "note": "Equity multiple = (equity in + developer net profit) / equity in. None when the loan covers all costs (no equity)."}
