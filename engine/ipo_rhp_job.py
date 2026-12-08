"""The scheduled job that reads IPO filings from SEBI: python -m engine.ipo_rhp_job [--publish] [--max-new N] [--dry-run]

Reads SEBI's public listings of Red Herring Prospectuses and draft RHPs, downloads each NEW filing's short abridged prospectus (never the 5-17 MB
full document), extracts the key financial figures (engine/ipo_rhp.py) and stores them on the `data` branch:

    ipo-rhp/facts.json     one entry per filing: company, filing date, link to SEBI's page, figures in Rs crore per financial year
    ipo-rhp/status.json    what the last run did (counts, errors)

Only facts and a link are stored, never document text. SEBI's copyright policy asks for permission before material is reproduced, so the site
shows the figures with the source named and a link back to SEBI. The job reads two listing pages and a few small files per run, pauses between
requests, and identifies itself in the User-Agent. Needs the optional `pypdf` package (installed by the workflow); the 10-minute build never does.
Exit code is 0 when SEBI is unreachable or a filing cannot be read: a missing RHP block is not a failed deploy.
"""
import argparse
import html
import io
import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine import fetch, ipo_rhp, ledger_git          # noqa: E402

USER_AGENT = "stock-signals-app/1.0 (+https://github.com/marketsignals-app/market-signals-app)"
LISTING = "https://www.sebi.gov.in/sebiweb/home/HomeAction.do?doListing=yes&sid=3&ssid=15&smid={smid}"
LISTINGS = (("rhp", LISTING.format(smid=11)), ("draft", LISTING.format(smid=10)))
RAW_URL = "https://raw.githubusercontent.com/{repo}/data/ipo-rhp/facts.json"
PARSER = 1                    # raise when ipo_rhp.py improves: stored filings are read again, a few per run
MAX_PDF_BYTES = 3_000_000
LOOKBACK_DAYS = 150
KEEP_DAYS = 400
MAX_ATTEMPTS = 3
PAUSE_SECONDS = 2.0

_ROW = re.compile(r'<td>([A-Z][a-z]{2} \d\d, \d{4})</td>\s*<td><a href="([^"]+)"[^>]*title="([^"]*)"')
_PDF = re.compile(r"""(https://www\.sebi\.gov\.in/sebi_data/commondocs/[^'"<>]+?\.pdf)""", re.I)
_SKIP = re.compile(r"addendum|corrigendum|price band", re.I)
_SUFFIX = re.compile(r"\s*[-–—�]+\s*(?:u?d?rhp\b.*|red herring.*)$", re.I)
_NOISE = re.compile(r"\b(?:limited|ltd|private|pvt)\b|\(india\)")


def company_key(name):
    """Name -> comparison key shared with the IPO rows: lower case, no 'Limited', no punctuation."""
    text = _NOISE.sub(" ", (name or "").lower().replace("&", " and "))
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def company_name(title):
    text = html.unescape(title.split("<")[0]).strip()
    return _SUFFIX.sub("", text).strip(" -–—�.")


def parse_listing(page):
    """Listing page HTML -> [{"filed", "page", "name"}], newest first; addenda, corrigenda and price-band notices are left out."""
    rows = []
    for day, link, title in _ROW.findall(page):
        text = html.unescape(title)
        if _SKIP.search(text.split("<")[0]) or not link.startswith("https://www.sebi.gov.in/"):
            continue
        filed = datetime.strptime(day, "%b %d, %Y").date().isoformat()
        rows.append({"filed": filed, "page": link, "name": company_name(title)})
    return rows


def parse_detail(page):
    """A filing's SEBI page -> URL of its abridged prospectus (small PDF under /commondocs/), or None."""
    found = _PDF.search(page)
    return urllib.parse.quote(found.group(1), safe=":/%()&=.-_") if found else None


def get_text(url):
    return fetch.http_get(url, headers={"User-Agent": USER_AGENT}, timeout=30).decode("utf-8", "replace")


def get_pdf(url):
    """The PDF's bytes, refusing anything over MAX_PDF_BYTES (an abridged prospectus is under 1 MB)."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            data = response.read(MAX_PDF_BYTES + 1)
    except (urllib.error.URLError, TimeoutError, ConnectionError) as err:
        raise fetch.FetchError(f"{url}: {err}")
    if len(data) > MAX_PDF_BYTES:
        raise fetch.FetchError("file is larger than 3 MB, so it is not an abridged prospectus")
    return data


def to_text(data):
    return ipo_rhp.extract_text(io.BytesIO(data))


def _entry(listed, kind):
    return {"page": listed["page"], "kind": kind, "name": listed["name"], "key": company_key(listed["name"]), "filed": listed["filed"],
            "parser": PARSER, "attempts": 0, "status": "new", "fetched": None}


def _read(entry, now, get_text, get_pdf, to_text):
    """Fill `entry` from its SEBI page and abridged prospectus. Sets status: parsed | partial | unreadable | no_summary | error."""
    entry["attempts"] += 1
    entry["fetched"] = now.isoformat(timespec="seconds")
    entry.pop("error", None)
    pdf = parse_detail(get_text(entry["page"]))
    if not pdf:
        entry["status"] = "no_summary"
        return
    entry["pdf"] = pdf
    facts = ipo_rhp.parse(to_text(get_pdf(pdf)))
    entry.update(parser=PARSER, latest_fy=facts["latest_fy"], fy=facts["fy"], stub=facts["stub"], derived=facts["derived"], issues=facts["issues"])
    entry["status"] = "parsed" if facts["ok"] else ("partial" if facts["fy"] else "unreadable")


def _wanted(entry, today):
    if (today - datetime.fromisoformat(entry["filed"]).date()).days > LOOKBACK_DAYS:
        return False
    if entry.get("parser") != PARSER:
        return True
    return entry["status"] in ("new", "no_summary", "error") and entry["attempts"] < MAX_ATTEMPTS


def run(now, stored, getter=get_text, pdf_getter=get_pdf, converter=to_text, max_new=10, sleep=time.sleep, pause=PAUSE_SECONDS, log=print):
    """(filings, summary): `stored` is the previous publish's filings. One run reads at most `max_new` filings, newest first."""
    by_page = {f["page"]: f for f in stored}
    summary = {"listed": 0, "read": 0, "parsed": 0, "partial": 0, "failed": 0, "errors": []}
    listed = []
    for kind, url in LISTINGS:
        try:
            rows = parse_listing(getter(url))
        except fetch.FetchError as err:
            summary["errors"].append(f"{kind} listing: {err}")
            continue
        listed += [(kind, row) for row in rows]
        sleep(pause)
    summary["listed"] = len(listed)
    for kind, row in listed:
        by_page.setdefault(row["page"], _entry(row, kind))
    todo = sorted((f for f in by_page.values() if _wanted(f, now.date())), key=lambda f: f["filed"], reverse=True)[:max_new]
    for entry in todo:
        try:
            _read(entry, now, getter, pdf_getter, converter)
        except ImportError:
            raise
        except (fetch.FetchError, OSError, ValueError, KeyError) as err:
            entry["status"], entry["error"] = "error", str(err)[:200]
            summary["errors"].append(f"{entry['name']}: {err}"[:240])
        summary["read"] += 1
        outcome = entry["status"]
        summary["parsed" if outcome == "parsed" else "partial" if outcome == "partial" else "failed"] += 1
        log(f"{entry['name']}: {outcome}")
        sleep(pause)
    cutoff = (now.date() - timedelta(days=KEEP_DAYS)).isoformat()
    kept = sorted((f for f in by_page.values() if f["filed"] >= cutoff), key=lambda f: (f["filed"], f["name"]), reverse=True)
    return kept, summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--publish", action="store_true", help="store the facts on the data branch")
    parser.add_argument("--max-new", type=int, default=10, help="filings read per run")
    parser.add_argument("--dry-run", action="store_true", help="read and parse, store nothing")
    parser.add_argument("--data-dir", default="", help="use this folder as the data branch checkout (no git); for testing")
    args = parser.parse_args(argv)

    now = datetime.now(timezone.utc)
    token = os.environ.get("GITHUB_TOKEN", "")
    folder, remote = args.data_dir, ""
    if args.publish and not folder:
        repo = os.environ.get("GITHUB_REPOSITORY", "")
        remote = f"https://github.com/{repo}.git" if repo else ""
        folder = str(Path(tempfile.mkdtemp()) / "data")
        if remote:
            ledger_git.prepare(folder, remote, token=token or None)
    base = Path(folder) / "ipo-rhp" if folder else None
    stored = []
    if base and (base / "facts.json").exists():
        try:
            stored = json.loads((base / "facts.json").read_text(encoding="utf-8")).get("filings", [])
        except ValueError:
            stored = []
    try:
        filings, summary = run(now, stored, max_new=args.max_new)
    except ImportError as err:
        print("pypdf is not installed:", err)
        return 1
    print(f"{summary['listed']} filings listed, {summary['read']} read: {summary['parsed']} parsed, {summary['partial']} partial, {summary['failed']} failed")
    for line in summary["errors"][:10]:
        print("  !", line)
    if args.dry_run or base is None:
        return 0
    stamp = now.isoformat(timespec="seconds")
    base.mkdir(parents=True, exist_ok=True)
    status = {"v": 1, "at": stamp, "parser": PARSER, **summary, "errors": summary["errors"][:10]}
    (base / "facts.json").write_text(json.dumps({"v": 1, "parser": PARSER, "generated_at": stamp, "source": "SEBI abridged prospectuses", "filings": filings},
                                                separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
    (base / "status.json").write_text(json.dumps(status, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
    if remote:
        pushed = ledger_git.publish(folder, f"IPO RHP facts {stamp}", token=token or None)
        print("Published to the data branch" if pushed else "Nothing new to publish")
    return 0


if __name__ == "__main__":
    sys.exit(main())
