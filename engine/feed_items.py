"""Builds the items of the scheduled feeds (engine/feeds.py) and the hashtags they carry.

Item shapes (rendered by engine/digest.py):
  style A, a numbered heading with sub-points: {"kind": "signal" ...} (a reading), {"kind": "filing" ...}, {"kind": "entry", "title", "heading", "points", "tags", "link"}
  style B, one line each:                      mover, low52, ipo, deal, news, and {"kind": "line", "title", "text", "tags", "link"}
  style C, a monospace table:                  {"kind": "table", "title", "header", "rows", "source", "tags"}
Everything here is a plain function of its inputs: no network, no clock except the one passed in.
"""
import hashlib
import re
from datetime import date, datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
SUFFIXES = (".NS", ".BO")
STALE_DAYS = 2
INDEX_NAMES = {"NIFTY 50": "Nifty 50", "NIFTY NEXT 50": "Next 50", "NIFTY BANK": "Bank Nifty", "NIFTY IT": "IT", "NIFTY AUTO": "Auto",
               "NIFTY FMCG": "FMCG", "NIFTY PHARMA": "Pharma", "NIFTY METAL": "Metal", "NIFTY ENERGY": "Energy", "NIFTY REALTY": "Realty",
               "NIFTY FIN SERVICE": "Financials", "NIFTY MIDCAP 100": "Midcap 100", "NIFTY SMLCAP 100": "Smallcap 100", "NIFTY 500": "Nifty 500",
               "INDIA VIX": "India VIX"}
MIN_FILING_IMPACT = 70
ROUTINE_EVENTS = {"routine", "investor_call", "volume"}


# ---------- hashtags ----------
def symbol_tag(symbol):
    """#AXISBANK for AXISBANK.NS, #M_M for M&M.NS: Telegram hashtags are letters, digits and underscores, and cannot be digits only."""
    base = str(symbol or "")
    for suffix in SUFFIXES:
        if base.upper().endswith(suffix):
            base = base[: -len(suffix)]
    tag = re.sub(r"[^0-9A-Za-z]+", "_", base).strip("_")
    return _safe(tag)


def word_tag(text):
    """#BankNifty for "Bank Nifty", #PharmaAndHealth for "Pharma and Health"."""
    words = [w for w in re.split(r"[^0-9A-Za-z]+", str(text or "")) if w]
    return _safe("".join(w[:1].upper() + w[1:] for w in words))


def _safe(tag):
    if not tag:
        return ""
    return "#" + ("N" + tag if tag.isdigit() else tag)


def tags(*parts):
    """A de-duplicated list of hashtags from ready tags ("#X") and words."""
    out = []
    for part in parts:
        if not part:
            continue
        tag = part if str(part).startswith("#") else word_tag(part)
        if tag and tag not in out:
            out.append(tag)
    return out


def _stamp(now):
    return now.astimezone(IST).strftime("%H:%M IST")


def _pretty_date(iso):
    try:
        return datetime.strptime(iso, "%Y-%m-%d").strftime("%d %b")
    except (TypeError, ValueError):
        return "date unknown"


def _signed(value, digits=2):
    return f"{value:+.{digits}f}%" if isinstance(value, (int, float)) else "–"


# ---------- style C: tables ----------
def indexes_table(indices, now, names=INDEX_NAMES):
    """The Indexes feed: the Indian indexes the NSE feed carries, with the day move; indexes at a 52-week high or low are named under the table. None when the feed has none of them."""
    rows, highs, lows = [], [], []
    for key, label in names.items():
        row = (indices or {}).get(key)
        if not row or not isinstance(row.get("last"), (int, float)):
            continue
        if row.get("high52") and row["last"] >= row["high52"] * 0.999:
            highs.append(label)
        elif row.get("low52") and row["last"] <= row["low52"] / 0.999:
            lows.append(label)
        rows.append([label, f"{row['last']:,.2f}", _signed(row.get("pct"))])
    if not rows:
        return None
    notes = ([f"At a 52-week high: {', '.join(highs)}"] if highs else []) + ([f"At a 52-week low: {', '.join(lows)}"] if lows else [])
    return {"kind": "table", "feed": "indexes", "title": "INDEXES", "header": ["Index", "Level", "Day"], "rows": rows, "notes": notes,
            "source": f"NSE all-indices feed, read {_stamp(now)}", "tags": tags("#Indexes", "#Nifty50", "#BankNifty", "#IndiaVIX" if "INDIA VIX" in indices else None)}


def commodities_table(watch, now):
    """The Commodities feed: crude oil, gold and the rupee from the app's market watch. Each figure's data date is listed under the table, with STALE when it is old."""
    today = now.astimezone(IST).date()
    rows, labels, dates = [], [], []
    rate = next((w["price"] for w in watch or [] if w.get("symbol") == "USDINR=X" and isinstance(w.get("price"), (int, float)) and w["price"] > 0), None)
    for w in watch or []:
        if w.get("kind") not in ("commodity", "currency") or not isinstance(w.get("price"), (int, float)):
            continue
        prefix = "$" if w["kind"] == "commodity" else ""
        age = None
        try:
            age = (today - date.fromisoformat(w.get("as_of"))).days
        except (TypeError, ValueError):
            pass
        rupees = f" (₹{w['price'] * rate:,.0f})" if prefix and rate else ""
        sign = "₹" if w["kind"] == "currency" else ""
        rows.append([w["name"], f"{prefix}{sign}{w['price']:,.2f}{rupees}", _signed(w.get("change_pct"))])
        labels.append(w["name"])
        dates.append(f"{w['name']} {_pretty_date(w.get('as_of'))}{' STALE' if age is not None and age > STALE_DAYS else ''}")
    if not rows:
        return None
    return {"kind": "table", "feed": "commodities", "title": "COMMODITIES AND CURRENCY", "header": ["", "Price", "Day"], "rows": rows, "notes": ["Data dates: " + ", ".join(dates)],
            "source": "Yahoo Finance, delayed. Data over 2 days old is marked STALE", "tags": tags("#Commodities", *labels)}


SECTOR_SHORT = {"Metals and Mining": "Metals", "Pharma and Health": "Pharma", "Real Estate": "Realty", "Financials": "Financials", "Industrials": "Industrials", "Materials": "Materials",
                "New listings": "New listings"}


def sectors_table(sectors, now, count=3):
    """The Sector feed: the strongest and weakest sectors today (average move of the stocks of our list in each), with the number of stocks behind each figure in a second table."""
    rated = [s for s in sectors or [] if isinstance(s.get("d1"), (int, float)) and (s.get("n") or 0) >= 3]
    if len(rated) < 2:
        return None
    ordered = sorted(rated, key=lambda s: -s["d1"])
    top, bottom = ordered[:count], [s for s in ordered[::-1][:count] if s not in ordered[:count]]
    name = lambda x: SECTOR_SHORT.get(x["sector"], x["sector"])
    rows = [[name(s), _signed(s["d1"]), _signed(s.get("d5"), 1)] for s in top]
    counts = [[name(s), str(s.get("n"))] for s in top]
    rows += [[name(s), _signed(s["d1"]), _signed(s.get("d5"), 1)] for s in bottom]
    counts += [[name(s), str(s.get("n"))] for s in bottom]
    return {"kind": "table", "feed": "sectors", "title": "SECTOR GROWTH", "header": ["Sector", "Today", "5 days"], "rows": rows, "more": [{"header": ["Sector", "Stocks"], "rows": counts}],
            "labelled": True, "split": (len(top), "Strongest today", "Weakest today") if bottom else None, "notes": [],
            "source": f"average move of the stocks of our list in each sector, {_stamp(now)}", "tags": tags("#Sectors", *[s["sector"] for s in top + bottom])}


# ---------- style A: entries ----------
def index_alert_entry(item, now):
    """An urgent index or volatility alert (a move of 2% or more, a volatility index past its level) as a numbered entry."""
    name = INDEX_NAMES.get(str(item.get("name")).upper(), item.get("name"))
    vix = "VIX" in str(item.get("name")).upper()
    points = [f"{t}" for t in item.get("tags", [])]
    if vix:
        points.append("Calm is below 15, above 20 means larger swings, above 25 is fearful")
    return {"kind": "entry", "urgent": True, "title": "VOLATILITY ALERT" if vix else "INDEX ALERT", "heading": f"{name} {item.get('last', 0):,.2f}",
            "points": points + [f"Source: NSE all-indices feed, {_stamp(now)}"], "tags": tags("#Volatility" if vix else "#IndexMove", word_tag(name)),
            "stats": {"name": name, "last": item.get("last"), "tags": list(item.get("tags", [])), "hint": "Calm is below 15, above 20 means larger swings, above 25 is fearful" if vix else None, "source": f"NSE all-indices feed, {_stamp(now)}"}}


def filing_entries(stories, seen, now_ts, min_impact=MIN_FILING_IMPACT, limit=6, names=None):
    """(items, seen): official filings (NSE or BSE) whose rule-based impact is high and that have not been sent. Routine filings are skipped.
    The reading shown is the rule-based one; it is not a signal."""
    seen = {k: v for k, v in (seen or {}).items() if now_ts - v <= 3 * 86400}
    found = []
    for s in stories or []:
        if s.get("kind") not in ("nse", "bse") or (s.get("impact") or 0) < min_impact or s.get("event") in ROUTINE_EVENTS or not s.get("symbol"):
            continue
        key = hashlib.sha1(f"{s.get('symbol')}|{s.get('title')}|{s.get('ts')}".encode()).hexdigest()[:16]
        if key in seen:
            continue
        seen[key] = now_ts
        found.append(s)
    found.sort(key=lambda s: -(s.get("impact") or 0))
    items = []
    for s in found[:limit]:
        when = datetime.fromtimestamp(s["ts"], IST).strftime("%d %b %H:%M IST") if isinstance(s.get("ts"), (int, float)) else "time unknown"
        items.append({"kind": "filing", "symbol": s["symbol"], "name": (names or {}).get(s["symbol"]) or s.get("name") or symbol_tag(s["symbol"]).lstrip("#"), "event_label": s.get("event_label") or "Filing", "title": s.get("title") or "",
                      "sentiment": s.get("sentiment"), "impact": s.get("impact"), "source": s.get("source") or "NSE", "when": when, "link": s.get("link") or ""})
    return items, seen


def upcoming_ipo_entries(rows, today, horizon_days=7, limit=10):
    """Mainboard and SME IPOs that are open, close today, open within the next week or list within three days."""
    out = []
    for r in rows or []:
        try:
            opens = date.fromisoformat(r["open"]) if r.get("open") else None
            closes = date.fromisoformat(r["close"]) if r.get("close") else None
            lists = date.fromisoformat(r["listing"]) if r.get("listing") else None
        except (TypeError, ValueError):
            continue
        if closes and closes < today and not (lists and today <= lists <= today + timedelta(days=3)):
            continue
        status = None
        if closes and opens and opens <= today <= closes:
            status = "CLOSES TODAY" if closes == today else "OPEN now"
        elif opens and today < opens <= today + timedelta(days=horizon_days):
            status = f"opens in {(opens - today).days} day{'s' if (opens - today).days != 1 else ''}"
        elif lists and today <= lists <= today + timedelta(days=3):
            status = "lists " + ("today" if lists == today else _pretty_date(r["listing"]))
        if not status:
            continue
        points = [f"{status}: opens {_pretty_date(r.get('open'))}, closes {_pretty_date(r.get('close'))}, lists {_pretty_date(r.get('listing'))}"]
        bits = [f"price ₹{r['price']:,.0f}" if isinstance(r.get("price"), (int, float)) else None, f"lot {r['lot']:,}" if r.get("lot") else None,
                f"size ₹{r['size_cr']:,.1f} cr" if isinstance(r.get("size_cr"), (int, float)) else None]
        points.append(" · ".join(b for b in bits if b) or "price band not published yet")
        if isinstance(r.get("subscription"), (int, float)):
            points.append(f"Subscription so far: {r['subscription']:.2f}x")
        points.append(f"Grey-market premium (unofficial): {r['gmp_pct']:+.1f}%" if isinstance(r.get("gmp_pct"), (int, float)) else "Grey-market premium: not available")
        out.append(((opens or today), {"kind": "entry", "title": "UPCOMING IPOS", "heading": f"{r.get('name')} ({r.get('board') or 'IPO'})", "points": points,
                                       "tags": tags("#IPO", "#UpcomingIPO", "#SME" if r.get("board") == "SME" else None), "link": r.get("link") or "",
                                       "stats": {"name": r.get("name"), "status": status, "open": r.get("open"), "close": r.get("close"), "listing": r.get("listing"), "price": r.get("price"),
                                                 "lot": r.get("lot"), "size_cr": r.get("size_cr"), "sub": r.get("subscription"), "gmp_pct": r.get("gmp_pct")}}))
    out.sort(key=lambda x: x[0])
    return [item for _, item in out[:limit]]


def events_today_entries(events, today_iso, limit=12):
    """Confirmed Indian events dated today: results, ex-dividend dates and the like, with their official source."""
    out = []
    for e in events or []:
        if e.get("date") != today_iso or e.get("market") != "IN" or e.get("verification") != "CONFIRMED":
            continue
        official = e.get("official") or {}
        points = [e.get("detail") or "", f"Source: {e.get('source') or 'official'}"]
        out.append({"kind": "entry", "title": "TODAY'S EVENTS", "heading": f"{e.get('name') or e.get('symbol')}: {e.get('title') or e.get('type')}", "points": [p for p in points if p],
                    "tags": tags(symbol_tag(e.get("symbol")), "#Events", word_tag(e.get("type"))), "link": official.get("link") or ""})
    return out[:limit]


def regime_entry(conditions, last_label):
    """(entry or None, label now): an entry when the market-conditions label has changed since the last one sent. The first run only records the label."""
    regime = ((conditions or {}).get("IN") or {}).get("regime") or {}
    label = regime.get("label")
    if not label or label == last_label or last_label is None:
        return None, label or last_label
    points = [f"Before: {last_label}", f"Score {regime.get('score'):+d} from seven simple checks" if isinstance(regime.get("score"), int) else "Seven simple checks on the Nifty 50"]
    points += [c.get("detail") for c in (regime.get("checks") or [])[:3] if c.get("detail")]
    return {"kind": "entry", "title": "MARKET CONDITIONS", "heading": f"Market conditions changed to {label}", "points": points, "tags": tags("#MarketConditions", "#Nifty50")}, label


def weekly_entries(track_record, learning_summary, health):
    """The Sunday summary: the track record, what the learning outlook has found, and any degraded data source. Honest about samples: small counts are said to be small."""
    out = []
    overall = (track_record or {}).get("overall") or {}
    if track_record:
        n = overall.get("n") or 0
        points = [f"{n} settled calls, {track_record.get('open', 0)} still open, {track_record.get('void', 0)} voided (price never traded)"]
        if n:
            points.append(f"Reached target {overall.get('target_pct')}% · hit the risk level {overall.get('stop_pct')}% · expired {overall.get('expired_pct')}%")
            points.append("Fewer than %s settled calls: too few to read a rate from" % track_record.get("min_sample") if not overall.get("reliable") else "Enough settled calls to read a rate, with its range on the Record tab")
        kv = [["Settled calls", str(n)], ["Still open", str(track_record.get("open", 0))], ["Voided", str(track_record.get("void", 0))]]
        if n:
            kv += [["Reached target", f"{overall.get('target_pct')}%"], ["Hit risk level", f"{overall.get('stop_pct')}%"], ["Expired", f"{overall.get('expired_pct')}%"]]
        out.append({"kind": "entry", "title": "WEEKLY SUMMARY", "heading": "Track record", "points": points[2:], "tags": tags("#Weekly", "#TrackRecord"), "stats": {"kv": kv}})
    validation = (learning_summary or {}).get("validation") or {}
    if validation:
        points = []
        for horizon, v in validation.items():
            if isinstance(v, dict):
                points.append(f"{horizon} days: " + ("beat the base rate on later data" if v.get("edge") else "no better than the base rate on later data"))
        if points:
            out.append({"kind": "entry", "title": "WEEKLY SUMMARY", "heading": "Learning outlook (tested on later data)", "points": points, "tags": tags("#Weekly", "#Outlook")})
    degraded = [s["name"] for s in (health or {}).get("sources", []) if s.get("state") == "degraded"]
    quarantined = len((health or {}).get("quarantined", []))
    if degraded or quarantined:
        out.append({"kind": "entry", "title": "WEEKLY SUMMARY", "heading": "Data health",
                    "points": ([f"Degraded sources: {', '.join(degraded)}"] if degraded else []) + ([f"{quarantined} stocks paused after repeated data problems"] if quarantined else []),
                    "tags": tags("#Weekly", "#DataHealth")})
    return out


# ---------- style B: lines ----------
def news_digest_lines(dashboard, seen=None, now_ts=0, limit=8, min_impact=40):
    """The hourly digest: the latest important headlines about listed companies from the news outlets, as published, ranked by impact (the importance of the event type,
    the outlet's credibility and how recent it is). It carries no tone or score: official filings have their own feeds. A headline already listed in the last 24 hours is left
    out. `seen` is {key: ts}; each item carries a `digest_key` that the sender records once the message is delivered."""
    seen = seen or {}
    rows = [s for s in (dashboard or {}).get("stories") or [] if s.get("symbol") and s.get("kind") == "media" and (s.get("impact") or 0) >= min_impact and s.get("title")]
    rows.sort(key=lambda s: (-(s.get("impact") or 0), s.get("age_hours") if isinstance(s.get("age_hours"), (int, float)) else 1e9))
    out, by_event = [], {}
    for s in rows:
        key = hashlib.sha1(f"{s['symbol']}|{s['title']}".encode()).hexdigest()[:16]
        if key in seen and now_ts - seen[key] <= 86400:
            continue
        group = (s["symbol"], s.get("event_label") or "News")
        if group in by_event:                                  # more stories about the same event of the same stock: one entry, counted
            first = by_event[group]
            first["digest_keys"].append(key)
            first["text"] = first["base_text"] + f" · +{len(first['digest_keys']) - 1} more on this"
            continue
        if len(out) >= limit:                                  # the list is full: only stories of events already in it are still counted
            continue
        hours = s.get("age_hours")
        age = "time unknown" if not isinstance(hours, (int, float)) else f"{round(hours * 60)} min ago" if hours < 1.5 else f"{round(hours)} h ago"
        title = s["title"].strip()
        label = s.get("event_label") or "News"
        out.append({"kind": "line", "title": "LATEST IMPORTANT NEWS", "text": f"{s.get('name') or symbol_tag(s['symbol']).lstrip('#')} · {label} · {title[:120]}{'…' if len(title) > 120 else ''} ({s.get('source') or 'source unknown'}, {age})",
                    "tags": tags(symbol_tag(s["symbol"]), word_tag(label), "#News"), "link": s.get("link") or "", "digest_key": key, "digest_keys": [key]})
        out[-1]["base_text"] = out[-1]["text"]
        by_event[group] = out[-1]
    return out


def volatility_breach_items(records, quotes, india_open, seen, now_ts, today_iso, multiple=2.0, limit=8, skip=()):
    """(items, seen): stocks whose move today, from the previous close, is at least `multiple` times their own 14-day average daily range (ATR).

    Only while the market is open, only for stocks with trusted data (not paused, not lagging, price not disputed) and a live quote. A stock is announced once a day for each
    whole multiple it reaches (2x, then 3x ...), so a move that keeps growing is announced again but not repeated. The strongest come first."""
    seen = {k: v for k, v in (seen or {}).items() if now_ts - v <= 3 * 86400}
    if not india_open:
        return [], seen
    found = []
    for r in records or []:
        symbol = r.get("symbol")
        q = (quotes or {}).get(symbol) or {}
        atr = (r.get("indicators") or {}).get("atr")
        price, change = q.get("price"), q.get("change_pct")
        if (symbol in skip or r.get("carried") or r.get("series_lag") or r.get("quarantine") or r.get("provenance_ok") is False or "thin" in (r.get("flags") or [])
                or q.get("state") not in (None, "REGULAR") or not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (atr, price, change)) or atr <= 0 or change <= -99):
            continue
        previous = price / (1 + change / 100)
        move = price - previous
        ratio = abs(move) / atr
        tier = int(ratio)
        if tier < multiple:
            continue
        key = f"{symbol}|{today_iso}|{'up' if move > 0 else 'down'}|{min(tier, 6)}"
        if key in seen:
            continue
        seen[key] = now_ts
        found.append((ratio, r, price, previous, move, atr, change))
    found.sort(key=lambda row: -row[0])
    items = []
    for ratio, r, price, previous, move, atr, change in found[:limit]:
        direction = "up" if move > 0 else "down"
        items.append({"kind": "entry", "feed": "volatility", "title": "VOLATILITY BREACHES", "heading": f"{r.get('name') or symbol_tag(r['symbol']).lstrip('#')}: {change:+.1f}% today",
                      "points": [f"Moved {direction} \u20b9{abs(move):,.2f}, which is {ratio:.1f}x its 14-day average daily range (\u20b9{atr:,.2f})",
                                 f"Price \u20b9{price:,.2f}; previous close \u20b9{previous:,.2f}",
                                 "A move beyond twice the normal daily range: unusually large for this stock",
                                 f"Source: Yahoo Finance quote (delayed), range from completed daily candles"],
                      "tags": tags(symbol_tag(r["symbol"]), "#VolatilityBreach", "#Volatility", word_tag(r.get("sector"))), "symbol": r["symbol"],
                      "stats": {"move": move, "move_pct": change, "ratio": ratio, "price": price, "previous": previous, "atr": atr}})
    return items, seen


# ---------- corporate actions, circuits, surveillance, gaps (records from engine/actions.py) ----------
CORP_TYPES = ("merger", "demerger", "scheme", "open_offer", "bonus", "split", "buyback", "rights", "record_date", "suspension", "delisting")
UP, DOWN = "\U0001F7E2\u25B2", "\U0001F534\u25BC"              # green up triangle for upper circuits, red down triangle for lower ones
LINE_FEEDS = {"upper_circuit": ("circuits", f"{UP} UPPER CIRCUIT", "#UpperCircuit"), "lower_circuit": ("circuits", f"{DOWN} LOWER CIRCUIT", "#LowerCircuit"),
              "circuit_watch_up": ("circuits", f"{UP} NEAR UPPER LIMIT NOW", "#NearCircuit"), "circuit_watch_down": ("circuits", f"{DOWN} NEAR LOWER LIMIT NOW", "#NearCircuit"), "fo_ban": ("surveillance", "F&O BAN", "#FnOBan"),
              "asm": ("surveillance", "ASM LIST", "#ASM"), "gsm": ("surveillance", "GSM LIST", "#GSM"), "gap_up": ("gaps", f"{UP} GAP UP AT THE OPEN", "#GapUp"),
              "gap_down": ("gaps", f"{DOWN} GAP DOWN AT THE OPEN", "#GapDown")}
CIRCUIT_ORDER = {f"{UP} UPPER CIRCUIT": 1, f"{UP} NEAR UPPER LIMIT NOW": 2, f"{DOWN} LOWER CIRCUIT": 3, f"{DOWN} NEAR LOWER LIMIT NOW": 4}
NOT_A_PREDICTION = "A possibility, not a prediction: the exchange does not publish the pending buy and sell orders that decide it."
# Paperwork that follows an announcement already posted, or concerns debt rather than the shares: it is kept on the website but not posted to the channel.
PROCEDURAL = re.compile(r"copy of email|conversion of partly|\bISIN\b|listing and trading|completion of|closure of|post[- ]buyback|newspaper|outcome of board|certified (true )?cop|effective date|debenture|\bNCDs?\b", re.I)
REPEAT_DAYS = 3                      # the same kind of action for the same company is posted once in this many days: filings for one buyback come in a string
INFORMED = re.compile(r"^.*?\bhas (?:informed|intimated|submitted)(?: to)?(?: the Exchange)?\s*(?:about|that|regarding|of)?\s*", re.I)
SUFFIX = re.compile(r"\s+(Limited|Ltd\.?)$", re.I)
MONEY = r"(?:Rs\.?|INR|\u20b9)\s*([\d,]+(?:\.\d+)?)"
LIMITS = {"corp_actions": 10, "circuits": 15, "surveillance": 10, "gaps": 10}


def corp_facts(r):
    """The figures a holder acts on, read from the filing's title and detail: split face values, a price per share, a bonus or rights ratio, and the ex and record dates."""
    title, detail, out = r.get("title") or "", r.get("detail") or "", []
    split = re.search(r"From\s+" + MONEY + r"\s*/?-?\s*(?:Per Share\s*)?To\s+(?:Re\.?|Rs\.?|INR|\u20b9)\s*([\d,]+(?:\.\d+)?)", title, re.I)
    if split:
        out.append(f"Face value Rs {split.group(1)} to Rs {split.group(2)}")
    price = re.search(MONEY + r"\s*(?:/-)?\s*(?:per|each)\b", title, re.I) or re.search(r"\bat (?:a price of )?" + MONEY, title, re.I)
    if price and not split:
        out.append(f"Rs {price.group(1)} per share")
    ratio = re.search(r"\b(\d{1,3})\s*:\s*(\d{1,3})\b", title) if r.get("type") in ("bonus", "rights") else None
    if ratio:
        out.append(f"Ratio {ratio.group(1)}:{ratio.group(2)}")
    if detail:
        out.append(re.sub(r"\d{4}-\d{2}-\d{2}", lambda m: _pretty_date(m.group(0)), detail))
    return out


def corp_points(r):
    """The bullets of a corporate-action post: the figures first, then what the filing says without the 'X has informed the Exchange about' lead, then the source."""
    title = INFORMED.sub("", r["title"]).strip(" .") or r["title"]
    title = title[:1].upper() + title[1:]
    plain = lambda text: re.sub(r"[^a-z]", "", str(text).lower())
    facts = corp_facts(r)
    says_nothing_more = plain(title) == plain(r.get("label")) or (facts and len(title) <= 20) or re.match(r"face value split", title, re.I) and facts
    points = (["; ".join(facts)] if facts else []) + ([] if says_nothing_more else [title])
    return points + [f"Source: {r['source']}" + (f" \u00b7 {_pretty_date(r['date'])}" if r.get("date") else "")]


def action_alert_items(records, seen, now_ts, baseline=False):
    """(items, seen): Telegram items for records not alerted before. `seen` is {record id: ts} (kept 5 days). With baseline=True (the first run) the records are only remembered,
    so the first run does not send everything the exchange published in the last days. Additions to surveillance lists are alerted; removals stay on the website."""
    seen = {k: v for k, v in (seen or {}).items() if now_ts - v <= 5 * 86400}
    items, per_feed = [], {}
    for r in records or []:
        if r["id"] in seen:
            continue
        seen[r["id"]] = now_ts
        if baseline:
            continue
        kind = r["type"]
        if kind in CORP_TYPES:
            repeats = [f"repeat|{kind}|{r['symbol']}", f"repeat|{r['symbol']}|{INFORMED.sub('', r['title'])[:80].lower()}"]       # the same kind for a company, or the same filing filed under two kinds
            if PROCEDURAL.search(r["title"]) or any(now_ts - seen.get(k, 0) <= REPEAT_DAYS * 86400 for k in repeats):
                continue
            seen.update({k: now_ts for k in repeats})
            feed, title = "corp_actions", None
        elif kind in LINE_FEEDS:
            if kind in ("asm", "gsm") and r["title"].startswith("Removed"):
                continue
            feed, title, hashtag = LINE_FEEDS[kind]
        else:
            continue
        if per_feed.get(feed, 0) >= LIMITS[feed]:
            continue
        per_feed[feed] = per_feed.get(feed, 0) + 1
        if feed == "corp_actions":
            points = corp_points(r)
            items.append({"kind": "entry", "feed": "corp_actions", "title": "CORPORATE ACTIONS", "heading": f"{SUFFIX.sub('', r['name'])}: {r['label']}", "points": points,
                          "tags": tags(symbol_tag(r["symbol"]), word_tag(r["label"]), "#CorporateAction"), "link": r.get("link") or "", "symbol": r["symbol"]})
            continue
        stats = None
        if kind in ("upper_circuit", "lower_circuit"):
            stats = {"band": r["band"], "price": r["price"], "move_pct": r["move_pct"], "turnover": r["turnover"]}
            text = f"{r['name']} · {r['label']} ({r['band']:g}% band) · \u20b9{r['price']:,.2f} · {r['move_pct']:+.1f}% · turnover \u20b9{r['turnover'] / 1e7:,.1f} cr"
        elif kind in ("circuit_watch_up", "circuit_watch_down"):
            stats = {"band": r["band"], "price": r["price"], "move_pct": r["move_pct"], "turnover": r["turnover"], "progress": r["progress"], "limit": r["limit"], "points": r["points"], "reasons": r["reasons"], "cautions": r["cautions"]}
            text = (f"{r['name']} · {r['title']} · ₹{r['price']:,.2f} · {r['move_pct']:+.1f}% · limit ₹{r['limit']:,.2f} · turnover ₹{r['turnover'] / 1e7:,.1f} cr"
                    + (f" · {', '.join(r['reasons'])}" if r["reasons"] else " · price and volume only") + (f" · caution: {', '.join(r['cautions'])}" if r["cautions"] else ""))
        elif kind in ("gap_up", "gap_down"):
            stats = {"gap_pct": r["move_pct"], "price": r["price"], "open": r.get("open"), "prev": r.get("prev_close")}
            text = f"{r['name']} · {r['title']} · now \u20b9{r['price']:,.2f}"
        else:
            text = f"{r['name']} · {r['title']}"
            stats = {"plain": r["title"]}
        items.append({"kind": "line", "feed": feed, "title": title, "text": text, "tags": tags(symbol_tag(r["symbol"]), hashtag), "symbol": r["symbol"], "stats": stats})
    items.sort(key=lambda i: CIRCUIT_ORDER.get(i["title"], 0))       # upper circuits first, then lower, each kept together so a feed shows two clear sections
    return items, seen


def action_dates_entries(records, today, days=7, limit=12):
    """The daily list of share actions (bonus, split, buyback, rights, merger, demerger, scheme) whose ex or record date falls in the next week."""
    from . import actions
    out = []
    for when, key, r in actions.upcoming_dates(records, today, days)[:limit]:
        what = "ex-date" if key == "ex_date" else "record date"
        out.append({"kind": "entry", "title": "SHARE ACTIONS COMING UP", "heading": f"{r['name']}: {r['label']}, {what} {when.strftime('%d %b')}",
                    "points": [r["title"]] + ([r["detail"]] if r.get("detail") else []) + [f"Source: {r['source']}"], "tags": tags(symbol_tag(r["symbol"]), word_tag(r["label"]), "#ExDate"), "symbol": r["symbol"],
                    "stats": {"label": r["label"], "ex": r.get("ex_date"), "record": r.get("record_date")}})
    return out


def circuit_next_entries(records, today_iso, limit=10):
    """After the close: the stocks that hit a circuit today or came close to one, with the evidence behind each, as candidates for a circuit in the next session."""
    from . import actions
    out = []
    ranked = actions.next_session_candidates(records, today_iso, limit=limit)
    for c in sorted(ranked, key=lambda c: c["direction"] != "upper"):          # upper first, then lower; each keeps its score order
        word = "upper" if c["direction"] == "upper" else "lower"
        what = f"hit the {word} circuit today" if c["hit"] else f"got {c['progress'] * 100:.0f}% of the way to the {word} circuit today"
        move = c.get("move_pct")
        points = ["Evidence: " + (", ".join(c["reasons"]) if c["reasons"] else "price and volume only")] + (["Caution: " + ", ".join(c["cautions"])] if c["cautions"] else [])
        out.append({"kind": "entry", "title": f"{UP if word == 'upper' else DOWN} {word.upper()} CIRCUIT WATCH, NEXT SESSION", "heading": f"{c['name']}: {what}", "points": points, "tags": tags(symbol_tag(c["symbol"]), "#CircuitWatch"),
                    "symbol": c["symbol"], "name": c["name"], "stats": {"direction": c["direction"], "hit": c["hit"], "score": c["score"], "points": c["points"], "turnover": c["turnover"], "what": what,
                                                                         "price": c.get("price"), "move_pct": move, "reasons": c["reasons"], "cautions": c["cautions"]}})
    return out


def bulk_deal_items(payload, today_label, names=None, limit=12):
    """The day's bulk deals as the NSE publishes them (after the close, with the client's name): the largest by value, as one-line items.
    payload is the NSE large-deals snapshot; today_label looks like 23-Nov-2026. Only deals dated today are used; rows without a quantity or price are skipped."""
    rows = []
    for r in (payload or {}).get("BULK_DEALS_DATA", []) if isinstance(payload, dict) else []:
        if not isinstance(r, dict) or r.get("date") != today_label:
            continue
        try:
            qty, price = float(str(r.get("qty")).replace(",", "")), float(str(r.get("watp")).replace(",", ""))
        except (TypeError, ValueError):
            continue
        symbol = str(r.get("symbol") or "").strip()
        if not symbol or qty <= 0 or price <= 0:
            continue
        side = "BUY" if str(r.get("buySell") or "").upper().startswith("B") else "SELL"
        rows.append({"kind": "bulk", "symbol": symbol + ".NS", "name": (names or {}).get(symbol + ".NS") or symbol, "side": side, "qty": qty, "price": price, "value": qty * price,
                     "client": (r.get("clientName") or "").strip().title()})
    rows.sort(key=lambda r: -r["value"])
    return rows[:limit]


# ---------- operator message ----------
def health_text(health, quarantined_count=None):
    """The private operator message: sources that are degraded and stocks that are paused. None when all is well."""
    degraded = [f"{s['name']} ({s.get('detail') or 'degraded'})" for s in (health or {}).get("sources", []) if s.get("state") == "degraded"]
    paused = quarantined_count if quarantined_count is not None else len((health or {}).get("quarantined", []))
    if not degraded and not paused:
        return None
    lines = ["Stock Signals data health"]
    lines += [f"{i}. {d}" for i, d in enumerate(degraded, 1)]
    if paused:
        lines.append(f"{len(degraded) + 1}. {paused} stocks are paused after repeated data problems")
    return "\n".join(lines)
