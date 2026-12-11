"""The messages of the scheduled feeds (engine/feeds.py), in three styles. Cards that already exist in engine/digest.py are reused.

  A  a numbered heading with sub-points: important filings, text entries (corporate actions, events), the brief
  B  one numbered line per item, figures inline: headlines, news lines, and the indexes, commodities and sectors lines
  C  a headline entry: '1. <b>Company</b> · key figures', then a bullet of detail (readings, movers, circuits, deals, gaps, breaches, IPOs, surveillance). A direction is a 🟢▲ or 🔴▼ in the section title.
The caption and the source of a message are printed once, after the entries.

Every message has a bold title with the IST time, its hashtags, sections of numbered entries (numbering restarts in each section) and the advisory footer.
Every entry carries hashtags (the stock symbol, the kind of alert) so they can be searched in Telegram.
"""
import html
import re
from datetime import datetime

from . import alerts, digest, feed_items

esc = html.escape
MAX_TAGS = 3                       # a few hashtags are searchable; a long row of them is noise
NBSP = chr(160)                    # a no-break space: Telegram keeps it, so the sub-points stay indented
SECTION_OF = {"signal": digest.READINGS_TITLE, "deal": digest.DEALS_TITLE, "mover": digest.MOVERS_TITLE, "low52": digest.LOW_TITLE, "ipo": "━━ IPO BREAKOUTS ━━",
              "brief": digest.BRIEF_TITLE, "news": digest.NEWS_TITLE, "bulk": "━━ BULK DEALS ━━", "filing": "━━ IMPORTANT FILINGS ━━"}
ICONS = {"readings": "\U0001F7E2", "movers": "\U0001F4C8", "ipo_breakout": "\U0001F680", "deals": "\U0001F9F1", "filings": "\U0001F4D1", "news": "\U0001F4F0", "indexes": "\U0001F4CA",
         "commodities": "\U0001F6E2", "sectors": "\U0001F9ED", "news_digest": "\U0001F5DE", "ipo_upcoming": "\U0001F4C5", "events_today": "\U0001F5D3", "weekly": "\U0001F4C6",
         "bulk_deals": "📦", "volatility": "⚡", "circuits": "🚦", "corp_actions": "📜", "surveillance": "🛑", "gaps": "📊", "action_dates": "🗓", "circuit_next": "🚦", "urgent": "⚠️"}


def tag_line(tags):
    tags = [t for t in (tags or []) if str(t).startswith("#")][:MAX_TAGS]
    return "  " + " ".join(esc(t) for t in tags) if tags else ""


def stock_tags(item, *extra):
    """Hashtags of a stock item: its symbol, then the extras (the kind of alert)."""
    return [t for t in dict.fromkeys([feed_items.symbol_tag(item.get("symbol")), *extra]) if t]


def list_item(number, card, tags=None):
    """Style A: '1. <b>Heading</b>' with the card's other lines as indented sub-points, then the hashtags."""
    lines = card.split("\n")
    out = [f"{number}. {lines[0]}"]
    for line in lines[1:]:
        if line.startswith("   " + digest.DASH):
            out.append(NBSP * 6 + line.strip())
        elif line.startswith(digest.BULLET):
            out.append(NBSP * 3 + line)
        else:
            out.append(NBSP * 3 + f"{digest.BULLET} {line}")
    if tags:
        out.append(NBSP * 3 + tag_line(tags).strip())
    return "\n".join(out)


def filing_card(item):
    lines = [f"<b>{esc(item['name'])}: {esc(item['event_label'])}</b>", f"{digest.BULLET} {esc(digest.quiet(digest._clip(item['title'], digest.MAX_TITLE)))}"]
    if isinstance(item.get("impact"), (int, float)):
        lines.append(f"{digest.BULLET} Importance: {item['impact']}/100 (rule-based)")
    lines.append(f"{digest.BULLET} Source: {esc(item['source'])} · {esc(item['when'])}")
    if str(item.get("link") or "").startswith("https://"):
        lines.append(f"{digest.BULLET} {alerts.anchor(item['link'], 'Read filing')}")
    return "\n".join(lines)


def entry_card(item, link):
    lines = [f"<b>{esc(digest.quiet(digest._clip(item['heading'], 160)))}</b>"] + [f"{digest.BULLET} {esc(digest.quiet(digest._clip(p, 220)))}" for p in item.get("points") or []]
    url = item.get("link") or link
    if str(url or "").startswith("https://"):
        lines.append(f"{digest.BULLET} {alerts.anchor(url, 'Read filing' if item.get('feed') == 'corp_actions' else 'Details')}")
    return "\n".join(lines)


def line_item(number, item):
    """Style B: one numbered line with the figures inline and the hashtags at the end."""
    kind = item["kind"]
    if kind in ("mover", "low52"):
        body = (f"<b>{esc(item['name'])}</b> · {esc('; '.join(item['tags']))}{' · small stock' if item.get('small') else ''} · "
                f"{esc(alerts.money_text(item['price'], item.get('currency') or ''))}")
        move = item.get("move") if isinstance(item.get("move"), (int, float)) else 0
        extra = ("#Surge" if move >= 10 else "#Crash" if move <= -10 else "#Rising" if move > 0 else "#Falling") if kind == "mover" else "#52WeekLow"
        tags = stock_tags(item, "#Mover" if kind == "mover" else "#52WeekLow", extra)
    elif kind == "ipo":
        body = f"\U0001F680 <b>{esc(item['name'])}</b> · {esc('; '.join(item['tags']))} · {esc(alerts.money_text(item['price'], item.get('currency') or ''))}"
        tags = stock_tags(item, "#IPOBreakout")
    elif kind == "deal":
        body = (f"<b>{esc(item['name'])}</b> · block deal {item['qty']:,} shares at {esc(alerts.money_text(item['price'], 'INR'))} ({esc(alerts.money_crore(item['value']))})"
                + (f" · {item['pchange']:+.2f}%" if isinstance(item.get("pchange"), (int, float)) else ""))
        tags = stock_tags(item, "#BlockDeal")
    elif kind == "bulk":
        client = f" · {esc(digest.quiet(item['client']))}" if item.get("client") else ""
        body = (f"<b>{esc(item['name'])}</b> · {esc(item['side'])} {item['qty']:,.0f} shares at {esc(alerts.money_text(item['price'], 'INR'))} "
                f"({esc(alerts.money_crore(item['value']))}){client}")
        tags = stock_tags(item, "#BulkDeal", "#Buy" if item["side"] == "BUY" else "#Sell")
    elif kind == "news":
        source = esc(digest.quiet(item["source"] or "unknown"))
        age = esc(alerts.news.age_text(item.get("age_min")) or "time unknown")
        read = f" {alerts.anchor(item['link'], 'Read article')}" if str(item.get("link") or "").startswith("https://") else ""
        body = f"<b>{esc(item['name'])}</b>: {esc(digest.quiet(digest._clip(item['title'], 150)))} ({source}, {age}){read}"
        tags = stock_tags(item, "#News")
    else:
        read = f" {alerts.anchor(item['link'], 'Read article')}" if str(item.get("link") or "").startswith("https://") else ""
        body = esc(digest.quiet(item.get("text") or item.get("name") or "")) + read
        tags = item.get("tags")
    return f"{number}. {body}" + tag_line(tags)


def table_block(item):
    """Style C: one numbered line per row (small phones wrap a monospace table), the figures separated by dots; a feed with `labelled` names each figure.
    Extra columns (`more`) join the line of the same row. Then the notes, the source and the hashtags."""
    header, extra = item["header"], item.get("more") or []
    lines = []
    split = item.get("split")
    for index, row in enumerate(item["rows"]):
        if split and index in (0, split[0]):
            lines.append(f"<i>{esc(split[1] if index == 0 else split[2])}</i>")
        cells = [(header[c], v) for c, v in enumerate(row) if c]
        for more in extra:
            if index < len(more["rows"]):
                cells += [(more["header"][c], v) for c, v in enumerate(more["rows"][index]) if c]
        figures = [f"{h} {v}" if item.get("labelled") and h else str(v) for h, v in cells]
        lines.append(f"{index + 1}. <b>{esc(row[0])}</b> · " + esc(" · ".join(figures)))
    parts = [chr(10).join(lines)]
    if item.get("notes"):
        parts.append(chr(10).join(esc(n) for n in item["notes"]))
    parts.append(esc("Source: " + item["source"]) + chr(10) + tag_line(item.get("tags")).strip())
    return digest.NL2.join(parts)


# ---------- numbers go in tables: each alert that carries figures becomes a row of a monospace table ----------
def money(value):
    """A price or level without the currency sign (the caption says rupees): two decimals under 1,000, one above, so a column lines up."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return "-"
    return f"{value:,.2f}" if abs(value) < 1000 else f"{value:,.1f}"


def quantity(value):
    if not isinstance(value, (int, float)):
        return "-"
    return f"{value / 1e7:,.2f}cr" if value >= 1e7 else f"{value / 1e5:,.1f}L" if value >= 1e5 else f"{value:,.0f}"


def crore(value):
    if not isinstance(value, (int, float)):
        return "-"
    return f"{value / 1e7:,.1f}cr" if value >= 1e6 else f"{value / 1e5:,.1f}L"


def pct(value, digits=1):
    return f"{value:+.{digits}f}%" if isinstance(value, (int, float)) else "-"


def short(symbol, width=10):
    return str(symbol or "").replace(".NS", "").replace(".BO", "")[:width]


def one_day(iso):
    try:
        return datetime.strptime(iso, "%Y-%m-%d").strftime("%d %b").lstrip("0")
    except (TypeError, ValueError):
        return "-"


def day_range(first, last):
    try:
        a, b = datetime.strptime(first, "%Y-%m-%d"), datetime.strptime(last, "%Y-%m-%d")
    except (TypeError, ValueError):
        return "-"
    return f"{a.day}-{b.day} {b:%b}" if a.month == b.month else f"{a.day} {a:%b}-{b.day} {b:%b}"


def _note_of(tags):
    """The mover's tags without the percentage, shortened: 'volume 7.9x average' becomes 'vol 7.9x'."""
    out = []
    for t in tags or []:
        if re.match(r"^[+-]\d", t):
            continue
        t = re.sub(r"volume (\S+) average", r"vol \1", t).replace("at 52-week high", "52w high").replace("at 52-week low", "52w low")
        out.append(t)
    return "; ".join(out)


YAHOO = "Yahoo Finance (delayed)"


def T(header, aligns, row):
    return {"header": header, "aligns": aligns, "rows": [row]}


UP, DOWN = feed_items.UP, feed_items.DOWN


def name_of(item, width=30):
    """The company name when the item has one, else the short symbol."""
    name = str(item.get("name") or "").strip()
    return (name or short(item.get("symbol"), 24))[:width]


def dated(iso, today=None):
    """'12 Dec', with 'today' or 'tomorrow' added when the date is that close."""
    text = one_day(iso)
    try:
        days = (datetime.strptime(iso, "%Y-%m-%d").date() - today).days if today else None
    except (TypeError, ValueError):
        days = None
    return f"{text} ({'today' if days == 0 else 'tomorrow'})" if days in (0, 1) else text


def pairs(*cells):
    """'Qty: 10.0L · Price: 101.00' from (label, value) cells; a cell with no value is left out. None when nothing is left."""
    out = [f"{h}: {v}" for h, v in cells if v not in (None, "", "-")]
    return " · ".join(out) or None


def row(title, head, details=(), notes=(), caption="", source="", tags=None, icon="", link=False):
    """One alert as the renderer sees it: a headline (the key figures), bullet lines of detail, notes, and what is printed once per message (caption, source)."""
    return {"title": title, "head": head, "details": [d for d in details if d], "notes": list(notes), "caption": caption, "source": source, "tags": tags, "icon": icon, "link": link}


def to_row(item, today=None):
    """A description of how an alert item becomes a headline with detail lines, or None when the item stays a text entry. Result: {"title", "head", "details", "notes", "caption", "source", "tags", "icon", "link"};
    a weekly summary instead has "kv" rows (measure, value)."""
    kind, stats = item.get("kind"), item.get("stats") or {}
    sym, name = short(item.get("symbol"), 24), name_of(item)
    if kind in ("mover", "low52"):
        move = item.get("move") if isinstance(item.get("move"), (int, float)) else 0
        title = f"{DOWN} 52-WEEK LOWS" if kind == "low52" else f"{UP} RISING" if move >= 0 else f"{DOWN} FALLING"
        extra = "#52WeekLow" if kind == "low52" else "#Surge" if move >= 10 else "#Crash" if move <= -10 else "#Rising" if move > 0 else "#Falling"
        note = _note_of(item.get("tags")) or ("52w low" if kind == "low52" else "")
        note = (note + ("; small stock" if item.get("small") else "")).strip("; ")
        return {**row(title, f"{pct(move)} · {money(item.get('price'))}", notes=[note] if note else [], caption="Prices in rupees", source=YAHOO, tags=stock_tags(item, "#Mover", extra)), "name": name}
    if kind == "ipo":
        level = re.search(r"([\d,]+\.\d+)", " ".join(item.get("tags") or []))
        move = item.get("move") if isinstance(item.get("move"), (int, float)) else 0
        return {**row("IPO BREAKOUTS", f"{pct(item.get('move'))} · {money(item.get('price'))}", [pairs(("Listing-day level", level.group(1) if level else None))],
                      caption="Level is the listing-day high (breakout) or low (breakdown). Prices in rupees", source=YAHOO, tags=stock_tags(item, "#IPOBreakout"), icon=UP if move >= 0 else DOWN), "name": name}
    if kind == "deal":
        return {**row("BLOCK DEALS", f"{crore(item.get('value'))} · {money(item.get('price'))}", [pairs(("Qty", quantity(item.get("qty"))), ("Chg", pct(item.get("pchange"), 2) if isinstance(item.get("pchange"), (int, float)) else None))],
                      caption="Chg is against the previous close. Prices in rupees. Buyer and seller are published after the close", source="NSE live block-deals feed", tags=stock_tags(item, "#BlockDeal")), "name": name}
    if kind == "bulk":
        buy = item.get("side") == "BUY"
        return {**row("BULK DEALS", f"{item.get('side', '')} {crore(item.get('value'))} · {money(item.get('price'))}", [pairs(("Qty", quantity(item.get("qty")))), pairs(("Client", item.get("client")))],
                      caption="Client names as the NSE publishes them. Prices in rupees", source="NSE large-deals file (published after the close)", tags=stock_tags(item, "#BulkDeal", "#Buy" if buy else "#Sell"), icon=UP if buy else DOWN), "name": name}
    if kind == "signal":
        levels = item.get("levels") or {}
        side = item.get("side")
        word = "BULLISH" if side == "buy" else "BEARISH" if side == "sell" else "MIXED"
        notes = [alerts.compact(r) for r in (item.get("reasons") or [])[:2]]
        caption = "Ref = nearest resistance or support. Risk = volatility risk level. Prices in rupees"
        if notes:
            caption += chr(10) + "Key: " + alerts.LEGEND
        score = f"Score {item['score']:+d}" if isinstance(item.get("score"), int) else "Score -"
        return {**row(f"{UP + ' ' if side == 'buy' else DOWN + ' ' if side == 'sell' else ''}{word} READINGS, {'WEEKS' if item.get('horizon') == 'short' else 'MONTHS-TO-YEARS'} VIEW",
                      f"{score} · {money(item.get('price'))}", [pairs(("Ref", money(levels.get("price")) if levels.get("price") else None), ("Risk", money(levels.get("risk_price")) if levels.get("risk_price") else None))],
                      notes, caption, YAHOO, stock_tags(item, "#Bullish" if side == "buy" else "#Bearish" if side == "sell" else "#Mixed", "#WeeksView" if item.get("horizon") == "short" else "#LongTerm")), "name": name}
    if kind == "entry" and stats:
        if "ratio" in stats:
            notes = [p for p in item.get("points", []) if p.startswith("Earlier reading alert")]
            move = stats["move_pct"]
            return {**row("VOLATILITY BREACHES", f"{pct(move)} · {stats['ratio']:.1f}x its usual range", [pairs(("Price", money(stats["price"])), ("Prev", money(stats["previous"])))], notes,
                          f"Usual range = the 14-day average daily range (ATR {money(stats['atr'])}). Beyond 2x is unusually large. Prices in rupees", YAHOO, item.get("tags"), icon=UP if move >= 0 else DOWN),
                    "name": name_of(item) if item.get("name") else sym or short(item.get("heading", "").split(":")[0], 24)}
        if "status" in stats:
            iname = str(stats.get("name") or "")[:32]
            sub = f"{stats['sub']:.1f}x" if isinstance(stats.get("sub"), (int, float)) else None
            gmp = pct(stats.get("gmp_pct"), 0) if stats.get("gmp_pct") is not None else None
            return {**row("UPCOMING IPOS", f"{day_range(stats.get('open'), stats.get('close'))} · {money(stats.get('price'))}", [pairs(("Subscribed", sub), ("GMP", gmp))],
                          [f"{stats['status']}" + ("" if str(stats["status"]).startswith("lists") else f", lists {one_day(stats.get('listing'))}")],
                          "Subscribed = subscription so far. GMP = grey-market premium, unofficial. Price in rupees", "Investorgain and the exchanges", item.get("tags")), "name": iname}
        if "ex" in stats:
            when = f"ex {dated(stats['ex'], today)}" if stats.get("ex") else None
            return {**row("SHARE ACTIONS COMING UP", " · ".join(x for x in (stats["label"], when) if x), [pairs(("Record date", dated(stats["record"], today) if stats.get("record") else None))],
                          source="NSE corporate actions (official)", tags=item.get("tags")), "name": name}
        if "direction" in stats:
            move, price = stats.get("move_pct"), stats.get("price")
            head = " · ".join(x for x in (stats.get("what"), (pct(move) if isinstance(move, (int, float)) else None), (money(price) if price else None)) if x)
            notes = ([f"For: {', '.join(stats['reasons'])}" if stats.get("reasons") else "For: price and volume only"]
                     + ([f"Against: {', '.join(stats['cautions'])}"] if stats.get("cautions") else []))
            return {**row(item.get("title"), head, [pairs(("Turnover", crore(stats.get("turnover"))))], notes, feed_items.NOT_A_PREDICTION, "the app's circuit evidence, from the NSE price-band feed", item.get("tags"), link=True), "name": name}
        if "last" in stats:
            moved = re.match(r"([+-]\d+(?:\.\d+)?)%", str((stats.get("tags") or [""])[0]))
            icon = (UP if float(moved.group(1)) >= 0 else DOWN) if moved else ""
            return {**row(item.get("title") or "INDEX ALERT", ", ".join(stats.get("tags") or []), [pairs(("Level", f"{stats['last']:,.2f}"))], [stats["hint"]] if stats.get("hint") else [], "", stats.get("source") or "NSE", item.get("tags"), icon=icon), "name": stats["name"]}
        if "kv" in stats:
            return {"title": "WEEKLY SUMMARY, TRACK RECORD", "kv": stats["kv"], "notes": item.get("points") or [], "caption": "", "source": "the app's track-record ledger", "tags": item.get("tags")}
    if kind == "line" and stats:
        if "band" in stats and "progress" in stats:
            progress = stats.get("progress")
            limit = stats.get("limit")
            notes = ([f"For: {', '.join(stats['reasons'])}" if stats.get("reasons") else "For: price and volume only"] + ([f"Against: {', '.join(stats['cautions'])}"] if stats.get("cautions") else []))
            return {**row(item.get("title"), f"{pct(stats['move_pct'])} · {money(stats['price'])}",
                          [pairs(("Limit", money(limit) if limit else None), ("Reached", f"{progress * 100:.0f}% of the way" if isinstance(progress, (int, float)) else None)), pairs(("Band", f"{stats['band']:g}%"), ("Turnover", crore(stats["turnover"])))],
                          notes, "Prices in rupees. " + feed_items.NOT_A_PREDICTION, "NSE price-band feed", item.get("tags")), "name": name}
        if "band" in stats:
            return {**row(item.get("title"), f"{pct(stats['move_pct'])} · {money(stats['price'])}", [pairs(("Band", f"{stats['band']:g}%"), ("Turnover", crore(stats["turnover"])))], caption="Prices in rupees",
                          source="NSE price-band feed", tags=item.get("tags")), "name": name}
        if "gap_pct" in stats:
            return {**row(item.get("title"), f"{pct(stats['gap_pct'])} · {money(stats['price'])}", [pairs(("Open", money(stats.get("open"))), ("Prev close", money(stats.get("prev"))))],
                          caption="Gap is the open against the previous close. Prices in rupees", source=YAHOO, tags=item.get("tags")), "name": name}
        if "plain" in stats:
            return {**row(item.get("title"), stats["plain"], tags=item.get("tags"), source="NSE surveillance lists"), "name": name}
    return None


def entry_of_row(number, rw):
    """One alert as a numbered entry: '1. 🟢▲ <b>Name</b> · key figures', then a bullet for each detail and note, then its own hashtags. A weekly summary is a list of 'measure: value' bullets."""
    if rw.get("kv"):
        out = [f"{digest.BULLET} {esc(r[0])}: {esc(r[1])}" for r in rw["kv"]]
        return chr(10).join(out + [f"{digest.BULLET} {esc(n)}" for n in rw.get("notes") or []])
    sub = NBSP * 3 + digest.BULLET + " "
    icon = rw.get("icon")
    head = f"{number}. {icon + ' ' if icon else ''}<b>{esc(rw['name'])}</b>" + (f" · {esc(rw['head'])}" if rw.get("head") else "")
    out = [head] + [sub + esc(d) for d in rw.get("details") or []] + [sub + esc(n) for n in rw.get("notes") or []]
    if rw.get("link") and str(rw.get("url") or "").startswith("https://"):
        out.append(sub + alerts.anchor(rw["url"], "Details"))
    tags = tag_line(rw.get("tags")).strip()
    if tags:
        out.append(NBSP * 3 + tags)
    return chr(10).join(out)


def group_block(group):
    """The entries of consecutive rows with the same title, numbered from 1. The caption and the source are printed once per message, by tail_of."""
    return digest.NL2.join(entry_of_row(n, rw) for n, rw in enumerate(group["items"], 1))


def tail_of(rows):
    """The caption sentences and the sources of all rows of a message, each said once: 'Prices in rupees' appears one time even when five sections carry it."""
    seen_lines, sentences, sources = [], [], []
    for rw in rows:
        for line in str(rw.get("caption") or "").split(chr(10)):
            if line.startswith("Key: "):
                if line not in seen_lines:
                    seen_lines.append(line)
                continue
            for sentence in re.split(r"(?<=[a-z0-9)])\. ", line.strip().rstrip(".")):
                if sentence and sentence not in sentences:
                    sentences.append(sentence)
        if rw.get("source") and rw["source"] not in sources:
            sources.append(rw["source"])
    lines = ([". ".join(sentences) + "."] if sentences else []) + seen_lines + (["Source: " + "; ".join(sources)] if sources else [])
    return chr(10).join(esc(line) for line in lines)


def _section(item):
    kind = item["kind"]
    if kind == "mover":                                  # movers are shown as rising or falling
        return "━━ RISING ━━" if (item.get("move") or 0) >= 0 else "━━ FALLING ━━"
    title = item.get("title") if kind in ("table", "entry", "line") and item.get("title") else SECTION_OF.get(kind, digest.NEWS_TITLE)
    return title if str(title).startswith("━") else f"━━ {title} ━━"


def render_feed(items, links, now_ts, label, feed_tags=(), icon="\U0001F4CA", max_chars=None, max_messages=digest.MAX_MESSAGES):
    """[(text, start, end)]: the messages of one feed, in Telegram HTML. start and end are positions in items (end exclusive)."""
    max_chars = max_chars or alerts.TELEGRAM_MAX_CHARS
    if not items:
        return []
    when = datetime.fromtimestamp(now_ts, digest.IST).strftime("%a %d %b, %H:%M IST")
    has_signal = any(i["kind"] == "signal" for i in items)           # the "levels are indicative" note belongs to readings only

    shaped = {}
    today = datetime.fromtimestamp(now_ts, digest.IST).date()

    def row_of(index):
        if index not in shaped:
            shaped[index] = to_row(items[index], today)
        return shaped[index]

    def body(chunk):
        parts, last, number = [], None, 0              # (text, is one line) so one-line items sit on consecutive lines
        group, used = None, []
        for index in chunk:
            item = items[index]
            link = links[index] if links and index < len(links) else None
            row = row_of(index)
            if row:
                row["url"] = link
                used.append(row)
                key = row["title"]
                if group and group["key"] == key:
                    group["items"].append(row)
                    continue
                if group:
                    parts.append((group_block(group), False))
                section = row["title"] if str(row["title"]).startswith("━") else f"━━ {row['title']} ━━"
                parts.append((section, False))
                group, last, number = {"key": key, "items": [row]}, section, 0
                continue
            if group:
                parts.append((group_block(group), False))
                group = None
            section = _section(item)
            if section != last:
                parts.append((section, False))
                last, number = section, 0
            number += 1
            kind = item["kind"]
            if kind == "table":
                parts.append((table_block(item), False))
            elif kind == "filing":
                parts.append((list_item(number, filing_card(item), stock_tags(item, "#Filing")), False))
            elif kind == "entry":
                parts.append((list_item(number, entry_card(item, link), item.get("tags")), False))
            elif kind == "brief":
                card = digest.brief_card(item, link)
                if re.sub(r"[^a-z0-9]", "", item["name"].lower()) == re.sub(r"[^a-z0-9]", "", label.lower()):
                    card = card.split(chr(10), 1)[1]                   # the header already carries the brief's name
                    parts.append((chr(10).join(NBSP * 3 + line if line.startswith(digest.BULLET) else line for line in card.split(chr(10))), False))
                else:
                    parts.append((list_item(number, card), False))
            else:
                parts.append((line_item(number, item), True))
        if group:
            parts.append((group_block(group), False))
        sections = [p for p, _ in parts if p.startswith("━")]
        if len(sections) == 1 and (sections[0] == digest.BRIEF_TITLE or re.sub(r"[^a-z0-9]", "", sections[0].lower()) == re.sub(r"[^a-z0-9]", "", label.lower())):
            parts = [p for p in parts if p[0] != sections[0]]          # the header already says what the section says
        tail = tail_of(used)
        if tail:
            parts.append((tail, False))
        text = ""
        for position, (part, one_line) in enumerate(parts):
            if position:
                text += chr(10) if one_line and parts[position - 1][1] else digest.NL2
            text += part
        return text

    def build(chunk, number, parts, left_out):
        suffix = f" ({number}/{parts})" if parts > 1 else ""
        head = f"{icon} <b>{esc(label)}</b> · {when}{suffix}"
        tags = " ".join(esc(t) for t in feed_tags)
        text = head + ("\n" + tags if tags else "") + digest.NL2 + body(chunk)
        if number == parts and left_out:
            text += f"{digest.NL2}+{left_out} more. Open the app to see them."
        return text + digest.NL2 + (digest.FOOTER if has_signal else html.escape(alerts.ADVISORY))

    chunks, current = [], []
    for index in range(len(items)):
        trial = current + [index]
        if current and alerts.visible_length(build(trial, max_messages, max_messages, 99999)) > max_chars:     # measured with the longest suffix and the "more" line, so it always fits
            chunks.append(current)
            current = [index]
        else:
            current = trial
    if current:
        chunks.append(current)
    kept = chunks[:max_messages]
    left_out = len(items) - sum(len(c) for c in kept)
    return [(build(chunk, number, len(kept), left_out), chunk[0], chunk[-1] + 1) for number, chunk in enumerate(kept, 1)]
