-- Development Site Finder schema (docs/sitefinder/SPEC.md). Idempotent. Natural keys so re-runs upsert and never duplicate rows.
CREATE SCHEMA IF NOT EXISTS sitefinder;

-- One row per candidate site: a single parcel, or an assemblage of touching parcels (site_key = sorted parcel ids joined by '+').
CREATE TABLE IF NOT EXISTS sitefinder.sites (
  site_key text PRIMARY KEY,
  parcel_ids bigint[] NOT NULL,
  assemblage_group text,                 -- shared by single-parcel rows that belong to an assemblage candidate
  address text, suburb text, area_m2 numeric,
  zone_name text, zone_share numeric, overlays text[], overlay_shares jsonb,
  title_refs text[], title_types text[],
  source text NOT NULL DEFAULT 'linz',   -- linz (off-market) | listing | address
  listing_id bigint,
  record jsonb NOT NULL,                 -- the site record the screen ran on (inputs)
  confidence jsonb NOT NULL,             -- per field: {status: verified|unverified, source, checked}
  gates jsonb, flags jsonb, rejected boolean, reject_reason text,
  yields jsonb, proposals jsonb, headline jsonb, proposable_typologies text[],
  feaso jsonb, stress jsonb,
  score numeric, score_reason text,
  assumptions jsonb, plan_version jsonb,
  geom geometry(MultiPolygon, 2193),
  first_seen timestamptz NOT NULL DEFAULT now(), last_checked timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS sf_sites_geom_gix ON sitefinder.sites USING gist (geom);
CREATE INDEX IF NOT EXISTS sf_sites_score_ix ON sitefinder.sites (score DESC NULLS LAST);

-- Owner details: ONLY from title searches the user imports (never bulk-loaded). Minimum data, with source and purpose.
CREATE TABLE IF NOT EXISTS sitefinder.title_imports (
  title_no text PRIMARY KEY,
  owners text[],                         -- as on the title search
  estate text, legal_access text,        -- e.g. 'yes: ROW easement B123' / 'no'
  easements_covenants text[],
  source text NOT NULL, search_date date, purpose text NOT NULL DEFAULT 'development approach for this site',
  imported_at timestamptz NOT NULL DEFAULT now()
);

-- Listings via the ListingSource interface (paste / CSV / API stub). Natural key: source + source_ref, else normalised address.
CREATE TABLE IF NOT EXISTS sitefinder.listings (
  id bigserial PRIMARY KEY,
  source text NOT NULL, source_ref text, address text NOT NULL, address_norm text NOT NULL,
  asking_price numeric, url text, notes text, parcel_id bigint, match_note text,
  imported_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (source, address_norm)
);

-- Feaso runs saved from the detail panel (live-edited inputs), kept with the assumptions they used.
CREATE TABLE IF NOT EXISTS sitefinder.feaso_runs (
  id bigserial PRIMARY KEY, site_key text NOT NULL REFERENCES sitefinder.sites(site_key) ON DELETE CASCADE,
  typology text NOT NULL, inputs jsonb NOT NULL, outputs jsonb NOT NULL, jv jsonb, stress jsonb, assumptions jsonb,
  created_at timestamptz NOT NULL DEFAULT now()
);

-- Deal tracker (spec 7d).
CREATE TABLE IF NOT EXISTS sitefinder.deals (
  site_key text PRIMARY KEY REFERENCES sitefinder.sites(site_key) ON DELETE CASCADE,
  status text NOT NULL DEFAULT 'candidate' CHECK (status IN ('candidate','approached','conditional agreement signed','consent lodged','consent granted','sold/JV','dropped')),
  key_dates jsonb NOT NULL DEFAULT '{}', long_stop_date date, conditions text, consent_costs_paid_by text,
  consent_budget numeric, consent_spent numeric NOT NULL DEFAULT 0, deposit_at_risk numeric NOT NULL DEFAULT 0, notes text,
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS sitefinder.deal_events (
  id bigserial PRIMARY KEY, site_key text NOT NULL REFERENCES sitefinder.deals(site_key) ON DELETE CASCADE,
  at timestamptz NOT NULL DEFAULT now(), from_status text, to_status text, note text
);

-- Cached external lookups (address geocode, live layer checks), keyed by request.
CREATE TABLE IF NOT EXISTS sitefinder.lookup_cache (
  key text PRIMARY KEY, value jsonb NOT NULL, fetched_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS sitefinder.runs (
  id bigserial PRIMARY KEY, kind text NOT NULL, params jsonb, started_at timestamptz NOT NULL DEFAULT now(), finished_at timestamptz,
  candidates int, rejected int, upserted int, errors jsonb
);

DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_rw') THEN
    GRANT USAGE ON SCHEMA sitefinder TO app_rw;
    GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA sitefinder TO app_rw;
    GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA sitefinder TO app_rw;
  END IF;
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'ai_readonly') THEN
    GRANT USAGE ON SCHEMA sitefinder TO ai_readonly;
    GRANT SELECT ON sitefinder.sites, sitefinder.deals TO ai_readonly;   -- not title_imports (owner names)
  END IF;
END $$;

-- Read-only access for the app role to the public layers the Site Finder reads (open data; LINZ titles carry no owner names).
DO $$ DECLARE t text; BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='app_rw') THEN
    GRANT USAGE ON SCHEMA raw TO app_rw;
    FOR t IN SELECT table_name FROM information_schema.tables WHERE table_schema='raw' AND (table_name IN ('linz_parcels','linz_titles','linz_addresses','ac_boundary_local_board')
             OR table_name LIKE 'ac\_ov\_%' OR table_name LIKE 'ac\_hz\_%') LOOP
      EXECUTE format('GRANT SELECT ON raw.%I TO app_rw', t); END LOOP;
  END IF;
END $$;
