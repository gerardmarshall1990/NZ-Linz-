"""On-market candidates through a ListingSource interface. No scraping: Trade Me and realestate.co.nz HTML are never fetched.
Sources: PasteSource (text you paste: one listing per line, "address | price | url"), CsvSource (columns address, price, url, source_ref, notes),
ApiSource (stub: returns nothing until an official API with permitted terms is configured)."""
from __future__ import annotations
import csv, io, re
from abc import ABC, abstractmethod
from dataclasses import dataclass
from backend.app.db import conn
from . import pipeline


@dataclass
class Listing:
    address: str
    asking_price: float | None = None
    url: str | None = None
    source_ref: str | None = None
    notes: str | None = None


def _price(s) -> float | None:
    if s is None: return None
    s = str(s).strip().lower().replace(",", "").replace("$", "")
    m = re.match(r"^([\d.]+)\s*(m|k)?$", s)
    if not m: return None                     # "by negotiation", "auction": no price (left blank, not guessed)
    v = float(m.group(1)); return v * 1_000_000 if m.group(2) == "m" else v * 1_000 if m.group(2) == "k" else v


class ListingSource(ABC):
    name: str
    @abstractmethod
    def listings(self) -> list[Listing]: ...


class PasteSource(ListingSource):
    name = "paste"
    def __init__(self, text: str): self.text = text
    def listings(self):
        out = []
        for line in self.text.splitlines():
            if not line.strip(): continue
            parts = [p.strip() for p in line.split("|")]
            out.append(Listing(address=parts[0], asking_price=_price(parts[1]) if len(parts) > 1 else None, url=parts[2] if len(parts) > 2 else None))
        return out


class CsvSource(ListingSource):
    name = "csv"
    def __init__(self, text: str): self.text = text
    def listings(self):
        return [Listing(address=r["address"].strip(), asking_price=_price(r.get("price")), url=r.get("url") or None, source_ref=r.get("source_ref") or None, notes=r.get("notes") or None)
                for r in csv.DictReader(io.StringIO(self.text)) if (r.get("address") or "").strip()]


class ApiSource(ListingSource):
    """Placeholder for an official listings API (e.g. Trade Me's developer API once its terms permit our use). Returns nothing."""
    name = "api"
    def listings(self): return []


def norm(address: str) -> str: return " ".join(re.sub(r"[,.]", " ", address.lower()).split())


def ingest(src: ListingSource) -> dict:
    """Store listings (upsert on source + address), match each to a parcel, and screen the matched site with its asking price."""
    out = {"stored": 0, "matched": 0, "unmatched": [], "screened": []}
    for l in src.listings():
        hits = pipeline.find_parcels(l.address)
        pid = hits[0]["parcel_id"] if len(hits) == 1 else None
        note = "matched" if pid else ("no LINZ address match" if not hits else f"{len(hits)} possible parcels: check the address")
        with conn() as c:
            lid = c.execute("""INSERT INTO sitefinder.listings (source, source_ref, address, address_norm, asking_price, url, notes, parcel_id, match_note)
                               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (source, address_norm) DO UPDATE SET asking_price=EXCLUDED.asking_price, url=EXCLUDED.url,
                               notes=EXCLUDED.notes, parcel_id=EXCLUDED.parcel_id, match_note=EXCLUDED.match_note, imported_at=now() RETURNING id""",
                            (src.name, l.source_ref, l.address, norm(l.address), l.asking_price, l.url, l.notes, pid, note)).fetchone()["id"]
        out["stored"] += 1
        if not pid: out["unmatched"].append({"address": l.address, "reason": note}); continue
        out["matched"] += 1
        extra = {"listing": {"asking_price": l.asking_price, "source": f"{src.name} listing {l.url or l.address}"}} if l.asking_price else {}
        out["screened"].append(pipeline.run_site([pid], "listing", extra, listing_id=lid))
    return out
