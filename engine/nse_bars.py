"""Daily price bars from the NSE's own end-of-day files, for a stock Yahoo cannot give a usable history of.

Yahoo sometimes answers a recently listed Indian stock with only its first bar or two, from the build runner, while the same request from
elsewhere returns the full history (seen on 2026-12-14: MAHACOAL 1 bar on the runner, 12 elsewhere). The exchange publishes every
session's open, high, low, close and volume in the UDiFF file, so the history can be rebuilt from those files instead. They carry end-of-day
figures only: the newest session may be missing until about 16:30 IST, and any bar Yahoo did return for a newer day is kept as the last bar."""
import threading
from datetime import datetime, timedelta, timezone

from . import exchange
from .fetch import ShortSeriesError

LOOKBACK_DAYS = 30        # about 21 sessions: enough for a new listing, and few enough files to fetch
MAX_BARS_NEEDED = 20      # a stock that needs more than this to be analysed cannot be rebuilt from so few files
_days = {}                # iso date -> {symbol: {open, high, low, close, volume}}; past sessions never change, so each is fetched once per run
_lock = threading.Lock()


def _session(day, today, fetcher):
    """The NSE rows for one weekday, or None for a holiday or a file not yet published. A miss for today is not remembered."""
    key = day.isoformat()
    with _lock:
        if key in _days:
            return _days[key]
        fetched = fetcher(datetime.combine(day, datetime.min.time()))
        rows = fetched[1] if fetched else None
        if rows is not None or day < today:
            _days[key] = rows
        return rows


def clear():
    """Drop the downloaded NSE sessions. Called once the stocks have been analysed, so nothing from the files stays in memory."""
    with _lock:
        _days.clear()


def _timestamp(iso):
    """A stable timestamp inside the Indian session of that date (04:00 UTC, 09:30 IST)."""
    return int(datetime.fromisoformat(iso).replace(hour=4, tzinfo=timezone.utc).timestamp())


def rebuild(symbol, listed, today, partial_bars, partial_meta, min_bars, fetcher=exchange.fetch_udiff):
    """A chart dict like fetch.clean_chart's, built from NSE files, or None if that still gives fewer than min_bars bars.

    listed: ISO listing date if known. partial_bars/partial_meta: whatever Yahoo did return (may be empty)."""
    if not symbol.endswith(".NS") or min_bars > MAX_BARS_NEEDED:
        return None
    base = symbol[:-3]
    start = max(today - timedelta(days=LOOKBACK_DAYS), datetime.fromisoformat(listed).date() if listed else today - timedelta(days=LOOKBACK_DAYS))
    bars = {"t": [], "d": [], "o": [], "h": [], "l": [], "c": [], "v": []}
    day = start
    while day <= today:
        if day.weekday() < 5:
            row = (_session(day, today, fetcher) or {}).get(base)
            if row and None not in (row.get("open"), row.get("high"), row.get("low")) and row["low"] <= row["high"]:
                iso = day.isoformat()
                for key, value in (("t", _timestamp(iso)), ("d", iso), ("o", row["open"]), ("h", row["high"]), ("l", row["low"]),
                                   ("c", row["close"]), ("v", row.get("volume"))):
                    bars[key].append(value)
        day += timedelta(days=1)
    for i, iso in enumerate((partial_bars or {}).get("d", [])):       # a newer day Yahoo did return (today's live bar) joins the end
        if not bars["d"] or iso > bars["d"][-1]:
            for key in bars:
                bars[key].append(partial_bars[key][i])
    if len(bars["c"]) < min_bars:
        return None
    meta = {"currency": "INR", "exchange": "NSE", "name": None, "market_time": None, "gmtoffset": 19800, "session_start": None, "session_end": None}
    meta.update({k: v for k, v in (partial_meta or {}).items() if v is not None})
    return {"bars": bars, "dividends": [], "splits": [], "meta": meta, "lagging": False, "source": "nse"}


def fallback(error, symbol, listed, today, min_bars, fetcher=exchange.fetch_udiff):
    """The chart rebuilt from NSE files for a ShortSeriesError, or the error itself raised again when that is not possible."""
    chart = rebuild(symbol, listed, today, getattr(error, "bars", None), getattr(error, "meta", None), min_bars, fetcher)
    if chart is None:
        raise error
    return chart
