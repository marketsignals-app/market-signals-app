"""The NSE's daily price-band list: which band (the daily limit, in percent) each stock has, and which stocks the NSE moved to a different band.

The file is published by the NSE as https://nsearchives.nseindia.com/content/equities/sec_list_DDMMYYYY.csv (Symbol, Series, Security Name, Band, Remarks) and only for
trading days. A stock moving to a wider band has more room to run; a narrower band usually follows surveillance action. The circuit warnings use both
(engine/actions.py, circuit_context).

State kept between runs: {"date": ISO date of the list, "bands": {symbol: band}, "changes": {symbol: {"from", "to", "date"}}, "checked_at": ISO time}.
A band of 0 means the NSE lists the stock with no band."""
import csv
import io
from datetime import datetime, timedelta, timezone

from . import sessions
from .fetch import http_get

IST = timezone(timedelta(hours=5, minutes=30))
URL = "https://nsearchives.nseindia.com/content/equities/sec_list_{stamp}.csv"
CHECK_MINUTES = 55          # how often a newer list is looked for
LOOKBACK_DAYS = 5           # days to walk back from today to find the latest published list (weekends and holidays have none)
KEEP_CHANGES_DAYS = 10


def parse(text):
    """{symbol: band percent} from the file's text; unreadable rows are skipped."""
    out = {}
    for row in csv.DictReader(io.StringIO(text or "")):
        symbol = (row.get("Symbol") or "").strip()
        band = (row.get("Band") or "").strip()
        if not symbol:
            continue
        if band.lower().startswith("no band"):
            out[symbol] = 0.0
            continue
        try:
            out[symbol] = float(band)
        except ValueError:
            continue
    return out


def _changes(old, new, date_iso):
    return {s: {"from": old[s], "to": b, "date": date_iso} for s, b in new.items() if s in old and old[s] != b}


def update(state, now, nse, getter=http_get, log=print):
    """The state with the latest list read in. Looks for a list dated after the one held, at most every CHECK_MINUTES; never raises. nse is the shared source-state dict."""
    state = dict(state or {})
    try:
        last = datetime.fromisoformat(state.get("checked_at") or "")
    except (TypeError, ValueError):
        last = None
    if last and (now - last).total_seconds() < CHECK_MINUTES * 60:
        return state
    state["checked_at"] = now.isoformat(timespec="seconds")
    today = now.astimezone(IST).date()
    held = state.get("date") or ""
    for back in range(LOOKBACK_DAYS):
        day = today - timedelta(days=back)
        if day.isoformat() <= held:
            break
        source = sessions.Source("NSE price band list", URL.format(stamp=day.strftime("%d%m%Y")), text=True)
        body, nse["bandlist"] = source.fetch(now, nse.get("bandlist"), log=log, getter=getter)
        if body is None:
            if "403" in str(nse["bandlist"].get("error") or ""):
                break
            continue                                               # no list for that day (a holiday, or not published yet): try the day before
        bands = parse(body)
        if not bands:
            continue
        changes = {s: c for s, c in (state.get("changes") or {}).items() if c.get("date", "") >= (today - timedelta(days=KEEP_CHANGES_DAYS)).isoformat()}
        if state.get("bands"):
            changes.update(_changes(state["bands"], bands, day.isoformat()))
        state.update({"date": day.isoformat(), "bands": bands, "changes": changes})
        break
    return state
