# Decisions log

Owner decisions are in MASTER_SPEC.md Part 0.4 (numbered 1 to 19; they override everything else). This file records those in short form plus decisions made while building. Newest last.

## Owner decisions (Part 0.4)
1. Stage 3 first; slope right after, before the layout engine, candidate parcels only, open licence-clean elevation data, record source and date.
2. Plan currency check first; mark density outputs "plan version unverified" until resolved.
3. Hosts: retest Geofabrik; Auckland Transport + Council open data as fallback; never bypass health.govt.nz; `docs/sources_manual/` for hand-dropped files.
4. Rest home tool (Part 3 steps 1 to 5) before consent packs; feeds register right after Stage 3.
5. Non-fillable council forms: field-by-field data sheet in portal order plus attachments list; never call anything "pre-filled" unless it is.
6. Forbidden-word scan targets outcome claims, not the word "approved" itself.
7. Regression parcels from published Council decisions; owner spot-checks. Watercare distances for 5 sites, owner verifies.
8. Watercare licence concern covers network GIS only; fee schedules are separate.
9. Storeys unknown from LINZ until plans or licensed/surface data confirm.
10. Unsourceable inputs stay blank and flagged.
11. realestate.co.nz: no scraping, no third-party scrapers; source `blocked`; manual/CSV meanwhile; Trade Me only via official API if terms permit.
12. Offer Builder is a priority: fixed, JV profit share, hybrid; always show cash required and downside.
13. Part 7 is PRIORITY 1. For conversions of existing buildings, natural hazards are information only.
14. AI-drafted drawings allowed if stamped DRAFT; never producer statements, signatures, registration numbers or final fire reports. Engineer preferences go in `docs/ENGINEER_PREFERENCES.md`.
15. Scale design (Part 8): virtual-first, human minutes measured, one-tap Approval Queue, no automated outreach or lodgement without the owner's approval record.
16. Rules stored as `operative` or `proposed` + plan change id; never merged; "depends on PC120" where they differ.
17. Numeric standards stay unverified until the owner verifies them; `ocr_confidence` recorded; `docs/key_standards_check.html` for phone checking.
18. OCR time-boxed to residential/business zones, activity tables, and needed E chapters.
19. Build priority per `docs/BUILD_NOW.md`; everything else LATER. Best Use tab (Part 9) after rest home pipeline and development flow.

## Build decisions (mine)
- 2026-10-17: The five old spec files were never committed to the repo (they existed only as uploads), so there was nothing to `git rm`. `MASTER_SPEC.md` is now the single spec; `CLAUDE.md` is the short pointer.
- Environment: PostgreSQL 16 + PostGIS installed with apt in the sandbox (no Docker daemon). `scripts/db_up.sh` restarts it. Backups: `make backup` writes to `backups/` (gitignored, sandbox-local: copy off-sandbox when a server exists).
- Git history was rewritten with `git filter-repo` to remove the committed LINZ key; branch force-pushed. The key must still be rotated by the owner.
- Rules corpus built from Council's official chapter PDFs with OCR repair (text layers drop content). Quote-matching is not the same as owner verification; see decision 17.
- Plan currency: loaded zone layer = operative AUP (fully operative 23 Jul 2026). PC120 is proposed (submissions closed 24 Sep 2026) and not applied.
- 2026-10-18 (autopilot): the earlier instruction "do not start the development-site flow until I say" is superseded by the owner's autopilot list, which includes it (item E). Order follows the owner's list.
- 2026-10-18 (autopilot): demo data is labelled DEMO (source_id `DEMO-n`), uses invented rent and bedrooms on real addresses, is removable with `make demo-clear`, and never writes your saved inputs.
- 2026-10-18 (autopilot): Trade Me connector built against the API as I know it, kept OFF and marked UNVERIFIED until keys and terms; CSV remains the route. CRM leads can be created only while outreach_enabled is true (routes gated).
- 2026-10-18 (autopilot): bulk screening table is analytics.rh_screen (regenerable, rebuilt by make screen), not core.rh_screen as the spec names it, so it stays out of the small user-data backup. Screening gfa_per_bed is a flagged placeholder (60 m2, cautious).

## Staffing default: 1 staff position per 3 beds (owner instruction)
The owner changed the default from 4 positions per 8 beds to 1 per 3 beds (stored as 2.666667 positions per 8 beds in config/deal_assumptions.yaml). The roster cover multiplier (1.4) still applies on top. A value saved in My inputs still overrides this default.

## Profit target: $1,000 net per bed per week (owner instruction)
Saved as profit_per_bed_per_week = 1000 in config/deal_assumptions.yaml. The Quick answer on the Offer tab uses it as the profit floor (after running costs, retrofit repayment and the rent paid). At the owner's fee of $1,600 per bed per week and the current cost placeholders it cannot be met at any rent; the screen says so and shows the fee that would meet it.

## Owner's cost figures saved as My inputs (2026-10-19)
From the owner's own sums for a 6-bed home: fee $1,600 a bed a week, 2 staff in total at $800 each (1 per 3 beds, no cover multiplier), about $1,000 a week of everything else including food (saved as $167 per occupied bed), 100% occupancy, no separate manager, clinical lead, cook, utilities, insurance, repairs or audit lines (the owner counts them inside the misc figure). Saved in the database as owner-entered, not in the config files. The cautious placeholders for those lines are no longer used.

## Staffing basis (owner decision 2026-10-19, replaces the 1.0 saved earlier the same day)
Default: $800 per person employed with the 1.4 cover multiplier, 1 position per 3 beds. The Quick answer shows the per-post alternative (multiplier 1.0) side by side, labelled, and the offers use the default row. Saved as owner-entered in My inputs.

## Owner delegates rule sourcing and checking (2026-10-19)
The owner said the rules are public and the tool should find and check them itself. Done where the source is reachable: (1) AUP Chapter E27 Transport vehicle access (width table, gradient table) is now used by the development flow (config/transport_rules.yaml, every quote tested against the Council text); (2) all 144 operative numeric rules were cross-checked against the Council PDFs by an independent script (docs/RULES_CROSSCHECK.md). This is a **tool cross-check, not an owner confirmation**: rules stay owner_verified=false, and the screens still say so. Not reachable by script, so not done: Ngā Paerewa (licensed), and the Building Code / Acceptable Solutions (building.govt.nz and legislation.govt.nz block scripts and are not bypassed).

## Pre-push gate and parking assumption (owner instructions, 2026-10-19)
- Git hook `.githooks/pre-push` (installed with `make install-hooks`, which sets core.hooksPath) runs `scripts/run_tests_safely.sh`: the full suite must pass before any push; it saves and restores your saved inputs and demo listings because the suite clears them. Never push with `--no-verify`.
- Parking spaces per unit is an editable, flagged assumption on the Develop tab (blank = 2, from config/transport_rules.yaml). The report shows the unit count and driveway result at 0, 1 and 2.
- Rules stay `owner_verified = false` until the owner confirms the spot-checks; nothing was relabelled.
- The four bed rules can each be typed with a clause, or marked "not stated in the standard" by the owner after checking their own copy.

## Development Site Finder (owner spec docs/sitefinder/SPEC.md, 2026-11-28)
- Built as package `backend/sitefinder/` in this repo, reusing core.sites, zone lookup, overlays and rules; its own tables go in a separate `sitefinder` PostGIS schema (owner decision 2026-11-28, instead of SQLite, because assemblage needs spatial queries).
- All thresholds and assumptions in `config/sitefinder.yaml` (the spec's "config.yaml"; kept with the other config files).
- New feaso in `backend/sitefinder/feaso.py` (RLV bisection, finance on average drawn balance iterated with land in the balance, GST toggle, JV). The existing `backend/app/devfin.py` is left unchanged for the existing Develop tab.
- Defaults: percentages carry cautious placeholders flagged `placeholder: true`; dollar rates (build cost/m2, contributions, infrastructure, consenting, sale prices) stay blank and give "needs input". Reconciles the spec's "defaults flagged as placeholders" with 0.4 item 10 (see CONFLICTS 12).
- JV: the landowner shares profit only when it is positive; a loss stays with the developer. Equity multiple is None when the loan covers all costs.
