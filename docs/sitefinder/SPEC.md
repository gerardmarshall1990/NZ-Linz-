# Development Site Finder: Build Spec (for Claude Code)

Goal: find off-market and on-market land in Auckland only (do not build for other regions; keep zone logic in one Auckland module) that could support subdivision or medium/high-density development, run a residual-land-value feasibility, and produce a ranked list of sites worth approaching for a JV or purchase.

This is a separate tool from the granny-flat finder. Reuse the LINZ parcel, title and Auckland zone/overlay modules from that project. Do not duplicate them; import them.

## 0. Hard rules
- Do NOT scrape trademe.co.nz or realestate.co.nz HTML. Listing ingestion goes behind a `ListingSource` interface (paste, CSV, API stub). Off-market discovery comes from LINZ parcels, not listings.
- No guessing. If zoning, title type, overlays, capacity or rates cannot be confirmed from a source, mark the field "unverified" and show it in the report.
- All thresholds and assumptions live in `config.yaml`. Every report prints the assumptions it used.
- Owner details: only store what comes from lawfully obtained title searches the user imports. Do not build bulk lists of private individuals' contact details. The output is a site list with title references; the user does the outreach (letter/in person). Unsolicited commercial email needs consent under NZ rules.

## 1. Pipeline
1. **Candidate generation (off-market):** query LINZ Data Service parcels for Auckland. Filter by zone (via Auckland Council zone layer), parcel area, frontage/shape, and slope if available.
2. **Candidate generation (on-market):** import listings via paste/CSV and match to parcels.
3. **Assemblage detection:** find adjacent parcels (shared boundary) with the same owner or on the same title record, and group them as a candidate site with combined area.
4. **Constraint screen:** overlays (flood plain, flood-prone, overland flow paths, heritage, SEA, viewshafts, other), title type, easements/covenants (flag only; requires title document), sewer/stormwater/water capacity (flag "unverified" unless a data source is found), contaminated land (HAIL) flag, steep slope flag.
5. **Yield estimate:** lots or units from area, frontage, access and typical lot/unit size by zone. Show a low, base and high case. Mark as a rough estimate to be refined by a designer.
6. **Feasibility:** residual land value (section 3) with editable inputs.
7. **Rank and report:** a ranked list with flags and the reason for each score; CSV + local web UI.

## 2. Gates and flags
Reject (with a one-line reason) if: zone does not allow the target typology (configurable: THAB, MHU, MHS, Mixed Use, Town Centre); area below MIN_SITE_M2; landlocked or no legal access; major overlay that blocks development; title is leasehold or unit title (unless importing a whole-complex candidate on request).

Flag (do not reject): partial flood/overlay overlap, assemblage needs multiple owners, existing buildings are heritage/character, unverified infrastructure capacity, possible contamination.

## 3. Residual land value feasibility
Inputs (all configurable, with defaults you must flag as placeholders to be replaced by real quotes):
- N units or lots; average sale price per unit/lot (from comparable new-build sales; show source and date)
- GST handling: GDV_net = GDV_gross / 1.15 if GST-registered; toggle
- Construction cost per m2 GFA x GFA (or per-unit cost); prelim %; professional fees %; contingency %
- Development contributions + Watercare charges per dwelling; infrastructure/site works per lot (roads, services, earthworks); consenting, legal and surveying
- Finance: rate, loan-to-cost, programme months, drawdown profile factor (default 0.6), capitalised interest
- Selling costs % (agent, marketing, legal)
- Target margin and margin basis (on GDV or on cost); thresholds below

Formulas (implement as pure, tested functions):
- costs_ex_land = construction + prelim + fees + contingency + contributions + infrastructure + consenting + selling
- finance = interest on average drawn balance over the programme (iterate; land value is part of the balance)
- profit = GDV_net - costs_ex_land - land_price - finance
- margin_on_gdv = profit / GDV_net; margin_on_cost = profit / (land_price + costs_ex_land + finance)
- residual_land_value = the land price at which margin equals the target margin (solve by bisection)
- headroom = residual_land_value - expected_land_price (use rating valuation x factor, or asking price when listed)

JV module:
- Landowner takes a share of profit (%) or deferred land payment (X now + Y at completion); compute developer net profit and equity multiple after the JV share.

Margin bands (configurable):
- >= 50% of GDV: label "OUTLIER: verify inputs" (usually indicates a data error or mispriced inputs; show the biggest contributor to the margin)
- 30-50%: "strong"
- 20-30%: "viable"
- below 20%: "reject"
Underwrite on the 25-30% band when comparing deals; 50% is a discovery filter, not an underwriting assumption.

Stress cases shown on every site: construction +15%, sale prices -10%, programme +6 months, rate +1%. Show the worst-case margin.

## 4. Data sources to verify before coding (test each on 3 real parcels and list what is unverified)
- LINZ Data Service: NZ Primary Parcels, NZ Property Titles (title type, estate, area). Owner names are not in open data; they require a paid title search; support importing those results from a CSV/PDF.
- Auckland Council ArcGIS open data: Unitary Plan zones and overlays, flood layers.
- Rating valuations (capital/land value): find the best legitimate source.
- Watercare/Healthy Waters capacity data: find out if any is public; otherwise a manual "unverified" input.
- Comparable sales for new builds: pluggable provider; start with manual input per suburb and typology.

## 4b. Auckland-specific rules to handle
- Zone rules have been changing (Plan Change 78 intensification, Plan Change 120 updates, and later amendments). Always read the live Unitary Plan layers and rule text, show the plan version/date used, and flag when a site is affected by a notified but not yet operative change. Do not hard-code density rules; keep them in config and verify against the current plan.
- Flood and coastal hazard: include post-2023 flood layers and flow paths; flag sites near areas the council has categorised for risk. Treat flood overlap as a high-severity flag.
- Subdivision: Auckland subdivision generally needs resource consent. Capture which subdivision rule applies per zone (find and cite the AUP chapter) rather than assuming.
- Infrastructure: flag wastewater and stormwater constraints where Watercare or Healthy Waters data shows them; otherwise "unverified".
- Suburb scope: let the user restrict to chosen local boards/suburbs in config.

## 5. UI
- Ranked table (sortable/filterable), map, a detail panel per site with gates, flags, yield cases, the feasibility with live-editable inputs, JV scenarios, and stress cases.
- Print/export a one-page site summary (PDF) for use in JV conversations.
- Considered typography and spacing; works well on a laptop.

## 6. Acceptance tests
- Feaso maths: at least 5 hand-calculated cases, including the bisection solve and JV share.
- A fixture of ~20 known sites (mix of development-ready, flood-affected, cross-lease, landlocked); expected gate results hand-checked by me.
- The tool never crashes on missing data; it marks it "unverified" and continues.
- No duplicate rows on re-run; cached lookups.
- Every reject and flag has a reason string.

## 7. Build order
1. Feaso module + tests (no network).
2. Parcel-by-address mode using the existing LINZ and zone code.
3. Constraint screen and yield estimator.
4. Candidate generation from LINZ with filters.
5. Assemblage detection.
6. JV module, stress cases, report/PDF.
7. UI polish.

## 7b. Site database, proposals and one-page feaso (required)
- Persist every candidate site in a database table with: parcel ids, address, area, zone, overlays, title type, assemblage group, gate results, flags, "proposable typologies" (e.g. subdivision into N lots, N townhouses, low-rise apartments), the base/low/high yield, feaso results, stress results, data confidence ("verified"/"unverified" per field), last-checked dates.
- Support a "what can be done here" proposal per site: for each typology allowed by the zone, show yield, indicative GDV, residual land value and the key constraint. Rank typologies per site; keep the best as the headline.
- One-page feaso PDF per site: site photo/map, zone and what it allows, the headline proposal, the feaso table (GDV, costs, margin on GDV and cost, residual land value), stress results, flags and unverified items, and a plain-language "why this site" paragraph. It must show assumptions and sources and mark estimates as estimates.

## 7c. Optional: consent-history check (toggle in config, default OFF)
- For a site, search public Auckland Council resource and building consent records for the address/parcel and nearby parcels (find the lawful public source; do not scrape sites that forbid it).
- Report: any recent or in-progress consent applications on the site (a sign the owner or a competitor already knows the potential), any consented but unbuilt schemes (may be buyable as a consented site), and consents lodged on adjacent sites (possible assemblage competition).
- Output as flags only. Never infer owner intentions. If the source cannot be queried, mark "unverified".

## 7d. Deal tracker (simple)
- Per site: status (candidate, approached, conditional agreement signed, consent lodged, consent granted, sold/JV), key dates, long-stop date, conditions, who pays consent costs, consent budget spent, and notes. Show money at risk before consent is granted.

## 8. Final self-review (required)
List every assumption, every unverified data source, and the three most likely ways the tool gives a wrong answer (especially an inflated margin).
