"""Deal tracker (spec 7d): status, key dates, long-stop, conditions, who pays consent costs, consent spend, money at risk before consent."""
from __future__ import annotations
from psycopg.types.json import Jsonb
from backend.app.db import conn

STATUSES = ["candidate", "approached", "conditional agreement signed", "consent lodged", "consent granted", "sold/JV", "dropped"]
PRE_CONSENT = {"candidate", "approached", "conditional agreement signed", "consent lodged"}
FIELDS = ("status", "key_dates", "long_stop_date", "conditions", "consent_costs_paid_by", "consent_budget", "consent_spent", "deposit_at_risk", "notes")


def money_at_risk(d: dict) -> dict:
    """Before consent is granted, what you would lose if it fails: consent spend you pay + deposit at risk."""
    pays = (d.get("consent_costs_paid_by") or "me").lower() in ("me", "developer", "us")
    spent = float(d.get("consent_spent") or 0) if pays else 0.0
    risk = spent + float(d.get("deposit_at_risk") or 0) if d.get("status") in PRE_CONSENT else 0.0
    left = (float(d["consent_budget"]) - float(d.get("consent_spent") or 0)) if d.get("consent_budget") is not None else None
    return {"money_at_risk": risk, "consent_budget_remaining": left, "pre_consent": d.get("status") in PRE_CONSENT}


def get(site_key: str) -> dict | None:
    with conn() as c:
        d = c.execute("SELECT * FROM sitefinder.deals WHERE site_key=%s", (site_key,)).fetchone()
        if not d: return None
        d["events"] = c.execute("SELECT at, from_status, to_status, note FROM sitefinder.deal_events WHERE site_key=%s ORDER BY at", (site_key,)).fetchall()
    return {**d, **money_at_risk(d)}


def upsert(site_key: str, data: dict) -> dict:
    data = {k: v for k, v in data.items() if k in FIELDS}
    if data.get("status") and data["status"] not in STATUSES: raise ValueError(f"status must be one of {STATUSES}")
    with conn() as c:
        old = c.execute("SELECT status FROM sitefinder.deals WHERE site_key=%s", (site_key,)).fetchone()
        if not old: c.execute("INSERT INTO sitefinder.deals (site_key) VALUES (%s)", (site_key,))
        for k, v in data.items():
            c.execute(f"UPDATE sitefinder.deals SET {k}=%s, updated_at=now() WHERE site_key=%s", (Jsonb(v) if k == "key_dates" else v, site_key))
        new = data.get("status")
        if new and (not old or old["status"] != new):
            c.execute("INSERT INTO sitefinder.deal_events (site_key, from_status, to_status, note) VALUES (%s,%s,%s,%s)", (site_key, old["status"] if old else None, new, data.get("notes")))
    return get(site_key)


def board() -> list[dict]:
    with conn() as c:
        rows = c.execute("""SELECT d.*, s.address, s.headline->>'label' typology FROM sitefinder.deals d JOIN sitefinder.sites s USING (site_key) ORDER BY d.updated_at DESC""").fetchall()
    return [{**r, **money_at_risk(r)} for r in rows]
