"""One-page feaso PDF per site (spec 7b): site plan, zone and what it allows, headline proposal, feaso table, stress results, flags and unverified
items, a plain-language "why this site" paragraph, assumptions and sources. Estimates are marked as estimates. No outcome claims."""
from __future__ import annotations
import datetime as dt, io, os
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.graphics.shapes import Drawing, Polygon, Line, String, Rect
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import BaseDocTemplate, Frame, PageTemplate, Paragraph, Table, TableStyle, Spacer, KeepTogether
from backend.app.db import conn
from . import auckland

FOOTER = ("Screening and preparation tool. Not planning, legal, engineering or financial advice. Council decides applications. "
          "Confirm with a qualified planner and the relevant professionals.")
INK, MUTED, RULE, ACCENT, WARN, BAD = (colors.HexColor(x) for x in ("#1b1f24", "#5b6470", "#d5d9de", "#1f4e79", "#9a5b00", "#a1262b"))


def _fonts() -> tuple[str, str]:
    for reg, bold in (("/usr/share/fonts/truetype/crosextra/Carlito-Regular.ttf", "/usr/share/fonts/truetype/crosextra/Carlito-Bold.ttf"),
                      ("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf", "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
                      ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")):
        if os.path.exists(reg) and os.path.exists(bold):
            try:
                pdfmetrics.registerFont(TTFont("SF", reg)); pdfmetrics.registerFont(TTFont("SF-B", bold)); return "SF", "SF-B"
            except Exception: pass
    return "Helvetica", "Helvetica-Bold"


F, FB = _fonts()
S = {n: ParagraphStyle(n, fontName=f, fontSize=sz, leading=sz * 1.3, textColor=c, spaceAfter=sa) for n, f, sz, c, sa in (
    ("h1", FB, 15, INK, 1), ("sub", F, 8.5, MUTED, 0), ("h2", FB, 9.5, ACCENT, 2), ("p", F, 8, INK, 2), ("small", F, 6.8, MUTED, 1), ("cell", F, 7.4, INK, 0),
    ("cellb", FB, 7.4, INK, 0), ("warn", FB, 8, WARN, 2))}


def m(x, none="needs input"): return none if x is None else (f"-${-x:,.0f}" if x < 0 else f"${x:,.0f}")
def pct(x): return "n/a" if x is None else f"{x * 100:.1f}%"
def esc(s): return (str(s) if s is not None else "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _ids(xs, none="", n=5):
    xs = [str(x) for x in xs]
    if not xs: return none
    return ", ".join(xs[:n]) + (f" +{len(xs) - n} more" if len(xs) > n else "")


def load(site_key: str) -> dict:
    with conn() as c:
        s = c.execute("SELECT * FROM sitefinder.sites WHERE site_key=%s", (site_key,)).fetchone()
        if not s: raise KeyError(site_key)
        g = c.execute("""WITH t AS (SELECT geom FROM sitefinder.sites WHERE site_key=%s), b AS (SELECT ST_Expand(ST_Envelope(geom), greatest(25, sqrt(ST_Area(geom)) * 0.6)) e FROM t)
                         SELECT 'site' k, ST_AsText((ST_Dump(t.geom)).geom) w FROM t
                         UNION ALL SELECT 'nb', ST_AsText((ST_Dump(ST_Intersection(n.geom, b.e))).geom) FROM core.sites n, b WHERE n.geom && b.e
                         UNION ALL SELECT 'road', ST_AsText((ST_Dump(ST_Intersection(r.geom, b.e))).geom) FROM raw.linz_parcels r, b WHERE r.parcel_intent='Road' AND r.geom && b.e
                         UNION ALL SELECT 'box', ST_AsText(e) FROM b""", (site_key,)).fetchall()
    s["shapes"] = g
    return s


def _rings(wkt: str) -> list[list[tuple]]:
    if not wkt or not wkt.startswith("POLYGON"): return []
    body = wkt[wkt.index("((") + 2: wkt.rindex("))")]
    return [[tuple(float(v) for v in pt.split()) for pt in ring.split(",")] for ring in body.split("),(")]


def site_plan(s: dict, w: float, h: float) -> Drawing:
    d = Drawing(w, h)
    box = next((_rings(x["w"]) for x in s["shapes"] if x["k"] == "box"), None)
    if not box: d.add(String(4, h / 2, "site outline not available", fontName=F, fontSize=7, fillColor=MUTED)); return d
    xs = [p[0] for p in box[0]]; ys = [p[1] for p in box[0]]; x0, y0 = min(xs), min(ys)
    k = min(w / (max(xs) - x0), h / (max(ys) - y0))
    T = lambda pts: [v for p in pts for v in ((p[0] - x0) * k, (p[1] - y0) * k)]
    d.add(Rect(0, 0, w, h, fillColor=colors.HexColor("#f6f7f8"), strokeColor=RULE, strokeWidth=0.5))
    for kind, fill, stroke, sw in (("road", colors.HexColor("#e6e2d8"), None, 0), ("nb", colors.white, colors.HexColor("#b9c0c8"), 0.4), ("site", colors.HexColor("#dbe7f3"), ACCENT, 1.4)):
        for x in s["shapes"]:
            if x["k"] != kind: continue
            for ring in _rings(x["w"])[:1]:
                if len(ring) >= 3: d.add(Polygon(T(ring), fillColor=fill, strokeColor=stroke, strokeWidth=sw))
    sb = 10 if (max(xs) - x0) < 120 else 20 if (max(xs) - x0) < 300 else 50                       # scale bar, metres
    d.add(Line(6, 6, 6 + sb * k, 6, strokeColor=INK, strokeWidth=1)); d.add(String(6, 9, f"{sb} m", fontName=F, fontSize=6, fillColor=INK))
    d.add(Line(w - 9, h - 18, w - 9, h - 6, strokeColor=INK, strokeWidth=1)); d.add(String(w - 11.5, h - 26, "N", fontName=FB, fontSize=6.5, fillColor=INK))
    return d


def _table(rows, widths, bold_first=False, zebra=True, right=()):
    t = Table([[Paragraph(esc(c) if not isinstance(c, Paragraph) else c, S["cellb"] if (bold_first and j == 0) else S["cell"]) if not isinstance(c, Paragraph) else c
                for j, c in enumerate(r)] for r in rows], colWidths=widths)
    st = [("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 1.2), ("BOTTOMPADDING", (0, 0), (-1, -1), 1.2),
          ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3), ("LINEBELOW", (0, 0), (-1, -1), 0.25, RULE)]
    if zebra: st += [("BACKGROUND", (0, i), (-1, i), colors.HexColor("#f6f7f8")) for i in range(0, len(rows), 2)]
    for col in right: st.append(("ALIGN", (col, 0), (col, -1), "RIGHT"))
    t.setStyle(TableStyle(st)); return t


def why_paragraph(s: dict) -> str:
    rec, head = s["record"], s["headline"] or {}
    parts = [f"{auckland.short(rec.get('zone_name')) or 'Unzoned'} site of {rec.get('area_m2') or 0:,.0f} m2"]
    if rec.get("road_frontage_m"): parts[0] += f" with about {rec['road_frontage_m']:.0f} m of road frontage"
    if s.get("assemblage_group") and "+" in s["site_key"]: parts.append(f"an assemblage of {len(s['parcel_ids'])} touching parcels on the same title record or owner")
    y = head.get("yield") or {}
    if y.get("base"): parts.append(f"a rough base case of {y['base']} {y['unit']} as {head['label'].lower()} (range {y['low']} to {y['high']})")
    if head.get("rlv") is not None: parts.append(f"an indicative residual land value of {m(head['rlv'])} at the target margin")
    if head.get("headroom") is not None: parts.append(f"{'headroom' if head['headroom'] >= 0 else 'a shortfall'} of {m(abs(head['headroom']))} against {head.get('headroom_status') and (s['record'].get('listing') or {}).get('source') or 'the expected price'}")
    highs = [f["reason"] for f in s["flags"] if f["severity"] == "high"]
    txt = "This is " + "; ".join(parts) + "."
    txt += (" The main risks to check first: " + "; ".join(highs) + ".") if highs else " No high-severity flags were found in the loaded layers."
    txt += " These are screening estimates from public data and your inputs; a designer's test fit, a planner and quotes are needed before relying on them."
    return txt


def build(site_key: str) -> bytes:
    s = load(site_key); rec, head = s["record"], s["headline"] or {}
    buf = io.BytesIO(); W, H = A4; M = 12 * mm
    doc = BaseDocTemplate(buf, pagesize=A4, leftMargin=M, rightMargin=M, topMargin=M, bottomMargin=16 * mm, title=f"Site summary {rec.get('address') or site_key}")
    colw = (W - 2 * M - 6 * mm) / 2
    frames = [Frame(M, 16 * mm, colw, H - 16 * mm - 30 * mm, id="L", showBoundary=0, leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0),
              Frame(M + colw + 6 * mm, 16 * mm, colw, H - 16 * mm - 30 * mm, id="R", showBoundary=0, leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)]
    def chrome(cv, _):
        cv.saveState()
        cv.setFillColor(INK); cv.setFont(FB, 15); cv.drawString(M, H - M - 12, (rec.get("address") or "Address not found").split(";")[0][:80])
        cv.setFillColor(MUTED); cv.setFont(F, 8.2)
        cv.drawString(M, H - M - 24, f"Development site summary  ·  parcels {_ids(s['parcel_ids'])}  ·  titles {_ids(s['title_refs'] or [], 'unverified', 4)}  ·  {dt.date.today():%d %b %Y}")
        cv.setFillColor(WARN); cv.setFont(FB, 8); cv.drawRightString(W - M, H - M - 12, "SCREENING ESTIMATE")
        cv.setStrokeColor(RULE); cv.setLineWidth(0.6); cv.line(M, H - M - 29, W - M, H - M - 29)
        cv.setFillColor(MUTED); cv.setFont(F, 6.5); cv.drawString(M, 9 * mm, FOOTER)
        pv = (s.get("plan_version") or {})
        cv.drawString(M, 6 * mm, f"Plan: Auckland Unitary Plan (operative) + PC120 status as recorded, last verified {pv.get('last_verified') or 'unverified'}"
                      f"{' (over 30 days ago: re-check)' if pv.get('stale') else ''}.  Data: LINZ (CC BY 4.0), Auckland Council open data (CC BY 4.0).")
        cv.drawRightString(W - M, 6 * mm, f"page {doc.page}")
        cv.restoreState()
    doc.addPageTemplates([PageTemplate(id="p", frames=frames, onPage=chrome)])
    L = []
    L.append(site_plan(s, colw, 58 * mm)); L.append(Spacer(1, 3))
    zone = rec.get("zone_name"); allowed = [auckland.config()["typologies"][t]["label"] for t in auckland.typologies_for_zone(zone)]
    pv = (s.get("plan_version") or {}).get("plans") or []
    pc = next((p for p in pv if "120" in (p.get("plan_name") or "")), None)
    L += [Paragraph("Site and zone", S["h2"]), _table([
        ["Area", f"{rec.get('area_m2') or 0:,.0f} m2 (LINZ)"], ["Zone", f"{zone or 'unverified'}" + (f" ({rec['zone_share']:.0%} of site)" if rec.get("zone_share") is not None and rec["zone_share"] < 0.99 else "")],
        ["What it allows (screening)", ", ".join(allowed) or "no target typology"],
        ["Plan Change 120", ("affects this site (notified, not operative)" + (f"; proposed zone {rec.get('pc120_proposed_zone')}" if rec.get("pc120_zone_differs") else "")) if rec.get("pc120_depends") else ("not flagged" if rec.get("pc120_depends") is False else "unverified")],
        ["Title", ", ".join(f"{t['title_no']} ({t['type']})" for t in rec.get("titles") or []) or "unverified"],
        ["Road frontage", f"about {rec['road_frontage_m']:.1f} m" if rec.get("road_frontage_m") else ("none found: access unverified" if rec.get("road_frontage_m") == 0 else "unverified")],
        ["Overlays", ", ".join(rec.get("overlays") or []) or "none in loaded layers"],
    ], [30 * mm, colw - 30 * mm], bold_first=True)]
    L += [Paragraph("Gates", S["h2"]), _table([[g["gate"].title(), g["result"], g["reason"]] for g in s["gates"]], [16 * mm, 17 * mm, colw - 33 * mm], bold_first=True)]
    fl = [f for f in s["flags"] if f["severity"] != "unverified"]; un = [f for f in s["flags"] if f["severity"] == "unverified"]
    L += [Paragraph("Flags", S["h2"]), _table([[f["severity"].upper(), f["reason"]] for f in fl] or [["-", "no flags from the loaded layers"]], [15 * mm, colw - 15 * mm])]
    L += [Paragraph("Not verified (check before relying on this)", S["h2"]), Paragraph(esc("; ".join(f["reason"] for f in un)), S["small"])]
    L += [Paragraph("Why this site", S["h2"]), Paragraph(esc(why_paragraph(s)), S["p"])]

    R = [Paragraph("Headline proposal", S["h2"])]
    props = s["proposals"] or []
    if head:
        y = head.get("yield") or {}
        R.append(_table([["Typology", head["label"]], ["Yield (rough estimate)", f"low {y.get('low')} / base {y.get('base')} / high {y.get('high')} {y.get('unit', '')}" if y.get("base") is not None else (y.get("reason") or "unverified")],
                         ["Yield basis", y.get("basis") or "-"], ["Indicative GDV (gross)", m(head.get("gdv_gross"))], ["Residual land value", m(head.get("rlv"), head.get("rlv_reason") or "needs input")],
                         ["Headroom", m(head.get("headroom"), head.get("headroom_status") or "unverified")],
                         ["Break-even sale price", (m(head.get("breakeven_sale_price")) + f" per unit to meet the target margin at land {m(head['feaso']['land_price'])}") if head.get("breakeven_sale_price") else "n/a"], ["Margin band", head.get("band")], ["Key constraint", head.get("key_constraint") or "-"]],
                        [32 * mm, colw - 32 * mm], bold_first=True))
    else: R.append(Paragraph("No proposable typology (see gates).", S["p"]))
    if len(props) > 1:
        R += [Paragraph("Other typologies", S["h2"]), _table([["Typology", "Base", "RLV", "Band"]] + [[p["label"], str((p["yield"] or {}).get("base", "-")), m(p.get("rlv"), "n/a"), p.get("band")] for p in props],
                                                             [colw * 0.46, colw * 0.12, colw * 0.24, colw * 0.18], right=(1, 2))]
    fz = s.get("feaso")
    R.append(Paragraph("Feasibility (base case)", S["h2"]))
    if fz:
        c = fz["costs"]
        rows = [["GDV gross / net of GST", f"{m(fz['gdv_gross'])} / {m(fz['gdv_net'])}"], ["Construction", m(c["construction"])], ["Preliminaries", m(c["prelims"])],
                ["Professional fees", m(c["prof_fees"])], ["Contingency", m(c["contingency"])], ["Contributions + Watercare", m(c["contributions"])],
                ["Infrastructure / site works", m(c["infrastructure"])], ["Consenting, legal, survey", m(c["consenting_legal_survey"])], ["Selling costs", m(c["selling"])],
                ["Finance (capitalised)", m(fz["finance"])], ["Land", f"{m(fz['land_price'])}  ({head.get('land_basis')})"], ["Profit", m(fz["profit"])],
                ["Margin on GDV / on cost", f"{pct(fz['margin_on_gdv'])} / {pct(fz['margin_on_cost'])}"], ["Residual land value", m(head.get("rlv"), "none at the target margin")]]
        R.append(_table(rows, [38 * mm, colw - 38 * mm], bold_first=True))
        if head.get("margin_drivers"): R.append(Paragraph(esc("Margin looks too high: biggest levers " + ", ".join(f"{d['input']} (-{d['margin_drop_pts']:.1f} pts per 10%)" for d in head["margin_drivers"])), S["warn"]))
    else:
        R.append(Paragraph(esc("Needs input: " + ", ".join(head.get("needs_input") or [])) + ". Enter your rates and a comparable sale price; no figures are shown until then." if head.get("needs_input") else esc(head.get("rlv_reason") or "no feasibility for this typology"), S["warn"]))
    st = s.get("stress")
    if st:
        R += [Paragraph("Stress cases (land held fixed)", S["h2"]),
              _table([["Case", "Profit", "Margin GDV", "Band"]] + [[k, m(v["profit"]), pct(v["margin_on_gdv"]), v["band"]] for k, v in st["cases"].items()], [colw * 0.4, colw * 0.24, colw * 0.18, colw * 0.18], right=(1, 2)),
              Paragraph(esc(f"Worst case (all combined): {pct(st['worst_case_margin_on_gdv'])} on GDV. Worst single stress: {st['worst_single']}."), S["small"])]
    ph = sorted(set(head.get("placeholders") or []))
    if ph: R.append(Paragraph(esc("Uses placeholder inputs, not decision-grade: " + ", ".join(ph)), S["warn"]))
    if head.get("sale_price_source"): R.append(Paragraph(esc(f"Sale price source: {head['sale_price_source']}"), S["small"]))
    inp = head.get("inputs") or {}
    keys = ["sale_price_per_unit", "gfa_per_unit_m2", "build_cost_per_m2", "prelim_pct", "prof_fees_pct", "contingency_pct", "contributions_per_dwelling", "infrastructure_per_lot",
            "consenting_legal_survey", "finance_rate_pct", "loan_to_cost_pct", "programme_months", "drawdown_factor", "selling_pct", "target_margin_pct", "margin_basis", "gst_registered"]
    R += [Paragraph("Assumptions used (* = placeholder)", S["h2"]),
          Paragraph(esc("; ".join(f"{k}{'*' if k in ph else ''} = {inp.get(k) if inp.get(k) is not None else 'blank'}" for k in keys)), S["small"]),
          Paragraph(esc("Formulas: profit = GDV net - costs ex land - land - finance; finance = interest on the average drawn balance (land drawn at day 0, "
                        "costs x drawdown factor, half the capitalised interest), iterated; residual land value solved by bisection at the target margin. "
                        "Sources: LINZ parcels, titles and title estates; Auckland Council zones, overlays, flood and overland flow layers; analytics.rules (AUP text); config/sitefinder.yaml; your comparable sales."), S["small"])]
    doc.build(_two_columns(L, R))
    return buf.getvalue()


def _two_columns(L, R):
    from reportlab.platypus import FrameBreak
    return L + [FrameBreak()] + R
