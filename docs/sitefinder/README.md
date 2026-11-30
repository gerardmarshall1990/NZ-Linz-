# Development Site Finder (Auckland)

Finds off-market land (LINZ parcels) and on-market land (listings you paste or upload) that could take subdivision or medium/high-density
development, screens it, works out what is proposable, runs a residual land value feasibility with stress cases and JV scenarios, and
produces a ranked list and a one-page feaso PDF per site. Spec: `docs/sitefinder/SPEC.md`. Code: `backend/sitefinder/`. Config: `config/sitefinder.yaml`.

It is a **screening tool**: yields are rough, rates are yours, and anything it cannot confirm from a source is shown as **unverified**.

## Setup
0. System packages on a fresh sandbox (Ubuntu 24.04, PostgreSQL 16): `apt-get install -y postgresql-16-postgis-3 postgresql-16-pgvector gdal-bin tesseract-ocr poppler-utils`
   (the rules step fails without pgvector). The PDF uses the Carlito font (`fonts-crosextra-carlito`) if present, else Liberation/DejaVu.
1. Database (once per cloud session): `pg_ctlcluster 16 main start` (or `make up`), then `make bootstrap` (whole Auckland about 3 to 4.5 hours;
   set `SLICE_BBOX=minE,minN,maxE,maxN` in `.env` for a quick area). `make app-db` creates the `sitefinder` schema (`db/sql/98_sitefinder.sql`).
2. `.env` needs `LINZ_API_KEY` (used in the URL path: `services;key=.../wfs`), the database passwords and `APP_PASSWORD` (login).
3. Overland flow paths: `python3 scripts/ingest_auckland.py hz_overland_flow` (added for the Site Finder; also part of `make refresh-auckland`).
4. Enter your numbers in `config/sitefinder.yaml`: build cost per m2, contributions, infrastructure, consenting, finance, and at least one
   comparable sale per suburb and typology under `comparables`. Until then the feaso shows "needs input" and no figures.
5. `make app` and open `http://127.0.0.1:8000/sitefinder` (log in first).

## Commands
| What | How |
|---|---|
| Screen one address | UI box "Screen address", or `POST /api/sf/address {"address": "..."}` |
| Off-market run (all candidates + assemblages in scope) | UI "Run off-market", or `python3 -c "from backend.sitefinder import pipeline; print(pipeline.run_candidates())"` |
| Listings (paste: `address | price | url` per line, or CSV `address,price,url`) | UI "Paste listings" (`/api/sf/listings/paste`, `/api/sf/listings/csv`) |
| Title search results you ordered | UI "Import titles" (CSV: title_no, owners, estate, legal_access, easements_covenants, source, search_date) |
| Ranked CSV | `/api/sf/sites.csv` |
| Live workbook (Google Sheets / Excel) | `python3 -m backend.sitefinder.workbook out/sitefinder/site_finder.xlsx`, then upload to Drive (converts to a Google Sheet). Inputs tab drives every result; Sites tab has filters, a lot-scale rank and the full feaso per row as formulas; Dashboard has the top 20, suburb summary and charts |
| Auckland-wide export (split for Google Sheets) | Uploads from a session are limited to about 3 MB per file, so split by area: `python3 -m backend.sitefinder.workbook out/sitefinder/auckland_5plus_part1.xlsx --min-units=5 --lat-band=-36.86, --label="..."` (bands used on 2026-11-30: north of -36.86, -36.90 to -36.86, -36.94 to -36.90, south of -36.94; about 4,100 to 4,700 sites and 2.3 MB each). After upload, in Google Sheets replace `_xlws.FILTER` with `FILTER` (Find and replace, search in formulas) or the suburb medians show #NAME?. |
| One-page PDF | detail panel "One-page PDF" (`/api/sf/sites/{site_key}/pdf`) |
| Tests | `make test` (all) or `pytest tests/test_sitefinder_*.py` |

Re-runs upsert by `site_key` (sorted parcel ids joined by `+`), so they never duplicate rows. Every row stores the record it was screened on,
per-field confidence (verified/unverified + source), gates, flags, yields, proposals, feaso, stress, assumptions and the plan version, with `last_checked`.

## Pipeline
1. **Candidates (off-market):** `core.sites` parcels in `gates.target_zones`, area >= `gates.min_site_m2`, within `scope` (local boards / suburbs).
2. **Listings (on-market):** `ListingSource` interface: `PasteSource`, `CsvSource`, `ApiSource` (stub, returns nothing). Trade Me and
   realestate.co.nz are never scraped. Each listing is matched to a parcel by LINZ address; the asking price becomes the expected land price.
3. **Assemblage:** touching parcels (shared boundary >= 3 m) in target zones on the same title record, or with the same owner in title
   searches you imported. Each group is screened as one site; its members keep `assemblage_group`.
4. **Gates (reject with a reason):** zone, area, access (reject only when an imported title search shows no legal access), major overlay
   covering >= `blocking_min_share` of the site, leasehold or unit title (unless `whole_complex`). Missing data gives **unverified**, never a pass.
5. **Flags:** flood plain / flood-prone / flood-sensitive / coastal inundation and overland flow paths (high), partial major overlay, heritage,
   special character and viewshafts, cross lease, multiple titles in an assemblage, split zone, PC120 (notified, not operative), landslide;
   infrastructure capacity, contamination (HAIL) and slope are always flagged unverified.
6. **Yield:** per typology the zone allows (subdivision lots, townhouses, low-rise apartments): low / base / high from area, access deduction
   and land-per-unit figures in config (placeholders) or, for lots, the minimum net site area from `analytics.rules`. The low case removes the flooded share.
7. **Proposals and feaso:** for each typology: GDV (your comparable), residual land value at the target margin, headroom against the asking
   price (or rating valuation x factor, once you have a source), stress cases and margin band. Best RLV is the headline.
8. **Rank:** headroom (or RLV, or yield when the feaso needs input), discounted 25% per high-severity flag and 10% per unverified gate. The
   reason is stored with the score.

## Feasibility (backend/sitefinder/feaso.py)
- `GDV_net = GDV_gross / 1.15` when GST-registered (toggle). Costs are entered GST-exclusive when registered.
- `costs_ex_land = construction + prelims + fees + contingency + contributions + infrastructure + consenting + selling`
  (prelims on construction; fees and contingency on construction + prelims; selling on GDV_net).
- Finance: capitalised interest on the average drawn balance `LTC x (land + drawdown_factor x funded costs + 0.5 x finance)`, iterated.
- `profit = GDV_net - costs_ex_land - land - finance`; margins on GDV and on cost; RLV by bisection; `headroom = RLV - expected land price`.
- Bands on margin on GDV: >= 50% "OUTLIER: verify inputs" (shows the biggest levers), 30-50% strong, 20-30% viable, < 20% reject.
  Underwrite on 25-30%.
- Stress: construction +15%, sale prices -10%, programme +6 months, rate +1 pt, each and all combined (worst case), land held fixed.
- JV: any mix of payment now (funded, carries interest), payment at completion (no interest) and landowner profit share (upside only);
  developer net profit and equity multiple.

## Config reference (`config/sitefinder.yaml`)
| Key | Meaning |
|---|---|
| `scope.local_boards`, `scope.suburbs` | restrict candidates (empty = all Auckland loaded) |
| `gates.target_zones` | zones whose typologies are targeted; others are rejected |
| `gates.min_site_m2` | minimum site area |
| `gates.reject_title_types` | title types rejected (LINZ values: Leasehold, Unit Title) |
| `gates.blocking_overlays`, `gates.blocking_min_share` | major overlays and the share of site that rejects |
| `bands`, `stress` | margin bands and stress cases |
| `feaso_defaults` | defaults used only where an input is blank; `placeholder: true` marks cautious placeholders |
| `typologies` | which zones allow which typology and the land-per-unit / GFA screening figures (placeholders) |
| `access_deduction_pct` | site share lost to access when more than 2 units |
| `comparables` | your comparable new-build sales: suburb, typology, price, gst_inclusive, source, date |
| `expected_land_price.rating_valuation_factor` | used only if you load rating valuations from a licensed source |
| `consent_history_check` | spec 7c, default false |

## Data sources (verified 2026-11-28 on 3 parcels: Lot 40 DP 17576 Mt Albert, Lot 3 DP 197304 Papatoetoe, Lot 1 DP 530328 Glenfield)
| Source | Status |
|---|---|
| LINZ NZ Primary Parcels (layer-50772), NZ Property Titles (layer-50804), title estates (table-51566) | verified; title type values include Freehold, Cross lease, Unit Title, Leasehold |
| Auckland Council Unitary Plan base zone, flood plains / prone / sensitive, overland flow paths | verified (zone is the largest-overlap zone; edge touches return neighbouring zones) |
| Heritage, SEA, special character, viewshafts | queried without error; hit path not yet seen on the 3 test parcels |
| PC120 property summary layers | partly verified (93,838 properties in the revised layer; absence not yet shown to mean unaffected) |
| Rating valuations | **unverified**: not openly published (Reval24 layer has no values) |
| Watercare / Healthy Waters capacity | **unverified**: only pipe/asset layers; Watercare network data is licence-restricted (not loaded) |
| Slope, HAIL contamination, consent history | **unverified**: not loaded / no open source identified |
| Owner names | never bulk-loaded; only from title searches you import |

## Known limitations
- Yields are area-based screening figures, not layouts. The existing Develop tab's layout engine (`backend/app/devlayout.py`) can test-fit a site.
- Road frontage is the site boundary within 0.5 m of a LINZ road parcel: approximate, and it cannot see rights of way.
- Minimum lot sizes come from the rules corpus and are not yet confirmed by you (`owner_verified = false`).
- PC120 is shown as a flag; proposals use the operative zone.
- Comparable sales are manual; no licensed sales feed.
- The PDF draws the site from parcel linework (no aerial photo: imagery is not loaded).
- **Existing land use is not known.** The tool cannot tell a school, church, shopping centre or retirement village from a house lot. It flags
  large existing footprints and sites over 1 ha, but some institutional sites still rank highly (for example 1062 New North Road, Mount Albert,
  labelled Elim Christian College on OpenStreetMap, ranked first in the 2026-11-28 Mount Albert run). Check the map before approaching.
- **Rules corpus in a fresh sandbox:** on 2026-11-28 the OCR step in a new sandbox missed one H4 standard heading, so `scripts/load_rules.py`
  refused 46 seed rules and `analytics.rules` stayed empty. The Site Finder then shows subdivision yields as unverified (no minimum lot size).
  The main database built earlier is not affected; the cause (likely a different tesseract version) is not yet confirmed.
