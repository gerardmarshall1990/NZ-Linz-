"""Export the Site Finder results as a live, formula-driven workbook (.xlsx; converts cleanly to Google Sheets).

Tabs: Inputs (every assumption in a labelled blue cell with its source), Sites (one row per candidate; GDV, costs, finance,
residual land value, break-even price and margin at your land price are formulas over Inputs), Dashboard (top 20, suburb
summary), Rejected (with reasons), Data Sources.

Finance uses the same model as feaso.py in closed form: with k = LTC x rate x months/12 and b = k / (1 - k/2),
finance = b x (land + drawdown x funded costs), so the residual land value at a target margin m on GDV is
RLV = (GDV_net x (1 - m) - costs_ex_land - b x drawdown x funded) / (1 + b).  (tests/test_sitefinder_workbook.py checks this
against the bisection in feaso.py.)

Run:  python3 -m backend.sitefinder.workbook out/sitefinder/site_finder.xlsx
"""
from __future__ import annotations
import datetime as dt
import sys
from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation
from backend.app.db import conn
from . import auckland

FONT = "Arial"
BLUE, BLACK, GREEN = "0000FF", "000000", "008000"
HEAD_FILL = PatternFill("solid", fgColor="1F3864")
INPUT_FILL = PatternFill("solid", fgColor="FFF2CC")
THIN = Side(style="thin", color="D9D9D9")
CUR = '$#,##0;($#,##0);"-"'
PCT = '0.0%;(0.0%);"-"'
NUM = '#,##0;(#,##0);"-"'
TODAY = dt.date.today().isoformat()

# Inputs: (row, label, value, number format, source). Row numbers are referenced by the Sites formulas.
INPUTS = [
    (5, "Yield case (Low / Base / High)", "Base", None, "Your choice. Base = the tool's base yield estimate."),
    (6, "Target margin on GDV", "feaso_defaults.target_margin_pct", PCT, None),
    (7, "GST registered (Yes / No)", "Yes", None, "Assumption: developer is GST-registered; sale prices are entered GST-inclusive."),
    (8, "GST rate", 0.15, PCT, "NZ GST rate 15% (Goods and Services Tax Act 1985 s8)."),
    (9, "Build cost per m2 GFA (all-in builder price)", "feaso_defaults.build_cost_per_m2", CUR, None),
    (10, "Preliminaries % of construction", "feaso_defaults.prelim_pct", PCT, None),
    (11, "Professional fees % of construction", "feaso_defaults.prof_fees_pct", PCT, None),
    (12, "Contingency % of construction", "feaso_defaults.contingency_pct", PCT, None),
    (13, "Development contributions + Watercare IGC per dwelling", "feaso_defaults.contributions_per_dwelling", CUR, None),
    (14, "Infrastructure and civil works per dwelling", "feaso_defaults.infrastructure_per_lot", CUR, None),
    (15, "Consenting, legal and survey per site", "feaso_defaults.consenting_legal_survey", CUR, None),
    (16, "Selling costs % of GDV (net of GST)", "feaso_defaults.selling_pct", PCT, None),
    (17, "Interest rate (per year)", "feaso_defaults.finance_rate_pct", PCT, None),
    (18, "Loan to cost", "feaso_defaults.loan_to_cost_pct", PCT, None),
    (19, "Programme (months)", "feaso_defaults.programme_months", NUM, None),
    (20, "Drawdown factor (average share of costs drawn)", "feaso_defaults.drawdown_factor", "0.00", None),
    (21, "Townhouse GFA per unit (m2)", "typologies.townhouses.gfa_per_unit_m2", NUM, "Placeholder screening figure (config/sitefinder.yaml)."),
    (22, "Apartment GFA per unit (m2)", "typologies.low_rise_apartments.gfa_per_unit_m2", NUM, "Placeholder screening figure (config/sitefinder.yaml)."),
    (24, "Band: outlier at or above", "bands.0", PCT, "Spec: 50% or more of GDV usually means a data error. Verify inputs."),
    (25, "Band: strong at or above", "bands.1", PCT, "Spec margin band."),
    (26, "Band: viable at or above", "bands.2", PCT, "Spec margin band. Underwrite on 25-30%."),
]
PCT_KEYS = {"target_margin_pct", "prelim_pct", "prof_fees_pct", "contingency_pct", "selling_pct", "finance_rate_pct", "loan_to_cost_pct"}

COLS = ["Rank at export (lot-scale; sort the margin column to re-rank after changing inputs)", "Site key", "Address", "Suburb", "Zone", "Site area (m2)", "Road frontage (m)", "Parcels", "Title(s)", "Title type",
        "Existing footprint (m2)", "High-severity flags", "Flags", "PC120 affects", "Site class", "Typology (choose)",
        "Townhouses low", "Townhouses base", "Townhouses high", "Apartments low", "Apartments base", "Apartments high",
        "Units (selected case)", "GFA per unit (m2)", "Sale price per unit incl GST ($)", "GDV gross ($)", "GDV net of GST ($)", "Construction ($)",
        "Prelims, fees, contingency ($)", "Contributions + infrastructure ($)", "Consenting, legal, survey ($)", "Selling costs ($)",
        "Costs excluding land ($)", "Finance at zero land ($)", "Residual land value ($)", "Land value per m2 ($)", "Margin on GDV with free land",
        "Break-even sale price per unit, free land ($)", "Your land price ($, enter)", "Margin on GDV at your land price", "Band", "Headroom ($)",
        "Map", "Suburb townhouse price (lookup)", "Suburb apartment price (lookup)"]
L = {name: get_column_letter(i + 1) for i, name in enumerate(COLS)}
BE = "Break-even sale price per unit, free land ($)"
NAMES = {5: "in_case_label", 6: "in_target_margin", 7: "in_gst_registered", 8: "in_gst_rate", 9: "in_build_m2", 10: "in_prelims", 11: "in_fees",
         12: "in_contingency", 13: "in_contributions", 14: "in_infrastructure", 15: "in_consenting", 16: "in_selling", 17: "in_rate", 18: "in_ltc",
         19: "in_months", 20: "in_drawdown", 21: "in_gfa_th", 22: "in_gfa_apt", 24: "in_band_outlier", 25: "in_band_strong", 26: "in_band_viable",
         29: "in_case", 30: "in_gst_div", 31: "in_k", 32: "in_b"}


def site_class(flags):
    f = flags or ""
    if "masterplan-scale" in f: return "Masterplan-scale (1 ha+)"
    if "existing buildings cover" in f: return "Large existing buildings"
    return "Lot-scale"


def margin_free_land(units, price, gfa, cfg):
    """Python twin of the Sites-tab formulas at the export inputs (tests check it against feaso.py)."""
    d = {k: auckland.val(v) for k, v in cfg["feaso_defaults"].items()}
    if not units or not price or any(d.get(k) is None for k in ("build_cost_per_m2", "finance_rate_pct", "loan_to_cost_pct", "programme_months")): return None
    g = 1 + d["gst_rate_pct"] / 100 if d["gst_registered"] else 1
    k = d["loan_to_cost_pct"] / 100 * d["finance_rate_pct"] / 100 * d["programme_months"] / 12; b = k / (1 - k / 2)
    net = units * price / g; cons = units * gfa * d["build_cost_per_m2"]
    pfc = cons * d["prelim_pct"] / 100 + cons * (1 + d["prelim_pct"] / 100) * (d["prof_fees_pct"] + d["contingency_pct"]) / 100
    sell = net * d["selling_pct"] / 100
    costs = cons + pfc + units * (d["contributions_per_dwelling"] + d["infrastructure_per_lot"]) + d["consenting_legal_survey"] + sell
    fin0 = b * d["drawdown_factor"] * (costs - sell)
    return (net - costs - fin0) / net


def rank_sites(rows, cfg):
    """Default typology, site class, and the export-time rank (lot-scale only, best margin with free land at the suburb's price). Returned in rank order."""
    comps = {(x["suburb"], x["typology"]): x["price"] for x in cfg.get("comparables") or []}
    default = comps.get(("Mount Albert", "townhouses"))
    gfa = {"Townhouses": cfg["typologies"]["townhouses"]["gfa_per_unit_m2"], "Apartments": cfg["typologies"]["low_rise_apartments"]["gfa_per_unit_m2"]}
    rows = [dict(s) for s in rows]
    for s in rows:
        y = s["yields"] or {}; th = y.get("townhouses") or {}; ap = y.get("low_rise_apartments") or {}
        s["_typ"] = "Townhouses" if th.get("status") == "estimate" and (th.get("base") or 0) > 0 else ("Apartments" if ap.get("status") == "estimate" else "")
        s["_class"] = site_class(s["flags"])
        units = (th if s["_typ"] == "Townhouses" else ap).get("base") if s["_typ"] else None
        price = comps.get((s["suburb"], "townhouses"), default) if s["_typ"] == "Townhouses" else comps.get((s["suburb"], "low_rise_apartments"))
        s["_mf"] = margin_free_land(units, price, gfa.get(s["_typ"], 0), cfg) if s["_typ"] else None
        s["_rank"] = None
    ranked = sorted([s for s in rows if s["_class"] == "Lot-scale" and s["_mf"] is not None], key=lambda s: -s["_mf"])
    for i, s in enumerate(ranked, 1): s["_rank"] = i
    return ranked + [s for s in rows if s["_rank"] is None]

MF = "Margin on GDV with free land"


def _cfg_value(cfg, path):
    node = cfg
    for part in path.split("."):
        node = node[int(part)] if isinstance(node, list) else node[part]
    if isinstance(node, dict) and "min" in node: return node["min"]
    v = auckland.val(node)
    return v / 100 if path.split(".")[-1] in PCT_KEYS else v


def _source(cfg, path):
    node = cfg
    for part in path.split("."):
        node = node[int(part)] if isinstance(node, list) else node[part]
    return (node.get("source") if isinstance(node, dict) else None) or "config/sitefinder.yaml"


def _sites():
    with conn() as c:
        ok = c.execute("""SELECT site_key, split_part(address, ';', 1) address, suburb, zone_name, area_m2::float area, (record->>'road_frontage_m')::float frontage,
                          array_length(parcel_ids,1) parcels, array_to_string(title_refs, ', ') titles, array_to_string(title_types, ', ') ttypes,
                          (record->>'total_footprint_m2')::float footprint, record->>'lat' lat, record->>'lon' lon, (record->>'pc120_depends')::boolean pc120,
                          yields, (SELECT count(*) FROM jsonb_array_elements(flags) f WHERE f->>'severity' = 'high') highs,
                          (SELECT string_agg(f->>'reason', '; ') FROM jsonb_array_elements(flags) f WHERE f->>'severity' IN ('high','medium')) flags, score
                          FROM sitefinder.sites WHERE NOT rejected ORDER BY score DESC NULLS LAST, site_key""").fetchall()
        rej = c.execute("""SELECT site_key, split_part(address, ';', 1) address, suburb, zone_name, area_m2::float area, reject_reason
                           FROM sitefinder.sites WHERE rejected ORDER BY suburb, address""").fetchall()
        run = c.execute("SELECT id, started_at, finished_at, candidates, rejected FROM sitefinder.runs ORDER BY id DESC LIMIT 1").fetchone()
    return ok, rej, run


def _head(ws, row, ncols):
    for ccol in range(1, ncols + 1):
        cell = ws.cell(row=row, column=ccol)
        cell.font = Font(name=FONT, bold=True, color="FFFFFF"); cell.fill = HEAD_FILL
        cell.alignment = Alignment(wrap_text=True, vertical="center")


def build(path: str, min_units: int | None = None, lat_band: tuple | None = None, label: str = "") -> dict:
    """min_units: keep only sites whose default typology yields at least this many units (base case); the full list stays in the database and CSV."""
    cfg = auckland.config(); ok, rej, run = _sites()
    ok = rank_sites(ok, cfg); total = len(ok)
    if min_units:
        def _units(s):
            y = s["yields"] or {}; t = y.get("townhouses" if s["_typ"] == "Townhouses" else "low_rise_apartments") or {}
            return t.get("base") or 0 if s["_typ"] else 0
        ok = [s for s in ok if _units(s) >= min_units]
    if lat_band:   # (south, north) latitude band, for exports split by area
        lo, hi = lat_band
        ok = [s for s in ok if s["lat"] and (lo is None or float(s["lat"]) > lo) and (hi is None or float(s["lat"]) <= hi)]
    if min_units or lat_band:
        for i, s in enumerate([s for s in ok if s["_rank"]], 1): s["_rank"] = i   # rank within the exported set
    wb = Workbook()

    # ---- Inputs ----------------------------------------------------------------------------------------------------------------------
    wi = wb.active; wi.title = "Inputs"
    wi["A1"] = "Site Finder assumptions"; wi["A1"].font = Font(name=FONT, bold=True, size=14)
    wi["A2"] = ("Blue text on yellow = inputs you can change; every result on the Sites and Dashboard tabs recalculates. "
                "Black = formulas. Placeholder figures are cautious screening values: replace them with your quotes and sales.")
    wi["A2"].font = Font(name=FONT, italic=True, color="595959")
    for col, h in zip("ABCD", ["Assumption", "Value", "", "Source"]): wi[f"{col}4"] = h
    _head(wi, 4, 4)
    for row, label, val, fmt, src in INPUTS:
        v = _cfg_value(cfg, val) if isinstance(val, str) and "." in val else val
        wi[f"A{row}"] = label; wi[f"B{row}"] = v
        wi[f"D{row}"] = src or _source(cfg, val)
        wi[f"B{row}"].font = Font(name=FONT, color=BLUE); wi[f"B{row}"].fill = INPUT_FILL
        if fmt: wi[f"B{row}"].number_format = fmt
    wi["A23"] = "Margin bands"; wi["A23"].font = Font(name=FONT, bold=True)
    wi["A28"] = "Calculated helpers"; wi["A28"].font = Font(name=FONT, bold=True)
    helpers = [(29, "Yield case index (1 low, 2 base, 3 high)", '=IF(B5="Low",1,IF(B5="High",3,2))', "0"),
               (30, "GST divisor", '=IF(B7="Yes",1+B8,1)', "0.00"),
               (31, "k = loan to cost x rate x years", "=B18*B17*B19/12", "0.0000"),
               (32, "b = k / (1 - k/2): finance per $ drawn at day 0", "=B31/(1-B31/2)", "0.0000")]
    for row, label, f, fmt in helpers:
        wi[f"A{row}"] = label; wi[f"B{row}"] = f; wi[f"B{row}"].number_format = fmt
    wi["D32"] = "Finance = b x (land + drawdown x costs excluding land and selling). Same model as the tool's feaso (interest on the average drawn balance, capitalised)."
    for r_, nm in NAMES.items(): wb.defined_names[nm] = DefinedName(nm, attr_text=f"Inputs!$B${r_}")
    dv = DataValidation(type="list", formula1='"Low,Base,High"', allow_blank=False); wi.add_data_validation(dv); dv.add("B5")
    dv2 = DataValidation(type="list", formula1='"Yes,No"', allow_blank=False); wi.add_data_validation(dv2); dv2.add("B7")

    # sale price table
    wi["F4"], wi["G4"], wi["H4"], wi["I4"] = "Suburb", "Townhouse price incl GST", "Apartment price incl GST", "Source"
    for ccol in "FGHI":
        c = wi[f"{ccol}4"]; c.font = Font(name=FONT, bold=True, color="FFFFFF"); c.fill = HEAD_FILL; c.alignment = Alignment(wrap_text=True)
    comps = {(x["suburb"], x["typology"]): x for x in cfg.get("comparables") or []}
    default_th = comps.get(("Mount Albert", "townhouses"))
    wi["F5"] = "Default (any suburb not listed or left blank)"
    wi["G5"] = default_th["price"] if default_th else None
    wi["I5"] = ("Default = the Mount Albert figure. " + default_th["source"]) if default_th else "Enter a default price"
    suburbs = sorted({s["suburb"] for s in ok if s["suburb"]})
    for i, sub in enumerate(suburbs, start=6):
        wi[f"F{i}"] = sub; comp = comps.get((sub, "townhouses"))
        wi[f"G{i}"] = comp["price"] if comp else None
        wi[f"I{i}"] = comp["source"] if comp else "Blank: uses the default. Enter recent new-build sale prices for this suburb."
    last_sub = 5 + len(suburbs) + 20     # room to add suburbs
    for i in range(5, last_sub + 1):
        for ccol in "GH":
            c = wi[f"{ccol}{i}"]; c.font = Font(name=FONT, color=BLUE); c.fill = INPUT_FILL; c.number_format = CUR
    for ccol, w in {"A": 52, "B": 14, "C": 2, "D": 70, "E": 3, "F": 30, "G": 16, "H": 16, "I": 60}.items(): wi.column_dimensions[ccol].width = w
    wi.freeze_panes = "A5"

    # ---- Sites -----------------------------------------------------------------------------------------------------------------------
    ws = wb.create_sheet("Sites")
    for i, h in enumerate(COLS, start=1): ws.cell(row=1, column=i, value=h)
    _head(ws, 1, len(COLS)); ws.row_dimensions[1].height = 48
    n = len(ok); last = n + 1
    I = lambda r: NAMES[r]
    for r, s in enumerate(ok, start=2):
        y = s["yields"] or {}; th = y.get("townhouses") or {}; ap = y.get("low_rise_apartments") or {}
        zone = s["zone_name"]
        typ = "Townhouses" if th.get("status") == "estimate" and (th.get("base") or 0) > 0 else ("Apartments" if ap.get("status") == "estimate" else "")
        row = {
            "Site key": s["site_key"], "Address": s["address"] or "(no address)", "Suburb": s["suburb"] or "", "Zone": auckland.short(zone),
            "Site area (m2)": round(s["area"] or 0), "Road frontage (m)": round(s["frontage"], 1) if s["frontage"] is not None else None,
            "Parcels": s["parcels"], "Title(s)": s["titles"], "Title type": s["ttypes"], "Existing footprint (m2)": round(s["footprint"] or 0),
            "High-severity flags": s["highs"], "Flags": s["flags"] or "", "PC120 affects": "Yes" if s["pc120"] else "No", "Typology (choose)": s["_typ"],
            "Site class": s["_class"], COLS[0]: s["_rank"],
            "Townhouses low": th.get("low"), "Townhouses base": th.get("base"), "Townhouses high": th.get("high"),
            "Apartments low": ap.get("low") if ap.get("status") == "estimate" else None, "Apartments base": ap.get("base") if ap.get("status") == "estimate" else None,
            "Apartments high": ap.get("high") if ap.get("status") == "estimate" else None,
        }
        for k, v in row.items(): ws[f"{L[k]}{r}"] = v
        ws[f"{L['Site key']}{r}"].number_format = "@"
        c = lambda name: f"{L[name]}{r}"
        T, Y = c("Typology (choose)"), c("GDV gross ($)")
        f = {
            "Units (selected case)": f'=IF({T}="Apartments",CHOOSE({I(29)},{c("Apartments low")},{c("Apartments base")},{c("Apartments high")}),IF({T}="Townhouses",CHOOSE({I(29)},{c("Townhouses low")},{c("Townhouses base")},{c("Townhouses high")}),""))',
            "GFA per unit (m2)": f'=IF({T}="Apartments",{I(22)},{I(21)})',
            "Suburb townhouse price (lookup)": f'=IFERROR(INDEX(Inputs!$G$6:$G${last_sub},MATCH({c("Suburb")},Inputs!$F$6:$F${last_sub},0)),"")',
            "Suburb apartment price (lookup)": f'=IFERROR(INDEX(Inputs!$H$6:$H${last_sub},MATCH({c("Suburb")},Inputs!$F$6:$F${last_sub},0)),"")',
            "Sale price per unit incl GST ($)": f'=IF({T}="Apartments",IF(N({c("Suburb apartment price (lookup)")})>0,{c("Suburb apartment price (lookup)")},Inputs!$H$5),IF(N({c("Suburb townhouse price (lookup)")})>0,{c("Suburb townhouse price (lookup)")},Inputs!$G$5))',
            "GDV gross ($)": f'=IF(OR(N({c("Units (selected case)")})=0,N({c("Sale price per unit incl GST ($)")})=0),"",{c("Units (selected case)")}*{c("Sale price per unit incl GST ($)")})',
            "GDV net of GST ($)": f'=IF({Y}="","",{Y}/{I(30)})',
            "Construction ($)": f'=IF({Y}="","",{c("Units (selected case)")}*{c("GFA per unit (m2)")}*{I(9)})',
            "Prelims, fees, contingency ($)": f'=IF({Y}="","",{c("Construction ($)")}*{I(10)}+{c("Construction ($)")}*(1+{I(10)})*({I(11)}+{I(12)}))',
            "Contributions + infrastructure ($)": f'=IF({Y}="","",{c("Units (selected case)")}*({I(13)}+{I(14)}))',
            "Consenting, legal, survey ($)": f'=IF({Y}="","",{I(15)})',
            "Selling costs ($)": f'=IF({Y}="","",{c("GDV net of GST ($)")}*{I(16)})',
            "Costs excluding land ($)": f'=IF({Y}="","",SUM({c("Construction ($)")}:{c("Selling costs ($)")}))',
            "Finance at zero land ($)": f'=IF({Y}="","",{I(32)}*{I(20)}*({c("Costs excluding land ($)")}-{c("Selling costs ($)")}))',
            "Residual land value ($)": f'=IF({Y}="","",({c("GDV net of GST ($)")}*(1-{I(6)})-{c("Costs excluding land ($)")}-{c("Finance at zero land ($)")})/(1+{I(32)}))',
            "Land value per m2 ($)": f'=IF({Y}="","",{c("Residual land value ($)")}/{c("Site area (m2)")})',
            "Margin on GDV with free land": f'=IF({Y}="","",({c("GDV net of GST ($)")}-{c("Costs excluding land ($)")}-{c("Finance at zero land ($)")})/{c("GDV net of GST ($)")})',
            "Break-even sale price per unit, free land ($)": f'=IF({Y}="","",({c("Costs excluding land ($)")}-{c("Selling costs ($)")}+{c("Finance at zero land ($)")})/(1-{I(16)}-{I(6)})*{I(30)}/{c("Units (selected case)")})',
            "Margin on GDV at your land price": f'=IF(OR({Y}="",{c("Your land price ($, enter)")}=""),"",({c("GDV net of GST ($)")}-{c("Costs excluding land ($)")}-{c("Finance at zero land ($)")}-(1+{I(32)})*{c("Your land price ($, enter)")})/{c("GDV net of GST ($)")})',
            "Band": (f'=IF({Y}="","no sale price",IF({c("Your land price ($, enter)")}="",IF({c("Residual land value ($)")}>0,"enter land price","no residual at target"),'
                     f'IF({c("Margin on GDV at your land price")}>={I(24)},"OUTLIER: check inputs",IF({c("Margin on GDV at your land price")}>={I(25)},"Strong",'
                     f'IF({c("Margin on GDV at your land price")}>={I(26)},"Viable","Reject")))))'),
            "Headroom ($)": f'=IF(OR({Y}="",{c("Your land price ($, enter)")}=""),"",{c("Residual land value ($)")}-{c("Your land price ($, enter)")})',
        }
        if s["lat"] and s["lon"]:
            f["Map"] = f'=HYPERLINK("https://www.google.com/maps/search/?api=1&query={float(s["lat"]):.6f},{float(s["lon"]):.6f}","Map")'
        for k, v in f.items(): ws[f"{L[k]}{r}"] = v
        for k in ("Typology (choose)", "Your land price ($, enter)"):
            ws[f"{L[k]}{r}"].font = Font(name=FONT, color=BLUE); ws[f"{L[k]}{r}"].fill = INPUT_FILL
    dvt = DataValidation(type="list", formula1='"Townhouses,Apartments"', allow_blank=True); ws.add_data_validation(dvt)
    dvt.add(f"{L['Typology (choose)']}2:{L['Typology (choose)']}{last}")
    fmts = {CUR: ["Sale price per unit incl GST ($)", "GDV gross ($)", "GDV net of GST ($)", "Construction ($)", "Prelims, fees, contingency ($)",
                  "Contributions + infrastructure ($)", "Consenting, legal, survey ($)", "Selling costs ($)", "Costs excluding land ($)", "Finance at zero land ($)",
                  "Residual land value ($)", "Land value per m2 ($)", "Break-even sale price per unit, free land ($)", "Your land price ($, enter)", "Headroom ($)",
                  "Suburb townhouse price (lookup)", "Suburb apartment price (lookup)"],
            PCT: ["Margin on GDV with free land", "Margin on GDV at your land price"],
            NUM: ["Site area (m2)", "Existing footprint (m2)", "GFA per unit (m2)"]}
    for fmt, names in fmts.items():
        for name in names:
            for r in range(2, last + 1): ws[f"{L[name]}{r}"].number_format = fmt
    widths = {COLS[0]: 10, "Site class": 16, "Site key": 14, "Address": 36, "Suburb": 14, "Zone": 11, "Title(s)": 16, "Title type": 12, "Flags": 50, "Typology (choose)": 13, "Band": 20, "Map": 7}
    for i, h in enumerate(COLS, start=1):
        ws.column_dimensions[get_column_letter(i)].width = widths.get(h, 13)
    for row in ws.iter_rows(min_row=2, max_row=last):
        for cell in row:
            if cell.font.color is None or cell.font.color.rgb in (None, "FF000000"): cell.font = Font(name=FONT)
    ws.freeze_panes = "D2"; ws.auto_filter.ref = f"A1:{get_column_letter(len(COLS))}{last}"
    ws["A1"].comment = Comment(f"Source: Site Finder off-market run {run['id']} over the loaded area (LINZ parcels and titles, Auckland Council zones, overlays and hazards), "
                               f"{n} candidate sites, run {run['finished_at']:%Y-%m-%d %H:%M} UTC. Yields are rough screening estimates.", "Site Finder")

    # ---- Dashboard -------------------------------------------------------------------------------------------------------------------
    wd = wb.create_sheet("Dashboard", 0)
    rlv = f"Sites!${L['Residual land value ($)']}$2:${L['Residual land value ($)']}${last}"
    sub = f"Sites!${L['Suburb']}$2:${L['Suburb']}${last}"
    be = f"Sites!${L['Break-even sale price per unit, free land ($)']}$2:${L['Break-even sale price per unit, free land ($)']}${last}"
    cls = f"Sites!${L['Site class']}$2:${L['Site class']}${last}"
    wd["A1"] = "Development sites" + (f": {label}" if label else ""); wd["A1"].font = Font(name=FONT, bold=True, size=14)
    wd["A2"] = "Change the assumptions on the Inputs tab; everything here recalculates."; wd["A2"].font = Font(name=FONT, italic=True, color="595959")
    kpis = [("Candidate sites screened", f"=COUNTA(Sites!$B$2:$B${last})", NUM),
            ("Sites with a positive land value at the target margin", f'=COUNTIF({rlv},">0")', NUM),
            ("Highest residual land value ($; negative = no land value at the target margin)", f"=MAX({rlv})", CUR),
            ("Lowest break-even sale price per unit, lot-scale sites ($)", f'=_xlfn.MINIFS({be},{cls},"Lot-scale")', CUR),
            ("Median break-even sale price per unit, lot-scale sites ($)", f'=MEDIAN(_xlfn._xlws.FILTER({be},{cls}="Lot-scale",{be}<>""))', CUR),
            ("Rejected sites (see Rejected tab)", f"=COUNTA(Rejected!$A$2:$A${len(rej) + 1})", NUM),
            ("Lot-scale sites (under 1 ha, no large existing buildings)", f'=COUNTIF({cls},"Lot-scale")', NUM)]
    for i, (lab, f, fmt) in enumerate(kpis, start=4):
        wd[f"A{i}"] = lab; wd[f"B{i}"] = f; wd[f"B{i}"].number_format = fmt; wd[f"B{i}"].font = Font(name=FONT, bold=True)
    wd["A11"] = ("Top 20 lot-scale sites: best margin on GDV with free land at each suburb's sale price. "
                 "Masterplan-scale and large-building sites are on the Sites tab, unranked."); wd["A11"].font = Font(name=FONT, bold=True, size=12)
    top_cols = ["Rank", "Address", "Suburb", "Zone", "Site area (m2)", "Typology", "Units", "Residual land value ($)", "Break-even price per unit ($)", "Margin with free land", "Row on Sites"]
    for j, h in enumerate(top_cols, start=1): wd.cell(row=12, column=j, value=h)
    _head(wd, 12, len(top_cols))
    pick = {"Address": "Address", "Suburb": "Suburb", "Zone": "Zone", "Site area (m2)": "Site area (m2)", "Typology": "Typology (choose)", "Units": "Units (selected case)",
            "Residual land value ($)": "Residual land value ($)", "Break-even price per unit ($)": "Break-even sale price per unit, free land ($)", "Margin with free land": "Margin on GDV with free land"}
    for k in range(1, 21):
        r = 12 + k
        wd[f"A{r}"] = k
        wd[f"K{r}"] = f'=IFERROR(MATCH(A{r},Sites!$A$1:$A${last},0),"")'
        for j, h in enumerate(top_cols[1:-1], start=2):
            col = L[pick[h]]
            cell = wd.cell(row=r, column=j, value=f'=IF($K{r}="","",INDEX(Sites!${col}$1:${col}${last},$K{r}))')
            cell.number_format = CUR if "($)" in h else (PCT if "Margin" in h else NUM if h in ("Site area (m2)", "Units") else "General")
    wd["A35"] = "By suburb"; wd["A35"].font = Font(name=FONT, bold=True, size=12)
    sub_cols = ["Suburb", "Candidate sites", "Positive land value", "Highest land value ($)", "Median break-even price per unit ($)"]
    for j, h in enumerate(sub_cols, start=1): wd.cell(row=36, column=j, value=h)
    _head(wd, 36, len(sub_cols))
    for i, sname in enumerate(suburbs, start=37):
        wd[f"A{i}"] = sname
        wd[f"B{i}"] = f"=COUNTIF({sub},A{i})"
        wd[f"C{i}"] = f'=COUNTIFS({sub},A{i},{rlv},">0")'
        wd[f"D{i}"] = f'=IF(C{i}=0,0,_xlfn.MAXIFS({rlv},{sub},A{i}))'; wd[f"D{i}"].number_format = CUR
        wd[f"E{i}"] = f'=IFERROR(MEDIAN(_xlfn._xlws.FILTER({be},{sub}=A{i},{be}<>"")),"")'; wd[f"E{i}"].number_format = CUR
    for ccol, w in {"A": 46, "B": 34, "C": 14, "D": 11, "E": 14, "F": 13, "G": 8, "H": 18, "I": 18, "J": 14, "K": 11}.items(): wd.column_dimensions[ccol].width = w

    # ---- Rejected --------------------------------------------------------------------------------------------------------------------
    wr = wb.create_sheet("Rejected")
    rcols = ["Site key", "Address", "Suburb", "Zone", "Site area (m2)", "Reason"]
    for j, h in enumerate(rcols, start=1): wr.cell(row=1, column=j, value=h)
    _head(wr, 1, len(rcols))
    for i, s in enumerate(rej, start=2):
        wr[f"A{i}"] = s["site_key"]; wr[f"A{i}"].number_format = "@"; wr[f"B{i}"] = s["address"] or "(no address)"; wr[f"C{i}"] = s["suburb"] or ""
        wr[f"D{i}"] = auckland.short(s["zone_name"]); wr[f"E{i}"] = round(s["area"] or 0); wr[f"F{i}"] = s["reject_reason"]
    for ccol, w in {"A": 16, "B": 40, "C": 14, "D": 12, "E": 12, "F": 90}.items(): wr.column_dimensions[ccol].width = w
    wr.freeze_panes = "A2"; wr.auto_filter.ref = f"A1:F{len(rej) + 1}"

    # ---- Data Sources ----------------------------------------------------------------------------------------------------------------
    wsrc = wb.create_sheet("Data Sources")
    hdr = ["Written to", "Source", "Object", "Obtained via", "Query or request", "Parameters", "Run at", "Requested by", "Row count", "Changes after retrieval", "Notes"]
    for j, h in enumerate(hdr, start=1): wsrc.cell(row=1, column=j, value=h)
    _head(wsrc, 1, len(hdr))
    rows = [[f"Sites!A1:{get_column_letter(len(COLS))}{last}", "Site Finder database (PostGIS)", "sitefinder.sites (NOT rejected)", "Run by Claude",
             "Off-market screen of every LINZ parcel in target zones over the loaded area, plus assemblages", f"run {run['id']}", f"{run['finished_at']:%Y-%m-%d %H:%M} UTC",
             "", n, ("Sorted by export rank; " + (f"only sites with {min_units}+ units (base case) of {total} screened; " if min_units else "") + (f"area: {label} (latitude {lat_band}); " if lat_band else "") + "finance and feasibility recomputed as formulas over Inputs"), "Underlying data: LINZ parcels, titles, addresses (CC BY 4.0); Auckland Council zones, overlays, flood and overland flow layers (CC BY 4.0)"],
            [f"Rejected!A1:F{len(rej) + 1}", "Site Finder database (PostGIS)", "sitefinder.sites (rejected)", "Run by Claude", "Same run, sites failing a gate", f"run {run['id']}",
             f"{run['finished_at']:%Y-%m-%d %H:%M} UTC", "", len(rej), "Sorted by suburb and address", ""],
            ["Inputs!B5:B26, Inputs!F5:I40", "config/sitefinder.yaml", "feaso_defaults, typologies, comparables", "Run by Claude", "Cautious placeholders with sources (see column D / I)", "",
             TODAY, "", "", "Percentages converted to fractions", "Placeholders: replace with your quotes and sales evidence"]]
    for i, rw in enumerate(rows, start=2):
        for j, v in enumerate(rw, start=1): wsrc.cell(row=i, column=j, value=v)
    for j in range(1, len(hdr) + 1): wsrc.column_dimensions[get_column_letter(j)].width = 22

    for wsx in wb.worksheets:
        for row in wsx.iter_rows():
            for cell in row:
                if cell.font and cell.font.name != FONT:
                    cell.font = Font(name=FONT, bold=cell.font.bold, italic=cell.font.italic, size=cell.font.size, color=cell.font.color)
    wb.save(path)
    return {"path": path, "sites": n, "screened": total, "rejected": len(rej), "suburbs": suburbs, "columns": L}


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--min-units=")]
    mu = next((int(a.split("=", 1)[1]) for a in sys.argv[1:] if a.startswith("--min-units=")), None)
    lb = next((a.split("=", 1)[1] for a in sys.argv[1:] if a.startswith("--lat-band=")), None)   # e.g. --lat-band=-36.90,-36.86 (south,north; blank = open)
    band = tuple(float(x) if x else None for x in lb.split(",")) if lb else None
    label = next((a.split("=", 1)[1] for a in sys.argv[1:] if a.startswith("--label=")), "")
    args = [a for a in args if not a.startswith(("--lat-band=", "--label="))]
    out = args[0] if args else "out/sitefinder/site_finder.xlsx"
    r = build(out, min_units=mu, lat_band=band, label=label); print({k: v for k, v in r.items() if k != "columns"})
