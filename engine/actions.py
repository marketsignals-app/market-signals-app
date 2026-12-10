"""Corporate actions, circuits, surveillance and the other market events behind the Announcements tab and their Telegram alerts.

Every function here turns published data into plain records and does no network access. A record:

    {"id", "type", "label", "group", "symbol", "name", "title", "detail", "date", "ts", "source", "link"}

`type` is one of TYPES; `date` is the date the event takes effect or happened (ISO), `ts` is when the app saw it. Sources:
  * NSE corporate announcements: the exchange's own category (`desc`) decides the type; for BSE and for generic categories a precise phrase in the title does.
  * NSE corporate-actions list: bonus, split, buyback, rights, merger, demerger and scheme entries with their ex and record dates.
  * NSE price-band hitters: a stock is at its circuit when its price is within a rounding tolerance of the band limit worked out from the previous close.
  * NSE ASM and GSM surveillance lists and the F&O ban file: reported as changes against the previous run.
  * Yahoo quotes: a gap at the open, a surge or a crash.
The type of an announcement is rule-based (category, then phrases), so an unusual wording can be missed.
"""
import hashlib
import re
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))

TYPES = {
    "merger": ("Merger", "Mergers and schemes"), "demerger": ("Demerger", "Mergers and schemes"), "scheme": ("Scheme of arrangement", "Mergers and schemes"),
    "open_offer": ("Open offer", "Mergers and schemes"),
    "bonus": ("Bonus issue", "Share actions"), "split": ("Stock split", "Share actions"), "buyback": ("Buyback", "Share actions"), "rights": ("Rights issue", "Share actions"),
    "record_date": ("Record date", "Share actions"),
    "suspension": ("Trading suspension", "Trading restrictions"), "delisting": ("Delisting", "Trading restrictions"), "fo_ban": ("F&O ban", "Trading restrictions"),
    "asm": ("ASM list", "Trading restrictions"), "gsm": ("GSM list", "Trading restrictions"),
    "upper_circuit": ("Upper circuit", "Circuits"), "lower_circuit": ("Lower circuit", "Circuits"),
    "circuit_watch_up": ("Heading for upper circuit", "Circuits"), "circuit_watch_down": ("Heading for lower circuit", "Circuits"),
    "gap_up": ("Gap up at open", "Price moves"), "gap_down": ("Gap down at open", "Price moves"), "surge": ("Surge", "Price moves"), "crash": ("Crash", "Price moves"),
}
DESC_TYPES = {
    "Amalgamation/Merger": "merger", "Demerger": "demerger", "Scheme of Arrangement": "scheme", "Open Offer": "open_offer", "Public Announcement-Open Offer": "open_offer",
    "Stock split": "split", "Bonus": "bonus", "Buyback": "buyback", "Public Announcement - Buyback of Shares": "buyback", "Post Buyback Public Announcement": "buyback",
    "Closure of Buy Back": "buyback", "Rights Issue": "rights", "Record Date": "record_date", "Suspension of Trading": "suspension",
}
PHRASES = [
    ("demerger", re.compile(r"\bde-?merger\b", re.I)), ("merger", re.compile(r"\b(?:merger|amalgamation)\b", re.I)),
    ("scheme", re.compile(r"\bscheme of (?:arrangement|amalgamation)\b", re.I)), ("delisting", re.compile(r"\bdelist(?:ing|ed)?\b", re.I)),
    ("suspension", re.compile(r"\b(?:suspension of trading|trading halt)\b", re.I)), ("split", re.compile(r"\b(?:stock|share) split\b|\bsub-?division of (?:equity )?shares\b", re.I)),
    ("bonus", re.compile(r"\bbonus (?:issue|shares?)\b", re.I)), ("buyback", re.compile(r"\bbuy[- ]?back\b", re.I)), ("rights", re.compile(r"\brights issue\b", re.I)),
    ("open_offer", re.compile(r"\bopen offer\b", re.I)),
]
GENERIC = {"", "General Updates", "Updates", "Outcome of Board Meeting", "Press Release", "Disclosure under SEBI Takeover Regulations", "Announcement"}
SUBJECT_TYPES = [("demerger", re.compile(r"de-?merger", re.I)), ("merger", re.compile(r"merger|amalgamation", re.I)), ("scheme", re.compile(r"scheme of arrangement", re.I)),
                 ("bonus", re.compile(r"\bbonus\b", re.I)), ("split", re.compile(r"split|sub-?division", re.I)), ("buyback", re.compile(r"buy[- ]?back", re.I)),
                 ("rights", re.compile(r"\brights\b", re.I))]
UPCOMING_TYPES = ("bonus", "split", "buyback", "rights", "demerger", "merger", "scheme")


def label_of(kind):
    return TYPES[kind][0]


def group_of(kind):
    return TYPES[kind][1]


def make_id(*parts):
    return hashlib.sha1("|".join(str(p) for p in parts).encode()).hexdigest()[:16]


def _record(kind, symbol, name, title, detail, date, ts, source, link):
    return {"id": make_id(kind, symbol, title, date), "type": kind, "label": label_of(kind), "group": group_of(kind), "symbol": symbol, "name": name or (symbol or "").replace(".NS", ""),
            "title": title, "detail": detail, "date": date, "ts": int(ts), "source": source, "link": link or ""}


def _iso(day):
    """23-Nov-2026 to 2026-11-23, else None."""
    try:
        return datetime.strptime(str(day).strip(), "%d-%b-%Y").strftime("%Y-%m-%d")
    except ValueError:
        return None


def _num(value):
    try:
        return float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


# ---------- announcements ----------
def classify_announcement(desc, text):
    """The type of an NSE or BSE announcement, or None. The exchange's category decides when it names one; otherwise a precise phrase in a generic category."""
    kind = DESC_TYPES.get(desc or "")
    if kind:
        return kind
    if (desc or "") in GENERIC:
        for name, pattern in PHRASES:
            if pattern.search(text or ""):
                return name
    return None


def announcement_records(items, now_ts, max_age_hours=96):
    """Records for the official announcements (kind "nse" or "bse" items from engine/news_sources) that are mergers, demergers, schemes, share actions, suspensions or delistings."""
    out, seen = [], set()
    for item in items or []:
        if item.get("kind") not in ("nse", "bse") or not item.get("symbol"):
            continue
        ts = item.get("ts") or now_ts
        if now_ts - ts > max_age_hours * 3600:
            continue
        text = " ".join(str(x) for x in (item.get("title"), item.get("text")) if x)
        kind = classify_announcement(item.get("desc"), text)
        if not kind:
            continue
        date = datetime.fromtimestamp(ts, IST).strftime("%Y-%m-%d")
        record = _record(kind, item["symbol"], item.get("name"), (item.get("text") or item.get("title") or "")[:240], None, date, ts,
                         "NSE announcement (official)" if item["kind"] == "nse" else "BSE announcement (official)", item.get("link"))
        record["id"] = make_id(kind, item["symbol"], record["title"][:80], date)
        if record["id"] not in seen:
            seen.add(record["id"])
            out.append(record)
    return out


# ---------- corporate actions list ----------
def corporate_action_records(payload, now_ts):
    """Records from the NSE corporate-actions list: bonus, split, buyback, rights, merger, demerger and scheme entries with their ex and record dates. Dividends are not here (Events tab)."""
    out = []
    for row in payload if isinstance(payload, list) else []:
        if not isinstance(row, dict) or not row.get("symbol"):
            continue
        subject = str(row.get("subject") or "")
        kind = next((name for name, pattern in SUBJECT_TYPES if pattern.search(subject)), None)
        if not kind:
            continue
        ex, record_date = _iso(row.get("exDate")), _iso(row.get("recDate"))
        dates = [f"Ex-date {ex}" if ex else None, f"Record date {record_date}" if record_date else None]
        rec = _record(kind, str(row["symbol"]).strip() + ".NS", row.get("comp"), subject[:240], ", ".join(d for d in dates if d) or None, ex or record_date, now_ts,
                      "NSE corporate actions (official)", "")
        rec["ex_date"], rec["record_date"] = ex, record_date
        out.append(rec)
    return out


def upcoming_dates(records, today, days=7):
    """Share actions with an ex or record date from today to `days` ahead, soonest first."""
    end = today + timedelta(days=days)
    rows = []
    for r in records or []:
        if r.get("type") not in UPCOMING_TYPES:
            continue
        for key in ("ex_date", "record_date"):                # one row per action: its soonest date in the window (the entry shows both dates)
            try:
                when = datetime.strptime(r.get(key) or "", "%Y-%m-%d").date()
            except ValueError:
                continue
            if today <= when <= end:
                rows.append((when, key, r))
                break
    rows.sort(key=lambda x: (x[0], x[2]["symbol"] or ""))
    return rows


# ---------- circuits ----------
def _band_rows(upper, lower, min_band, min_turnover):
    """(direction, row, symbol, price, change, previous close, band %, turnover) for each usable row of the NSE price-band hitter lists."""
    for payload, direction in ((upper, "upper"), (lower, "lower")):
        rows = ((payload or {}).get("AllSec") or {}).get("data") if isinstance(payload, dict) else None
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict):
                continue
            ltp, change, band, turnover = _num(row.get("ltp")), _num(row.get("change")), _num(row.get("priceBand")), _num(row.get("turnovercsv"))
            if None in (ltp, change, band) or ltp <= 0 or band < min_band or (turnover or 0) < min_turnover:
                continue
            previous = ltp - change
            symbol = str(row.get("symbol") or "").strip()
            if previous > 0 and symbol:
                yield direction, row, symbol, ltp, change, previous, band, turnover


def circuit_records(upper, lower, now_ts, today_iso, min_band=5.0, min_turnover=1e7, tick=0.05, stocks=None, context=None):
    """Records for stocks at their upper or lower circuit, from the NSE price-band hitter lists.

    The lists hold stocks near their band, not only at it, so the limit is worked out from the previous close (price minus change) and the band, and a stock counts when its
    price is within a rounding tolerance of it. Bands under `min_band` percent and stocks trading less than `min_turnover` rupees today are left out (2% bands are mostly
    illiquid or surveillance stocks). A stock is one record per day and direction."""
    out = []
    rows = list(_band_rows(upper, lower, min_band, min_turnover))
    market = _market_state(rows, stocks, tick)
    for direction, row, symbol, ltp, change, previous, band, turnover in rows:
        limit = previous * (1 + band / 100) if direction == "upper" else previous * (1 - band / 100)
        if abs(ltp - limit) <= max(tick * 2, 0.0002 * ltp) and (direction == "upper") == (change > 0):
            kind = f"{direction}_circuit"
            rec = _record(kind, symbol + ".NS", symbol, f"At the {direction} circuit ({band:g}% band)", f"Price {ltp:,.2f}, {change / previous * 100:+.1f}% on the day, turnover {turnover / 1e7:,.1f} crore",
                          today_iso, now_ts, "NSE price-band feed", "")
            rec["id"] = make_id(kind, symbol, today_iso)
            rec.update({"price": ltp, "move_pct": round(change / previous * 100, 2), "band": band, "turnover": turnover, "series": row.get("series")})
            points, reasons, cautions, tags = _evidence((stocks or {}).get(symbol + ".NS"), symbol, 1 if direction == "upper" else -1, context, market)
            if (stocks or {}).get(symbol + ".NS") or reasons or cautions:
                rec["points"], rec["reasons"], rec["cautions"], rec["tags"] = points, reasons, cautions, tags
            out.append(rec)
    out.sort(key=lambda r: -r["turnover"])
    return out


def _circuit_evidence(stock, sign):
    """(points, reasons, cautions) for a move towards the circuit from what the app already knows of the stock. sign is 1 for upper, -1 for lower. Each point is one
    independent line of evidence in the direction of the move; it is a count to rank by, not a probability."""
    points, reasons, cautions, tags = 0, [], [], []
    if not stock:
        return points, reasons, cautions, tags
    short = (stock.get("short") or {}).get("score")
    if isinstance(short, (int, float)) and sign * short >= 30:
        points += 1
        reasons.append(f"short-term signal {stock['short'].get('label') or short}")
        tags.append("signal")
    news = stock.get("news") or {}
    if news.get("items") and isinstance(news.get("score"), (int, float)) and sign * news["score"] > 0:
        points += 1
        reasons.append("news tone is " + ("positive" if sign > 0 else "negative"))
        tags.append("news")
    wanted = "bullish" if sign > 0 else "bearish"
    names = [p.get("name") for p in stock.get("patterns") or [] if isinstance(p, dict) and p.get("bias") == wanted and p.get("name")]
    if names:
        points += 1
        reasons.append(f"{names[0].lower()} pattern")
        tags.append("pattern")
    if (stock.get("pressure") or {}).get("label") == ("Buying pressure" if sign > 0 else "Selling pressure"):
        points += 1
        reasons.append(("buying" if sign > 0 else "selling") + " pressure in volume")
        tags.append("pressure")
    ratio = (stock.get("delivery") or {}).get("ratio")
    if isinstance(ratio, (int, float)) and ratio >= 1.3 and sign > 0:
        points += 1
        reasons.append("delivery above its usual level")
        tags.append("delivery")
    ind, price = stock.get("indicators") or {}, stock.get("price")
    if price and ind.get("sma50") and ind.get("sma200") and all(sign * (price - ind[k]) > 0 for k in ("sma50", "sma200")):
        points += 1
        reasons.append(("above" if sign > 0 else "below") + " its 50 and 200-day averages")
        tags.append("trend")
    funds = stock.get("fundamentals") or {}
    margin = funds.get("profit_margin")
    if isinstance(margin, (int, float)):
        if sign > 0 and margin < 0:
            cautions.append("loss-making on the last reported year")
            tags.append("loss_making")
        elif sign < 0 and margin < 0:
            points += 1
            reasons.append("loss-making company")
            tags.append("loss_making")
        elif sign > 0 and margin > 0 and (funds.get("revenue_growth") or 0) > 0:
            points += 1
            reasons.append("profitable and growing")
            tags.append("fundamentals")
    cap = funds.get("market_cap")
    if isinstance(cap, (int, float)) and 0 < cap < SMALL_CAP:
        cautions.append(f"small company (market value under ₹{SMALL_CAP / 1e7:,.0f} crore): a few orders can move it, and a run can reverse as fast")
        tags.append("small_cap")
    return points, reasons, cautions, tags


SMALL_CAP = 5e9              # rupees (₹500 crore)
RUN_TRAP = 3                 # straight circuit days after which a run is treated as a warning sign, not support


def circuit_context(surv_state, band_state, archive, today_iso, index_pct=None):
    """What the NSE and our own history say about a stock apart from its chart, for the circuit warnings:
    {"surveillance": {symbol: "ASM Long-term ..."}, "bands": {symbol: {"from", "to", "date"}}, "streaks": {(symbol, direction): straight circuit days before today}}.

    Surveillance (ASM and GSM) comes with tighter bands and trading limits. A band the NSE moved is a revision of how much room the price has. A stock that has hit the
    same circuit day after day is either in a real run or in the pattern SEBI describes in its price-manipulation orders, so a long run is a caution."""
    surveillance = {}
    for key in surv_state if isinstance(surv_state, list) else []:
        kind, _, rest = str(key).partition("|")
        symbol, _, stage = rest.partition("|")
        if kind in ("asm", "gsm") and symbol:
            surveillance[symbol] = f"{kind.upper()} {stage}".strip()
    days = sorted({r["date"] for r in archive or [] if r.get("type") in ("upper_circuit", "lower_circuit") and r.get("date") and r["date"] < today_iso})
    hit_days = {}
    for r in archive or []:
        direction = CIRCUIT_TYPES.get(r.get("type"))
        if direction in ("upper", "lower") and r.get("type") in ("upper_circuit", "lower_circuit") and r.get("date") in days:
            hit_days.setdefault((r["symbol"].removesuffix(".NS"), direction), set()).add(r["date"])
    streaks = {}
    for key, seen in hit_days.items():
        run = 0
        for day in reversed(days):
            if day in seen:
                run += 1
            else:
                break
        if run:
            streaks[key] = run
    return {"surveillance": surveillance, "bands": (band_state or {}).get("changes") or {}, "streaks": streaks, "index_pct": index_pct}


def _context_evidence(symbol, sign, context):
    """(points, reasons, cautions, tags) from circuit_context for one stock and direction. Surveillance and a long run cost a point; a wider band or a one or two day run adds one."""
    points, reasons, cautions, tags = 0, [], [], []
    if not context:
        return points, reasons, cautions, tags
    stage = (context.get("surveillance") or {}).get(symbol)
    if stage:
        points -= 1
        cautions.append(f"on the NSE surveillance list ({stage}): tighter limits, and the move may be the very thing it is watching")
        tags.append("surveillance")
    change = (context.get("bands") or {}).get(symbol)
    if change:
        old, new = change.get("from"), change.get("to")
        if isinstance(old, (int, float)) and isinstance(new, (int, float)) and old != new:
            wider = new == 0 or (old != 0 and new > old)
            label = lambda v: "no band" if v == 0 else f"{v:g}%"
            if wider == (sign > 0):
                points += 1
                reasons.append(f"NSE moved its band from {label(old)} to {label(new)} on {change.get('date')}")
            else:
                points -= 1
                cautions.append(f"NSE moved its band from {label(old)} to {label(new)} on {change.get('date')}")
            tags.append("band_wider" if wider else "band_narrower")
    run = (context.get("streaks") or {}).get((symbol, "upper" if sign > 0 else "lower"), 0)
    if run >= RUN_TRAP:
        cautions.append(f"{run} straight days at this circuit already: long runs are also how price manipulation looks, and the last buyers can be left holding")
        tags.append("long_run")
    elif run:
        points += 1
        reasons.append(f"also at this circuit on {'each of the last ' + str(run) + ' days' if run > 1 else 'the last trading day'}")
        tags.append("short_run")
    return points, reasons, cautions, tags


def _market_state(rows, stocks, tick=0.05):
    """What the whole market is doing at the circuits right now, from the NSE band rows: {"hits": {"upper": n, "lower": n}, "sector": {(sector, direction): n}}.
    A circuit wave (many stocks locked the same way, or several in one sector) is one of the patterns behind a stock joining it."""
    hits, sector = {"upper": 0, "lower": 0}, {}
    for direction, row, symbol, ltp, change, previous, band, turnover in rows:
        limit = previous * (1 + band / 100) if direction == "upper" else previous * (1 - band / 100)
        if abs(ltp - limit) <= max(tick * 2, 0.0002 * ltp) and (direction == "upper") == (change > 0):
            hits[direction] += 1
            name = ((stocks or {}).get(symbol + ".NS") or {}).get("sector")
            if name:
                sector[(name, direction)] = sector.get((name, direction), 0) + 1
    return {"hits": hits, "sector": sector}


WAVE_HITS = 10               # stocks at one circuit, and at least twice as many as at the other, before it counts as a market-wide wave
INDEX_MOVE = 0.5             # percent the index must have moved the same way to count as market support


def _market_evidence(stock, symbol, sign, context, market):
    """(points, reasons, cautions, tags) from the market's movement: the index, the number of stocks locked each way, and peers in the same sector."""
    points, reasons, cautions, tags = 0, [], [], []
    index = (context or {}).get("index_pct")
    if isinstance(index, (int, float)) and abs(index) >= INDEX_MOVE:
        if sign * index > 0:
            points += 1
            reasons.append(f"the market is {'rising' if sign > 0 else 'falling'} (Nifty {index:+.1f}%)")
            tags.append("market_with")
        else:
            cautions.append(f"the market is moving the other way (Nifty {index:+.1f}%)")
            tags.append("market_against")
    if market:
        mine, other = market["hits"]["upper" if sign > 0 else "lower"], market["hits"]["lower" if sign > 0 else "upper"]
        if mine >= WAVE_HITS and mine >= 2 * max(other, 1):
            points += 1
            reasons.append(f"a wave: {mine} stocks at the {'upper' if sign > 0 else 'lower'} circuit against {other} at the other")
            tags.append("wave")
        peers = market["sector"].get(((stock or {}).get("sector"), "upper" if sign > 0 else "lower"), 0) if (stock or {}).get("sector") else 0
        if peers >= 2:
            points += 1
            reasons.append(f"{peers} other {stock['sector']} stocks are at the same circuit")
            tags.append("sector_wave")
    return points, reasons, cautions, tags


def _evidence(stock, symbol, sign, context, market=None):
    """_circuit_evidence, circuit_context and the market's movement put together: (points, reasons, cautions, tags)."""
    parts = (_circuit_evidence(stock, sign), _context_evidence(symbol, sign, context), _market_evidence(stock, symbol, sign, context, market))
    return sum(p[0] for p in parts), [x for p in parts for x in p[1]], [x for p in parts for x in p[2]], [x for p in parts for x in p[3]]


def circuit_watch_records(upper, lower, now_ts, today_iso, stocks=None, min_band=5.0, min_turnover=1e7, min_progress=0.7, min_points=1, thin_progress=0.85,
                          thin_turnover=1e8, tick=0.05, context=None):
    """Records for stocks heading for their circuit: not there yet, but at least `min_progress` of the way from the previous close to the band limit on real turnover.

    A stock the app follows also needs `min_points` lines of supporting evidence in the direction of the move (see _circuit_evidence). A stock it does not follow has no
    evidence to weigh, so it must be `thin_progress` of the way there on `thin_turnover` rupees of trading; its alert says only what price and volume show.
    The NSE feed shows price and turnover, not the queue of orders, so this is a warning that the circuit is likely, not a promise. One record per stock, direction and day."""
    out = []
    rows = list(_band_rows(upper, lower, min_band, min_turnover))
    market = _market_state(rows, stocks, tick)
    for direction, row, symbol, ltp, change, previous, band, turnover in rows:
        sign = 1 if direction == "upper" else -1
        limit = previous * (1 + band / 100) if sign > 0 else previous * (1 - band / 100)
        progress = change / (previous * band / 100) * sign if sign * change > 0 else 0.0
        if abs(ltp - limit) <= max(tick * 2, 0.0002 * ltp) or progress < min_progress:
            continue
        stock = (stocks or {}).get(symbol + ".NS")
        points, reasons, cautions, tags = _evidence(stock, symbol, sign, context, market)
        if stock and points < min_points or not stock and (progress < thin_progress or turnover < thin_turnover):
            continue
        kind = f"circuit_watch_{'up' if sign > 0 else 'down'}"
        detail = f"Price {ltp:,.2f}, {change / previous * 100:+.1f}% on the day, {progress * 100:.0f}% of the way to the {band:g}% band, turnover {turnover / 1e7:,.1f} crore"
        if reasons:
            detail += "; " + ", ".join(reasons)
        if cautions:
            detail += "; caution: " + ", ".join(cautions)
        rec = _record(kind, symbol + ".NS", symbol, f"Heading for the {direction} circuit ({progress * 100:.0f}% of the {band:g}% band)", detail, today_iso, now_ts, "NSE price-band feed", "")
        rec["id"] = make_id(kind, symbol, today_iso)
        rec.update({"price": ltp, "move_pct": round(change / previous * 100, 2), "band": band, "progress": round(progress, 2), "turnover": turnover, "points": points,
                    "reasons": reasons, "cautions": cautions, "tags": tags, "limit": round(limit, 2)})
        out.append(rec)
    out.sort(key=lambda r: (-r["points"], -r["progress"], -r["turnover"]))
    return out


# ---------- circuit warnings: the list for the next session, and the record of how they turned out ----------
CIRCUIT_TYPES = {"upper_circuit": "upper", "lower_circuit": "lower", "circuit_watch_up": "upper", "circuit_watch_down": "lower"}
LOG_DAYS = 60
RELIABLE_AFTER = 30          # warnings settled before a hit rate is called reliable (the same bar as the track record)


def next_session_candidates(records, today_iso, limit=10, min_score=3):
    """Stocks worth watching for a circuit in the next session, from today's circuit hits and warnings: [{symbol, name, direction, hit, ...}] best first.

    A stock scores its lines of evidence, 2 for having hit the circuit today, 1 for getting 90% of the way without hitting it, 1 for 20 crore or more of turnover. Hits and warnings for
    the same stock and direction are one candidate. Nothing here says the circuit will come: the order queue is not public."""
    found = {}
    for r in records or []:
        direction = CIRCUIT_TYPES.get(r.get("type"))
        if not direction or r.get("date") != today_iso:
            continue
        c = found.setdefault((r["symbol"], direction), {"symbol": r["symbol"], "name": r["name"], "direction": direction, "hit": False, "progress": 0.0, "points": 0, "reasons": [],
                                                       "cautions": [], "tags": [], "price": None, "move_pct": None, "turnover": 0, "band": r.get("band")})
        c["hit"] = c["hit"] or r["type"].endswith("_circuit")
        c["progress"] = max(c["progress"], r.get("progress") or (1.0 if c["hit"] else 0.0))
        if (r.get("points") or 0) >= c["points"]:
            c["points"], c["reasons"], c["cautions"], c["tags"] = r.get("points") or 0, r.get("reasons") or [], r.get("cautions") or [], r.get("tags") or []
        if r.get("turnover", 0) >= c["turnover"]:
            c.update({"price": r.get("price"), "move_pct": r.get("move_pct"), "turnover": r.get("turnover", 0)})
    out = []
    for c in found.values():
        c["score"] = c["points"] + (2 if c["hit"] else 0) + (1 if not c["hit"] and c["progress"] >= 0.9 else 0) + (1 if c["turnover"] >= 2e8 else 0)
        if c["score"] >= min_score:
            out.append(c)
    out.sort(key=lambda c: (-c["score"], -c["turnover"], c["symbol"]))
    return out[:limit]


def track_circuit_log(log, records, candidates, today_iso, market_open, session_over, now_ts):
    """The record of circuit warnings and how each turned out. log is {"alerts": {id: entry}, "days": [days the market was open]}; returns the updated log.

    A warning ("watch") is a hit if the stock reached that circuit the same day, a miss once the day is over. A next-session candidate is a hit if the stock reached the circuit
    on the first open day after the list, a miss once that day is over. Entries are kept 60 days."""
    log = {"alerts": {k: dict(v) for k, v in ((log or {}).get("alerts") or {}).items()}, "days": list((log or {}).get("days") or [])}
    if market_open and today_iso not in log["days"]:
        log["days"] = sorted(log["days"] + [today_iso])[-LOG_DAYS:]
    for r in records or []:
        if r.get("type") in ("circuit_watch_up", "circuit_watch_down") and r["id"] not in log["alerts"]:
            log["alerts"][r["id"]] = {"kind": "watch", "symbol": r["symbol"], "direction": CIRCUIT_TYPES[r["type"]], "day": r["date"], "progress": r.get("progress"),
                                      "points": r.get("points", 0), "tags": list(r.get("tags") or []), "ts": r["ts"], "result": "open"}
    for c in candidates or []:
        key = make_id("next", c["symbol"], c["direction"], today_iso)
        if key not in log["alerts"]:
            log["alerts"][key] = {"kind": "next", "symbol": c["symbol"], "direction": c["direction"], "day": today_iso, "progress": round(c["progress"], 2), "points": c["points"],
                                  "score": c["score"], "tags": list(c.get("tags") or []), "ts": now_ts, "result": "open"}
    hits = {(r["symbol"], CIRCUIT_TYPES[r["type"]], r["date"]) for r in records or [] if r.get("type") in ("upper_circuit", "lower_circuit")}

    def over(day):
        return day < today_iso or (day == today_iso and session_over)

    for entry in log["alerts"].values():
        if entry["result"] != "open":
            continue
        target = entry["day"] if entry["kind"] == "watch" else next((d for d in log["days"] if d > entry["day"]), None)
        if target is None:
            continue
        if (entry["symbol"], entry["direction"], target) in hits:
            entry["result"] = "hit"
        elif over(target):
            entry["result"] = "miss"
    cutoff = (datetime.fromisoformat(today_iso) - timedelta(days=LOG_DAYS)).strftime("%Y-%m-%d")
    log["alerts"] = {k: v for k, v in log["alerts"].items() if v["day"] >= cutoff}
    return log


def circuit_log_summary(log):
    """For the Announcements tab: per kind of warning, how many are settled, how many reached the circuit, and the 95% range (engine/ledger.py's Wilson interval)."""
    from .ledger import wilson
    out = {"since": None}
    entries = list(((log or {}).get("alerts") or {}).values())
    for kind in ("watch", "next"):
        mine = [e for e in entries if e["kind"] == kind]
        settled = [e for e in mine if e["result"] in ("hit", "miss")]
        hits = sum(1 for e in settled if e["result"] == "hit")
        out[kind] = {"settled": len(settled), "hits": hits, "open": len(mine) - len(settled), "range": wilson(hits, len(settled)), "reliable": len(settled) >= RELIABLE_AFTER}
    out["since"] = min((e["day"] for e in entries), default=None)
    by_tag = {}
    for e in entries:
        if e["result"] in ("hit", "miss"):
            for tag in e.get("tags") or []:
                row = by_tag.setdefault(tag, {"settled": 0, "hits": 0})
                row["settled"] += 1
                row["hits"] += e["result"] == "hit"
    out["by_tag"] = by_tag            # which lines of evidence were present when a warning settled, to see in time which ones separate hits from misses
    return out


# ---------- surveillance and F&O ban ----------
def _surv_rows(asm, gsm):
    """{(list, symbol, stage): (name, description)} from the NSE ASM (long and short term) and GSM lists."""
    out = {}
    for term in ("longterm", "shortterm"):
        for row in ((asm or {}).get(term) or {}).get("data", []) if isinstance(asm, dict) else []:
            if isinstance(row, dict) and row.get("symbol"):
                out[("asm", row["symbol"], f"{'Long' if term == 'longterm' else 'Short'}-term {row.get('asmSurvIndicator') or ''}".strip())] = (row.get("companyName"), row.get("survDesc"))
    for row in gsm if isinstance(gsm, list) else []:
        if isinstance(row, dict) and row.get("symbol"):
            out[("gsm", row["symbol"], f"Stage {row.get('gsmStage') or ''}".strip())] = (row.get("companyName"), row.get("survDesc"))
    return out


def surveillance_records(asm, gsm, previous, now_ts, today_iso):
    """(records, state): additions to and removals from the ASM and GSM lists since `previous` (the state returned last time). The first call only records the lists."""
    now_rows = _surv_rows(asm, gsm)
    if not now_rows and not (isinstance(asm, dict) or isinstance(gsm, list)):
        return [], previous
    keys = sorted("|".join(k) for k in now_rows)
    if not isinstance(previous, list):
        return [], keys
    old = set(previous)
    out = []
    for key, (name, description) in now_rows.items():
        joined = "|".join(key)
        if joined in old:
            continue
        kind, symbol, stage = key
        rec = _record(kind, symbol + ".NS", name, f"Added to the {label_of(kind)}: {stage}", description, today_iso, now_ts, f"NSE {kind.upper()} list (official)", "")
        rec["id"] = make_id(kind, symbol, stage, today_iso, "added")
        out.append(rec)
    for joined in sorted(old - set(keys)):
        kind, symbol, stage = (joined.split("|") + ["", ""])[:3]
        if kind not in ("asm", "gsm"):
            continue
        rec = _record(kind, symbol + ".NS", symbol, f"Removed from the {label_of(kind)}: {stage}", None, today_iso, now_ts, f"NSE {kind.upper()} list (official)", "")
        rec["id"] = make_id(kind, symbol, stage, today_iso, "removed")
        out.append(rec)
    return out, keys


def fo_ban_records(text, previous, now_ts, today_iso):
    """(records, state) for the F&O ban file ("Securities in Ban For Trade Date ...:" then "1,SYMBOL" lines): who entered or left the ban since the last run."""
    if not text or "Ban" not in text:
        return [], previous
    symbols = sorted({line.split(",")[1].strip() for line in text.splitlines() if "," in line and line.split(",")[0].strip().isdigit() and len(line.split(",")) > 1})
    if not isinstance(previous, list):
        return [], symbols
    out = []
    for symbol, verb in [(s, "entered") for s in symbols if s not in previous] + [(s, "left") for s in previous if s not in symbols]:
        rec = _record("fo_ban", symbol + ".NS", symbol, f"{symbol} {verb} the F&O ban period", "Fresh positions are not allowed in the F&O contracts of a stock in its ban period" if verb == "entered" else None,
                      today_iso, now_ts, "NSE F&O ban list (official)", "")
        rec["id"] = make_id("fo_ban", symbol, verb, today_iso)
        out.append(rec)
    return out, symbols


# ---------- price moves from quotes ----------
def gap_records(quotes, market_of, now_ts, today_iso, min_gap=3.0, thresholds=None):
    """Records for stocks that opened at least `min_gap` percent away from the previous close. Main-list liquidity floors only (the same as the mover alerts)."""
    t = thresholds or {"min_price": 10.0, "min_avg_volume": 50_000, "min_cap": 5e9}
    out = []
    for symbol, q in (quotes or {}).items():
        if market_of.get(symbol) != "IN" or q.get("state") not in (None, "REGULAR"):
            continue
        opening, previous, price, avg, cap = q.get("open"), q.get("prev_close"), q.get("price"), q.get("avg_volume"), q.get("cap") or 0
        if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 for v in (opening, previous, price)) or not avg or avg < t["min_avg_volume"] or price < t["min_price"] or cap < t["min_cap"]:
            continue
        gap = (opening / previous - 1) * 100
        if abs(gap) < min_gap:
            continue
        kind = "gap_up" if gap > 0 else "gap_down"
        rec = _record(kind, symbol, symbol.replace(".NS", ""), f"Opened {gap:+.1f}% from the previous close", f"Open {opening:,.2f}, previous close {previous:,.2f}, now {price:,.2f}", today_iso, now_ts,
                      "Yahoo Finance quote (delayed)", "")
        rec["id"] = make_id(kind, symbol, today_iso)
        rec.update({"price": price, "move_pct": round(gap, 2), "open": opening, "prev_close": previous})
        out.append(rec)
    out.sort(key=lambda r: -abs(r["move_pct"]))
    return out


def surge_crash_records(events, names, now_ts, today_iso, threshold=10.0):
    """Records for movers (engine/wide.mover_events) that rose or fell at least `threshold` percent today: a surge or a crash."""
    out = []
    for e in events or []:
        move = e.get("move")
        if not isinstance(move, (int, float)) or abs(move) < threshold:
            continue
        kind = "surge" if move > 0 else "crash"
        symbol = e["symbol"]
        rec = _record(kind, symbol, (names or {}).get(symbol), f"{move:+.1f}% today", "; ".join(e.get("tags") or []) or None, today_iso, now_ts, "Yahoo Finance quote (delayed)", "")
        rec["id"] = make_id(kind, symbol, today_iso)
        rec.update({"price": e.get("price"), "move_pct": move, "small": bool(e.get("small"))})
        out.append(rec)
    return out


# ---------- archive for the website ----------
def merge_archive(old, new, now_ts, days=7, cap=800):
    """The archive with new records added (an id seen before keeps its first ts and gains any new fields), records older than `days` days dropped, newest first, at most `cap`."""
    by_id = {r["id"]: r for r in old or [] if isinstance(r, dict) and r.get("id")}
    for r in new or []:
        if r["id"] in by_id:
            by_id[r["id"]] = {**r, **{"ts": by_id[r["id"]]["ts"]}}
        else:
            by_id[r["id"]] = r
    cutoff = now_ts - days * 86400
    kept = [r for r in by_id.values() if r.get("ts", 0) >= cutoff]
    kept.sort(key=lambda r: (-r.get("ts", 0), r["id"]))
    return kept[:cap]


def counts(records):
    out = {}
    for r in records:
        out[r["type"]] = out.get(r["type"], 0) + 1
    return out
