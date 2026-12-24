"""Layout rules: milliseconds per invoice, free, and every value keeps its place on the page."""

import re
from dataclasses import dataclass
from decimal import Decimal
from itertools import product

from ..ingest.layout import Segment
from . import labels as L
from .dates import detect_order, find_date
from .find import Lines, Money, below, box_of, conf_of, flat, money_in, tidy, words_in
from .model import Evidence, Extraction
from .numbers import detect_decimal, find_currency
from .segment import Bundle
from .tables import close, headings, number_words, read_items

D0 = Decimal(0)


@dataclass(slots=True)
class Candidate:
    value: Decimal
    score: float
    evidence: Evidence


def extract(bundle: Bundle, decimal: str | None = None) -> Extraction:
    lines: Lines = [line for f in bundle.facts for line in f.lines]
    text = "\n".join(flat(line) for line in lines)
    decimal = decimal or detect_decimal([text])
    out = Extraction(page_from=bundle.facts[0].page.no, page_to=bundle.facts[-1].page.no)

    if hit := find_number(lines):
        out.put("invoice_number", *hit)
    _money(out, lines, decimal)
    _currency(out, text)
    _date(out, lines, text)
    _parties(out, lines)
    out.items = read_items(lines, decimal)
    out.kind = _kind(out, text)
    return out


# --- invoice number -------------------------------------------------------


def find_number(lines: Lines) -> tuple[str, Evidence] | None:
    best: tuple[float, str, Evidence] | None = None

    def offer(score: float, seg: Segment, start: int) -> bool:
        nonlocal best
        m = L.NUMBER_VALUE.match(seg.text, start)
        if not m:
            return False
        value = m[1].strip(" .-/_")
        # "INV 001" is one number, "4512 Date" is not.
        if " " in value and not re.fullmatch(r"[A-Z]{1,6} \d[\w\-/]*", value):
            value = value.split(" ")[0]
        if not re.search(r"\d", value) or len(value) > 30 or _is_date(value):
            return False
        words = words_in(seg, m.start(1), m.start(1) + len(value))
        conf = conf_of(words)
        if best is None or score > best[0]:
            best = score, value, Evidence(score * (0.5 + conf / 2), value, seg.page, box_of(words))
        return True

    for i, line in enumerate(lines):
        for j, seg in enumerate(line):
            for m in L.NUMBER.finditer(seg.text):
                label = m.group().lower()
                score = (
                    0.97
                    if re.search(r"invoice|inv|rechnung|fact|credit", label)
                    else 0.85
                    if re.search("receipt|bill", label)
                    else 0.7
                )
                if offer(score, seg, m.end()):
                    continue
                if m.end() < len(seg.text.rstrip(" :#.")):
                    continue
                if j + 1 < len(line) and offer(score - 0.02, line[j + 1], 0):
                    continue
                under = next(below(lines, i, seg, line[j + 1].x0 - 0.005 if j + 1 < len(line) else None, reach=2), None)
                if under:
                    offer(score - 0.05, under, 0)
            if m := re.match(r"(?:tax\s*)?(?:invoice|receipt|credit\s*note)\s+(?=[A-Z]*[-/]?\d)", seg.text, re.I):
                offer(0.72, seg, m.end())
    return best[1:] if best else None


def _is_date(text: str) -> bool:
    hit = find_date(text)
    return bool(hit and len(hit[1]) >= len(text) - 1)


# --- date -----------------------------------------------------------------


def _date(out: Extraction, lines: Lines, text: str) -> None:
    order = detect_order([text])
    # A US dollar invoice is far more likely to be month first; the value is still marked ambiguous.
    default = "MDY" if out.get("currency") == "USD" else "DMY"
    best = None

    def offer(score: float, seg: Segment, start: int) -> None:
        nonlocal best
        part = seg.text[start : start + 40]
        hit = find_date(part, order, default)
        if not hit:
            return
        value, raw, ambiguous = hit
        at = seg.text.index(raw, start)
        words = words_in(seg, at, at + len(raw))
        if best is None or score > best[0]:
            confidence = score * (0.5 + conf_of(words) / 2) * (0.6 if ambiguous else 1)
            note = "Day and month could be swapped" if ambiguous else None
            best = score, value, Evidence(confidence, raw, seg.page, box_of(words), note=note)

    for i, line in enumerate(lines):
        for j, seg in enumerate(line):
            for m in L.DATE.finditer(seg.text):
                context = seg.text[max(0, m.start() - 14) : m.end()]
                if L.NOT_INVOICE_DATE.search(context):
                    continue
                score = 0.97 if len(m.group().split()) > 1 or re.search("issu|rechn", m.group(), re.I) else 0.9
                offer(score, seg, m.end())
                if m.end() >= len(seg.text.rstrip()):
                    if j + 1 < len(line):
                        offer(score - 0.02, line[j + 1], 0)
                    right = line[j + 1].x0 - 0.005 if j + 1 < len(line) else None
                    if under := next(below(lines, i, seg, right, reach=2), None):
                        offer(score - 0.05, under, 0)
            if not L.NOT_INVOICE_DATE.search(flat(line)):
                offer(0.6, seg, 0)
    if best:
        out.put("invoice_date", best[1], best[2])


# --- currency -------------------------------------------------------------


def _currency(out: Extraction, text: str) -> None:
    nearby = " ".join(e.text for k, e in out.evidence.items() if k in ("total", "subtotal", "tax"))
    hit = find_currency(nearby)
    if not hit or hit[2] < 0.9:
        hit = max(filter(None, (hit, find_currency(text))), key=lambda h: h[2], default=None)
    if hit:
        code, raw, confidence = hit
        note = f'"{raw}" is used by more than one currency' if confidence < 0.7 else None
        out.put("currency", code, Evidence(confidence, raw, note=note))


# --- money ----------------------------------------------------------------

_MONEY_LABELS = (
    ("subtotal", L.SUBTOTAL, None),
    ("discount", L.DISCOUNT, None),
    ("tax", L.TAX, L.NOT_TAX),
    ("shipping", L.SHIPPING, None),
    ("total", L.TOTAL, L.NOT_TOTAL),
)


def _label(text: str) -> tuple[str, re.Match] | None:
    for name, pattern, exclude in _MONEY_LABELS:
        m = pattern.match(text)
        if m and not (exclude and exclude.search(text)):
            return name, m
    return None


def _money(out: Extraction, lines: Lines, decimal: str | None) -> None:
    found: dict[str, list[Candidate]] = {name: [] for name, *_ in _MONEY_LABELS}
    count = max(len(lines), 1)
    for i, line in enumerate(lines):
        for j, seg in enumerate(line):
            hit = _label(seg.text)
            if not hit:
                continue
            name, m = hit
            value, unread = _beside(lines, i, j, m.end(), decimal)
            if value is None:
                if unread:
                    out.unreadable.setdefault(name, unread)
                continue
            score = _label_score(name, m.group()) + 0.08 * i / count
            confidence = min(score, 0.88) * (0.5 + value.conf / 2)
            found[name].append(Candidate(value.value, score, Evidence(confidence, value.raw, value.page, value.box)))
    for name, candidate in _summary_table(lines, decimal):
        found[name].append(candidate)
    found["discount"] = [Candidate(abs(c.value), c.score, c.evidence) for c in found["discount"]]
    _add_tax_sum(found["tax"])
    _choose(out, found)
    for name in out.values:
        out.unreadable.pop(name, None)


def _label_score(name: str, label: str) -> float:
    if name != "total":
        return 0.85
    if re.search(r"grand|due|payable|invoice|gross|gesamt|incl", label, re.I):
        return 0.92
    return 0.85 if re.search("total", label, re.I) else 0.6


def _beside(lines: Lines, i: int, j: int, start: int, decimal: str | None) -> tuple[Money | None, str | None]:
    line, seg = lines[i], lines[i][j]
    hits = money_in(seg, decimal, start)
    rest = tidy(seg.text[start:])
    for other in line[j + 1 :]:
        if _label(other.text):
            break
        hits += money_in(other, decimal)
        rest = f"{rest} {other.text}".strip()
    if hits:
        return hits[-1], None
    if not rest:
        for under in below(lines, i, seg, reach=1):
            if not _label(under.text) and (hits := money_in(under, decimal)) and len(under.words) <= 3:
                return hits[-1], None
    # "Total: 1,2O4.S0" holds digits but is not a number; report it, do not repair it.
    looks_numeric = len(rest) <= 20 and re.search(r"\d", rest) and re.search(r"[.,]", rest) and "%" not in rest
    return None, rest if looks_numeric else None


def _summary_table(lines: Lines, decimal: str | None):
    """Totals laid out as columns: a "Net | VAT | Gross" heading with a Total row under it."""
    role_to_field = {"amount": "subtotal", "tax": "tax", "gross": "total"}
    for i, line in enumerate(lines):
        cols = [c for c in headings(line)]
        roles = {c.role for c in cols}
        if (
            len(roles & set(role_to_field)) < 2
            or roles & {"qty", "price", "description"}
            or re.search(r"\d", flat(line))
        ):
            continue
        # "VAT [%]" is a rate; the money column is the last tax heading.
        cols = [c for n, c in enumerate(cols) if c.role != "tax" or not any(d.role == "tax" for d in cols[n + 1 :])]
        rows = [(r, number_words(r, decimal)) for r in lines[i + 1 : i + 9]]
        rows = [(r, hits) for r, hits in rows if len(hits) >= 2]
        if not rows:
            continue
        labelled = next(((r, h) for r, h in rows if re.match(r"\s*total", flat(r), re.I)), None)
        if labelled is None and len(rows) > 1:
            continue
        row, hits = labelled or rows[0]
        text = flat(row)
        sign = next(iter(re.findall(r"[$€£¥₹]|[A-Z]{3}(?=\s?\d)", text)), "")
        used = set()
        for col in cols:
            if col.role not in role_to_field:
                continue
            hit = min(hits, key=lambda h: min(abs(h.mid - col.mid), abs(h.box[2] - col.x1), abs(h.box[0] - col.x0)))
            if id(hit) in used:
                continue
            used.add(id(hit))
            evidence = Evidence(0.88 * (0.5 + hit.conf / 2), f"{sign} {hit.raw}".strip(), hit.page, hit.box)
            yield role_to_field[col.role], Candidate(hit.value, 0.95, evidence)


def _add_tax_sum(taxes: list[Candidate]) -> None:
    """CGST and SGST are printed apart but make up one tax amount."""
    places = {(c.evidence.page, c.evidence.box) for c in taxes}
    if len(places) < 2 or len(taxes) > 6:
        return
    total = sum(c.value for c in taxes)
    first = taxes[0].evidence
    text = " + ".join(c.evidence.text for c in taxes)
    taxes.append(
        Candidate(total, 0.7, Evidence(first.confidence, text, first.page, first.box, note="Sum of the tax lines"))
    )


def _choose(out: Extraction, found: dict[str, list[Candidate]]) -> None:
    """Picks the combination that adds up; with none, the best label wins on its own."""
    top = {k: sorted(v, key=lambda c: -c.score)[:5] for k, v in found.items()}
    best, best_score = None, -1.0
    options = [
        top["subtotal"] or [None],
        (top["tax"] or []) + [None],
        (top["discount"][:2]) + [None],
        (top["shipping"][:2]) + [None],
        top["total"] or [None],
    ]
    for combo in product(*options):
        sub, tax, disc, ship, total = combo
        score = sum(c.score for c in combo if c)
        if sub and total and (tax or disc or ship or sub.value == total.value):
            expected = sub.value + _v(tax) - _v(disc) + _v(ship)
            if close(expected, total.value, Decimal("0.02")):
                score += 3 if total.value else 0
        if score > best_score:
            best, best_score = combo, score
    if best is None:
        return
    balanced = best_score > 3 + sum(c.score for c in best if c) - 0.01
    for name, c in zip(("subtotal", "tax", "discount", "shipping", "total"), best):
        if not c:
            continue
        if balanced:
            # The arithmetic vouches for the digits, so weak OCR on one of them matters less.
            c.evidence.confidence = max(c.evidence.confidence, 0.97 if best[1] else 0.92)
        out.put(name, c.value, c.evidence)


def _v(c: Candidate | None) -> Decimal:
    return c.value if c else D0


# --- parties --------------------------------------------------------------

_WEAK_PARTY = re.compile(
    r"^(?:from|to|attn|m/s|customer|client|buyer|merchant|provider|recipient|vendor|supplier|seller|issuer)$", re.I
)


def _parties(out: Extraction, lines: Lines) -> None:
    customer = _party(lines, L.CUSTOMER)
    supplier = _party(lines, L.SUPPLIER)
    asked = any(L.CUSTOMER.match(s.text) and not _WEAK_PARTY.match(s.text.strip(" :.")) for line in lines for s in line)
    if customer is None and not asked and (ship := _party(lines, L.SHIP_TO)):
        ship[1].confidence *= 0.75
        ship[1].note = "Taken from the delivery address"
        customer = ship
    if supplier is None:
        supplier = _letterhead(lines, customer)
    if customer:
        out.put("customer_name", *customer)
    if supplier:
        out.put("supplier_name", *supplier)


def _party(lines: Lines, label: re.Pattern) -> tuple[str, Evidence] | None:
    for i, line in enumerate(lines):
        for j, seg in enumerate(line):
            m = label.match(seg.text)
            if not m:
                continue
            word, rest = m.group().strip(" .:"), seg.text[m.end() :]
            if _WEAK_PARTY.match(word) and rest and ":" not in m.group():
                continue
            if rest and not m.group().endswith((" ", ":")):
                continue
            if name := _name(seg, m.end()):
                return name
            if rest.strip():
                continue
            nxt = line[j + 1] if j + 1 < len(line) else None
            is_heading = nxt is not None and _any_label(nxt.text)
            if nxt is not None and not is_heading and (name := _name(nxt, 0)) and ":" in m.group():
                return name
            right = nxt.x0 - 0.005 if nxt is not None else 1.0
            for under in below(lines, i, seg, right):
                # The name was left blank when an address or a wide gap comes first.
                if _ADDRESS.match(under.text) and not _COMPANY.search(under.text):
                    break
                if under.y0 - seg.y1 > 4 * (seg.y1 - seg.y0):
                    break
                if name := _name(under, 0):
                    return name
    return None


def _any_label(text: str) -> bool:
    return any(p.match(text) for p in (L.SUPPLIER, L.CUSTOMER, L.SHIP_TO, L.DATE, L.NUMBER))


def _name(seg: Segment, start: int) -> tuple[str, Evidence] | None:
    text = re.sub(r"^\s*(?:name|company)\s*[:.]\s*", "", seg.text[start:], flags=re.I)
    text = re.split(r"\s(?:tax\s*id|vat\s*(?:no|id|reg)|gstin|abn|tel|phone|email|address)\b", text, flags=re.I)[0]
    name = tidy(text)
    if not _plausible_name(name):
        return None
    at = max(seg.text.find(name, start), 0)
    words = words_in(seg, at, at + len(name)) or seg.words
    return name, Evidence(0.92 * (0.4 + 0.6 * conf_of(words)), name, seg.page, box_of(words))


def _plausible_name(name: str) -> bool:
    letters = sum(c.isalpha() for c in name)
    if not 2 <= len(name) <= 90 or letters < max(2, 0.5 * len(name.replace(" ", ""))):
        return False
    return not (L.NOISE_NAME.match(name) or _any_label(name) or _label(name))


_ADDRESS = re.compile(
    r"^\d+[\s,]|\b(?:street|st\.|road|rd\.?|avenue|ave|suite|floor|jalan|jl\.?|blvd|zip|p\.?o\.?\s*box)\b", re.I
)
_COMPANY = re.compile(
    r"\b(?:inc|llc|ltd|limited|gmbh|corp|plc|llp|pvt|sdn|bhd|company|co|group|and sons|trading|services|solutions|store|mart|restaurant|cafe|coffee|bakery)\b\.?",
    re.I,
)


def _letterhead(lines: Lines, customer) -> tuple[str, Evidence] | None:
    """No "seller" label: take the most prominent name at the top of the first page."""
    if not lines:
        return None
    first = lines[0][0].page
    head = [line for line in lines if line[0].page == first][:9]
    heights = sorted(s.y1 - s.y0 for line in lines for s in line)
    typical = heights[len(heights) // 2] or 0.01
    best, best_score = None, 0.0
    for i, line in enumerate(head):
        for seg in line:
            name = tidy(seg.text)
            if not _plausible_name(name) or _ADDRESS.search(name) or len(seg.words) > 9:
                continue
            if customer and name == customer[0]:
                continue
            score = min((seg.y1 - seg.y0) / typical, 3) + 1.0 * bool(_COMPANY.search(name)) - 0.25 * i
            if score > best_score:
                best_score = score
                conf = conf_of(seg.words)
                best = (
                    name,
                    Evidence(
                        (0.75 if _COMPANY.search(name) else 0.65) * (0.4 + 0.6 * conf),
                        name,
                        seg.page,
                        box_of(seg.words),
                        note="Read from the letterhead, not a label",
                    ),
                )
    return best


# --- kind -----------------------------------------------------------------


def _kind(out: Extraction, text: str) -> str:
    head = text[:1500]
    if re.search(r"credit\s*(?:note|memo)", head, re.I):
        return "credit_note"
    if out.get("total") is None and out.get("subtotal") is None and out.get("invoice_number") is None:
        return "other"
    if re.search(r"\binvoice\b|rechnung|facture", text, re.I) and out.get("invoice_number"):
        return "invoice"
    if out.get("customer_name") is None or re.search(r"\breceipt\b", head, re.I):
        return "receipt"
    return "invoice"
