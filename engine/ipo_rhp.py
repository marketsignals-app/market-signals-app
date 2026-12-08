"""Facts from an IPO's abridged prospectus (SEBI-filed RHP or draft RHP summary).

Reads the "Summary of Restated Financial Information" and key-indicator tables out of the document text and
returns revenue, EBITDA, profit, net worth, borrowings and ratios in Rs crore, per financial year.

The layouts differ between companies (units, 3-5 columns, stub periods, wrapped labels, footnote marks), so the
reader is strict: a figure is kept only when its row has exactly as many values as the table header has periods,
is the same wherever the document repeats it, and passes a plausibility check. Anything else is dropped and noted
in `issues`; it never guesses.

Pure text in, dict out. Only `extract_text` needs the optional `pypdf` package.
"""
import re

MONEY = ("revenue", "revenue_alt", "total_income", "ebitda", "pat", "networth", "borrowings")
RATIO = ("eps", "nav", "ronw")
TO_CRORE = {"million": 0.1, "lakh": 0.01, "crore": 1.0}

_NUM = re.compile(r"^\(?-?\d[\d,]*(?:\.\d+)?%?\)?%?[*#^]*$")
_NONE = re.compile(r"^(?:NA|N\.A\.?|n/a|-|–|—)\d{0,2}[*#^]*$", re.I)
_FOOTNOTE = re.compile(r"^\(\d{1,2}\)$")
_UNIT = re.compile(r"(?:₹|rs\.?|inr)\s*(?:in\s+)?(million|lakh|crore)s?|in\s+(?:₹|rs\.?|inr)\s*(million|lakh|crore)s?", re.I)
_MONTHS = {m: i + 1 for i, m in enumerate(
    "january february march april may june july august september october november december".split())}
_PERIOD = re.compile(
    r"(january|february|march|april|may|june|july|august|september|october|november|december)\s*(\d{1,2}),?\s*(20\d\d)[*^#]*"
    r"((?:\s+20\d\d\b[*^#]*)*)"
    r"|(?:fiscal|financial)(?:\s+year)?(?:\s+ended)?\s*(20\d\d)((?:[\s,/]+20\d\d)*)", re.I)

# normalised label -> metric; labels are lower-cased with footnote marks and unit notes removed
_ALIASES = (
    ("revenue", re.compile(r"^(?:total )?revenue from operations?(?: \(excluding .*\))?$")),
    ("revenue_alt", re.compile(r"^revenue$")),
    ("total_income", re.compile(r"^total income$")),
    ("ebitda", re.compile(r"^ebi[td]{1,2}a$")),
    ("pat", re.compile(r"^(?:restated )?pat(?: \(profit after tax\))?$"
                       r"|^(?:restated )?(?:net )?(?:profit|\(?loss\)?|profit ?/ ?\(?loss\)?)"
                       r"(?: after tax(?: for the (?:period|year)(?: ?/ ?(?:period|year))?)?"
                       r"| (?:after tax )?for the (?:period|year)(?: ?/ ?(?:period|year))?(?: after tax)?)"
                       r"(?: as restated)?(?: \(pat\))?$")),
    ("networth", re.compile(r"^net ?worth(?:,? as restated)?$")),
    ("borrowings", re.compile(r"^total borrowings(?: and lease liabilities)?$")),
    ("eps", re.compile(r"^basic (?:eps|earnings per (?:equity )?share)(?: \(basic\))?$")),
    ("nav", re.compile(r"^net asset value per (?:equity )?share$")),
    ("ronw", re.compile(r"^(?:return on net ?worth|ronw|roe|return on equity)$")),
)


def _value(token):
    """One table cell -> float, or None for a blank / NA mark."""
    if _NONE.match(token):
        return None
    text = token.strip("*#^%")
    negative = text.startswith("(") or text.startswith("-")
    number = float(text.strip("()%-").replace(",", "").rstrip("%)"))
    return -number if negative else number


def _is_cell(token):
    return bool(_NUM.match(token) or _NONE.match(token))


def _split_row(line):
    """Text line -> (label, [cell tokens]) taking the longest run of cell-like tokens at the end."""
    tokens = line.split()
    cut = len(tokens)
    while cut > 0 and _is_cell(tokens[cut - 1]):
        cut -= 1
    return " ".join(tokens[:cut]), tokens[cut:]


def _clean_label(label):
    unit = None
    found = _UNIT.search(label)
    if found:
        unit = (found.group(1) or found.group(2)).lower()
    text = label.lower()
    text = re.sub(r"\(\s*(?:in|₹|rs|inr|%)[^)]*\)\s*\d{0,2}", " ", text)
    text = re.sub(r"\(\s*\d{1,2}\s*\)", " ", text)
    text = re.sub(r"[*^#]|₹\s*(?:in\s+)?(?:million|lakh|crore)s?|\(inr [a-z]+\)", " ", text)
    text = re.sub(r"\s+", " ", text).strip(" ,.:;")
    return text.replace(" ,", ","), unit


def _metric(label):
    text, unit = _clean_label(label)
    for name, pattern in _ALIASES:
        if pattern.match(text):
            return name, unit
    return None, unit


def _period_keys(zone):
    found = []
    for match in _PERIOD.finditer(zone):
        if match.group(1):
            month, year = _MONTHS[match.group(1).lower()], int(match.group(3))
            found.append(f"FY{year}" if month == 3 else f"{year}-{month:02d}")
            found.extend(f"FY{y}" for y in re.findall(r"20\d\d", match.group(4) or ""))
        else:
            years = [int(match.group(5))] + [int(y) for y in re.findall(r"20\d\d", match.group(6) or "")]
            found.extend(f"FY{y}" for y in years)
    return found


def _periods(lines, index, count):
    """Period keys of the header above row `index`: the last `count` named after the table's own header line."""
    window = lines[max(0, index - 60):index]
    start = 0
    for at, line in enumerate(window):
        if re.match(r"(?:particulars|metric)\b", line, re.I):
            start = at
    for zone in (window[start:], window):
        found = _period_keys(" ".join(zone))
        keys = found[-count:] if len(found) >= count else None
        if keys and len(set(keys)) == len(keys):
            return keys
    return None


def _unit_before(lines, index):
    for back in range(index, max(-1, index - 80), -1):
        found = _UNIT.search(lines[back])
        if found:
            return (found.group(1) or found.group(2)).lower()
    return None


def _rows(text):
    """Yield (line index, label, values) for every table-like row; wrapped labels are joined from the lines above."""
    lines = [l.strip() for l in text.split("\n")]
    pending = []
    for index, line in enumerate(lines):
        if not line or line.startswith("<<<PAGE"):
            pending = []
            continue
        label, cells = _split_row(line)
        if len(cells) >= 3:
            candidates = [label] + [" ".join(pending[-k:] + [label]).strip() for k in (1, 2, 3)]
            for candidate in candidates:
                if candidate and _metric(candidate)[0]:
                    label = candidate
                    break
            yield index, label, cells
            pending = []
        else:
            pending = (pending + [line[:100]])[-4:]
    return


def _collect(text):
    """Every recognised row as (metric, {period: value in final unit}); repeats of a metric are kept apart."""
    lines = [l.strip() for l in text.split("\n")]
    found = {}
    issues = []
    for index, label, cells in _rows(text):
        metric, inline_unit = _metric(label)
        if not metric:
            continue
        if "pro forma" in " ".join(lines[max(0, index - 12):index]).lower():
            continue
        cells = list(cells)
        keys = None
        for drop in ((1, 0) if _FOOTNOTE.match(cells[0]) else (0, 1)):
            width = len(cells) - drop
            if drop and not (_FOOTNOTE.match(cells[0]) or re.fullmatch(r"\d{1,2}", cells[0])):
                continue
            keys = _periods(lines, index, width) if width >= 3 else None
            if keys:
                cells = cells[drop:]
                break
        if not keys:
            issues.append(f"{metric}: columns not matched to the header")
            continue
        try:
            values = [_value(c) for c in cells]
        except ValueError:
            issues.append(f"{metric}: unreadable value")
            continue
        scale = 1.0
        if metric in MONEY:
            unit = inline_unit or _unit_before(lines, index)
            if unit not in TO_CRORE:
                issues.append(f"{metric}: unit not found")
                continue
            scale = TO_CRORE[unit]
        found.setdefault(metric, []).append({k: (None if v is None else v * scale) for k, v in zip(keys, values)})
    return found, issues


def _merge(metric, copies, issues):
    """One value per period; a period whose copies disagree is dropped."""
    merged = {}
    for copy in copies:
        for period, value in copy.items():
            merged.setdefault(period, []).append(value)
    out = {}
    for period, values in merged.items():
        real = [v for v in values if v is not None]
        if not real:
            continue
        if max(real) - min(real) > 0.006 * max(abs(v) for v in real) + 0.002:
            issues.append(f"{metric} {period}: copies disagree")
            continue
        out[period] = real[0]
    return out


def _plausible(period, row, issues):
    revenue, pat, ebitda = row.get("revenue"), row.get("pat"), row.get("ebitda")
    if revenue is not None and revenue <= 0:
        issues.append(f"{period}: revenue not positive")
        row.pop("revenue")
        revenue = None
    if revenue and ebitda is not None and not -3 * revenue <= ebitda <= revenue * 1.0001:
        issues.append(f"{period}: EBITDA outside revenue")
        row.pop("ebitda")
    if revenue and pat is not None and not -3 * revenue <= pat <= revenue:
        issues.append(f"{period}: profit outside revenue")
        row.pop("pat")
    if row.get("borrowings") is not None and row["borrowings"] < 0:
        row.pop("borrowings")


def _derive(fy):
    years = sorted(fy)
    if not years:
        return {}
    last = fy[years[-1]]
    before = fy.get(years[-2], {}) if len(years) > 1 else {}
    out = {}
    if last.get("revenue") and before.get("revenue"):
        out["revenue_growth_pct"] = round((last["revenue"] / before["revenue"] - 1) * 100, 1)
    if last.get("pat") is not None and before.get("pat") and before["pat"] > 0:
        out["profit_growth_pct"] = round((last["pat"] / before["pat"] - 1) * 100, 1)
    if last.get("revenue") and last.get("pat") is not None:
        out["profit_margin_pct"] = round(last["pat"] / last["revenue"] * 100, 1)
    if last.get("revenue") and last.get("ebitda") is not None:
        out["ebitda_margin_pct"] = round(last["ebitda"] / last["revenue"] * 100, 1)
    if last.get("borrowings") is not None and last.get("networth") and last["networth"] > 0:
        out["debt_to_networth"] = round(last["borrowings"] / last["networth"], 2)
    return out


def parse(text):
    """Document text -> {"ok", "fy": {year: metrics}, "stub": {period: metrics}, "latest_fy", "derived", "issues"}."""
    found, issues = _collect(text)
    table = {}
    for metric, copies in found.items():
        for period, value in _merge(metric, copies, issues).items():
            table.setdefault(period, {})[metric] = round(value, 4) if metric in MONEY else value
    for period, row in table.items():
        alt = row.pop("revenue_alt", None)
        if alt is not None and "revenue" not in row:
            row["revenue"] = alt
        _plausible(period, row, issues)
    fy = {p[2:]: r for p, r in table.items() if p.startswith("FY") and r}
    stub = {p: r for p, r in table.items() if not p.startswith("FY") and r}
    latest = max(fy) if fy else None
    ok = bool(latest and "revenue" in fy[latest] and "pat" in fy[latest])
    return {"ok": ok, "latest_fy": latest, "fy": fy, "stub": stub, "derived": _derive(fy), "issues": sorted(set(issues))}


def extract_text(path):
    """PDF file -> text with page markers. Needs the optional `pypdf` package (the scheduled job installs it)."""
    from pypdf import PdfReader
    pages = PdfReader(path).pages
    return "\n".join(f"<<<PAGE {i + 1}>>>\n{page.extract_text() or ''}" for i, page in enumerate(pages))
