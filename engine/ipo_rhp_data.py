"""Figures from SEBI filings (published by engine/ipo_rhp_job.py) joined to the IPO rows of the 10-minute build. Standard library only.

`load_facts` reads ipo-rhp/facts.json from the data branch (else the previous build's copy), `attach` adds a compact `rhp` block to each IPO row whose
company has a readable filing. Matching is by company name; an ambiguous match attaches nothing rather than the wrong company's figures.
"""
import json

from . import fetch
from .ipo_rhp_job import company_key

RAW_URL = "https://raw.githubusercontent.com/{repo}/data/ipo-rhp/facts.json"
USABLE = ("parsed", "partial")
YEARS_KEPT = 3
MIN_SUBSET_WORDS = 2


def _valid(data):
    return isinstance(data, dict) and data.get("v") == 1 and isinstance(data.get("filings"), list)


def load_facts(repo, previous, getter=fetch.http_get):
    """(filings, generated_at) from the data branch, else the previous publish's copy, else ([], None). Never raises."""
    for source in ([RAW_URL.format(repo=repo)] if repo else []):
        try:
            data = json.loads(getter(source, retries=1, timeout=30))
            if _valid(data):
                return data["filings"], data.get("generated_at")
        except Exception:
            pass
    if _valid(previous):
        return previous["filings"], previous.get("generated_at")
    return [], None


def _rank(filing):
    return (filing.get("kind") == "rhp", filing.get("status") == "parsed", filing.get("filed") or "")


def _compact(filing):
    fy = filing.get("fy") or {}
    years = sorted(fy)[-YEARS_KEPT:]
    stub = filing.get("stub") or {}
    latest_stub = max(stub) if stub else None
    return {"name": filing.get("name"), "kind": filing.get("kind"), "filed": filing.get("filed"), "page": filing.get("page"),
            "status": filing.get("status"), "latest_fy": filing.get("latest_fy"), "fy": {y: fy[y] for y in years},
            "stub": {latest_stub: stub[latest_stub]} if latest_stub else {}, "derived": filing.get("derived") or {}}


def _match(key, by_key):
    if key in by_key:
        return by_key[key]
    words = set(key.split())
    found = {}
    for other, filing in by_key.items():
        other_words = set(other.split())
        small, big = (words, other_words) if len(words) <= len(other_words) else (other_words, words)
        if len(small) >= MIN_SUBSET_WORDS and small <= big:
            found[other] = filing
    return next(iter(found.values())) if len(found) == 1 else None


def attach(rows, filings):
    """Add row["rhp"] to every IPO row that has a usable filing. Returns how many rows got one."""
    by_key = {}
    for filing in sorted((f for f in filings if f.get("status") in USABLE and f.get("fy") and f.get("key")), key=_rank):
        by_key[filing["key"]] = filing                  # sorted ascending, so the best filing for a company is written last
    matched = 0
    for row in rows or []:
        row.pop("rhp", None)
        filing = _match(company_key(row.get("name")), by_key) if row.get("name") else None
        if filing:
            row["rhp"] = _compact(filing)
            matched += 1
    return matched
