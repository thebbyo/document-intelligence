"""Line items: tables with headings first, then heading-less receipt rows."""

import re
from dataclasses import dataclass
from decimal import Decimal

from ..ingest.layout import Segment, Word
from . import labels as L
from .dates import find_date
from .find import Lines, Money, box_of, conf_of, flat, tidy
from .model import Item
from .numbers import parse_amount

NUMERIC_ROLES = ("qty", "price", "amount", "gross", "tax", "discount")
_NUMBER_WORD = re.compile(
    r"^[(\-–−]?(?:[$€£¥₹₩₺₫฿₱৳₽₦]|Rp\.?|RM|Rs\.?|US\$)?[-–−]?\d[\d.,']*(?:[€£)%x×-]|/-)?$|^[.,]\d{2}$"
)
_SIGN_WORD = re.compile(r"^(?:[$€£¥₹₩₺₫฿₱৳₽₦]|Rp\.?|RM|Rs\.?|US\$|[A-Z]{3})$")


@dataclass
class Column:
    role: str
    x0: float
    x1: float

    @property
    def mid(self) -> float:
        return (self.x0 + self.x1) / 2


def headings(line: list[Segment]) -> list[Column]:
    """Column headings on a line, longest phrase first so "Net price" is not read as "price"."""
    words = [w for s in line for w in s.words]
    text, spans = "", []
    for w in words:
        spans.append((len(text), len(text) + len(w.text), w))
        text += w.text + " "
    taken = [False] * len(text)
    found: list[Column] = []
    for role, pattern in L.COLUMNS:
        for m in pattern.finditer(text):
            if any(taken[m.start() : m.end()]):
                continue
            inside = [w for a, b, w in spans if a < m.end() and b > m.start()]
            # A phrase must not straddle two columns.
            if not inside or any(q.x0 - p.x1 > 0.04 for p, q in zip(inside, inside[1:])):
                continue
            taken[m.start() : m.end()] = [True] * (m.end() - m.start())
            x0, _, x1, _ = box_of(inside)
            found.append(Column(role, x0, x1))
    found.sort(key=lambda c: c.x0)
    return found


def _is_heading(cols: list[Column], line: list[Segment]) -> bool:
    roles = {c.role for c in cols}
    digits = sum(ch.isdigit() for ch in flat(line))
    return (
        digits <= 2
        and len(roles & {"qty", "price", "amount", "gross", "description"}) >= 2
        and bool(roles & {"price", "amount", "gross"})
    )


def find_heading(lines: Lines) -> tuple[int, list[Column]] | None:
    best = None
    for i, line in enumerate(lines):
        cols = headings(line)
        if not _is_heading(cols, line):
            continue
        roles = {c.role for c in cols}
        score = len(roles) + 2 * ("description" in roles) + ("qty" in roles)
        if best is None or score > best[0]:
            best = score, i, cols
    if not best or best[0] < 4:
        return None
    return best[1], best[2]


def number_words(line: list[Segment], decimal: str | None) -> list[Money]:
    """Numbers on a table row. "1 234,56" is one number only when the space is a thin one."""
    words = [w for s in line for w in s.words]
    hits, i = [], 0
    while i < len(words):
        group: list[Word] = [words[i]]
        if not _NUMBER_WORD.match(words[i].text):
            i += 1
            continue
        while i + 1 < len(words) and _joins(group[-1], words[i + 1]):
            i += 1
            group.append(words[i])
        i += 1
        raw = " ".join(w.text for w in group)
        if raw.endswith("%") or (i < len(words) and words[i].text == "%"):
            continue
        value = parse_amount(raw.rstrip("x×/-") if not raw.startswith("-") else raw, decimal)
        if value is not None:
            hits.append(Money(value, raw, line[0].page, box_of(group), conf_of(group)))
    return hits


def _joins(left: Word, right: Word) -> bool:
    thin = right.x0 - left.x1 < 0.8 * max(left.y1 - left.y0, right.y1 - right.y0)
    return thin and bool(re.fullmatch(r"\D?\d{1,3}", left.text) and re.fullmatch(r"\d{3}(?:[.,]\d{1,2})?", right.text))


def _role_at(cols: list[Column], hit: Money) -> str:
    """Nearest heading, measured edge to edge so wide numbers under short headings still land."""

    def distance(c: Column) -> float:
        gap = max(c.x0 - hit.box[2], hit.box[0] - c.x1, 0.0)
        return gap + 0.2 * min(abs(c.mid - hit.mid), abs(c.x1 - hit.box[2]), abs(c.x0 - hit.box[0]))

    return min(cols, key=distance).role


def read_items(lines: Lines, decimal: str | None) -> list[Item]:
    head = find_heading(lines)
    items: list[Item] = []
    if head:
        start, cols = head
        items = _table_rows(lines, start, cols, decimal)
    if not items:
        items = _plain_rows(lines, decimal)
    return items


def _table_rows(lines: Lines, start: int, cols: list[Column], decimal: str | None) -> list[Item]:
    items: list[Item] = []
    numeric_left = min((c.x0 for c in cols if c.role in NUMERIC_ROLES), default=1.0)
    desc = next((c for c in cols if c.role == "description"), None)
    after_desc = min((c.x0 for c in cols if desc and c.x0 > desc.x0), default=numeric_left)
    pending: list[str] = []
    height = max(lines[start][0].y1 - lines[start][0].y0, 0.005)
    last_y, last_page = lines[start][0].y1, lines[start][0].page
    ended = False
    for line in lines[start + 1 :]:
        text, page = flat(line), line[0].page
        again = headings(line)
        if _is_heading(again, line) and {c.role for c in again} & {"description", "qty"}:
            # The heading repeats on every page of a long table. A totals heading has neither column.
            cols, ended, pending = (again if len(again) >= len(cols) else cols), False, []
            last_y, last_page = line[0].y1, page
            continue
        if ended:
            continue
        # "Size 4Y, 2 pack" inside a description is not a column value.
        hits = [
            h for h in number_words(line, decimal) if not desc or not desc.x0 - 0.02 <= h.box[0] < after_desc - 0.03
        ]
        row = _assign(cols, hits)
        has_amount = row.get("amount") is not None or row.get("gross") is not None
        if L.END_OF_ITEMS.match(text) and (hits or not items or len(text) < 40):
            ended = bool(items)
            continue
        words = [w for s in line for w in s.words if _describes(w, desc, after_desc, numeric_left)]
        about = tidy(" ".join(w.text for w in words))
        if has_amount:
            item = Item(about or None, row.get("qty"), row.get("price"), row.get("amount", row.get("gross")))
            _repair(item, hits)
            if pending and not about:
                item.description = " ".join(pending)
            items.append(item)
            pending = []
        elif about and items and page == last_page and line[0].y0 - last_y < 1.6 * height and not row:
            items[-1].description = tidy(f"{items[-1].description or ''} {about}")
        elif about and not items:
            pending = [about]
        last_y, last_page = line[0].y1, page
    return items


def _describes(w: Word, desc: Column | None, after_desc: float, numeric_left: float) -> bool:
    if desc is None:
        return w.x1 < numeric_left and not _NUMBER_WORD.match(w.text)
    # Descriptions are left aligned: start near the heading, stop before the next column.
    return w.x0 >= desc.x0 - 0.02 and w.x0 < max(after_desc - 0.005, desc.x1)


def _assign(cols: list[Column], hits: list[Money]) -> dict[str, Decimal]:
    row: dict[str, Decimal] = {}
    for hit in hits:
        role = _role_at(cols, hit)
        if role in NUMERIC_ROLES:
            row[role] = hit.value
    return row


def _repair(item: Item, hits: list[Money]) -> None:
    """When the columns do not multiply out, look for three numbers in reading order that do."""
    if item.quantity is not None and item.unit_price is not None and item.amount is not None:
        if close(item.quantity * item.unit_price, item.amount):
            return
    values = [h.value for h in hits]
    for a in range(len(values)):
        for b in range(a + 1, len(values)):
            for t in range(b + 1, len(values)):
                q, p, total = values[a], values[b], values[t]
                if total and q and p and close(q * p, total) and (q, p) != (1, 1):
                    item.quantity, item.unit_price, item.amount = q, p, total
                    return


def close(a: Decimal, b: Decimal, tolerance: Decimal = Decimal("0.015")) -> bool:
    return abs(a - b) <= max(tolerance, abs(b) * Decimal("0.0005"))


_MULTIPLY = re.compile(r"(?:^|\s)(\d{1,4}(?:[.,]\d{1,3})?)\s*(?:x|×|@|pcs)\s*(?:@\s*)?", re.I)
_LEAD_QTY = re.compile(r"^(\d{1,3})(?:\s*[x×]?\s+(?=\D)|(?=[A-Z]{3}))")


def _plain_rows(lines: Lines, decimal: str | None) -> list[Item]:
    """Receipts: a name on the left and a price on the right, sometimes split over two lines."""
    stop = next(
        (i for i, line in enumerate(lines) if L.END_OF_ITEMS.match(flat(line)) and number_words(line, decimal)), None
    )
    if stop is None:
        return []
    items: list[Item] = []
    name: str | None = None
    for line in lines[:stop]:
        text = flat(line)
        hits = number_words(line, decimal)
        right = hits[-1] if hits and hits[-1].box[2] > 0.6 else None
        letters = re.sub(r"[^A-Za-z]", "", _MULTIPLY.sub(" ", text))
        is_meta = (
            L.DATE.match(text)
            or find_date(text)
            or L.NUMBER.search(text)
            or re.search(r"\d{1,2}[:/]\d{2}|\btel\b|\bphone\b|@\w+\.", text, re.I)
        )
        if is_meta:
            name = None
            continue
        if right is None or abs(right.value) < Decimal("0.01"):
            name = tidy(text) if len(letters) >= 3 else None
            continue
        quantity = _LEAD_QTY.match(text) or _MULTIPLY.search(text)
        qty = parse_amount(quantity[1], decimal) if quantity else None
        about = _name_part(line, right, hits)
        if len(re.sub(r"[^A-Za-z]", "", about)) < 2:
            if not name:
                continue
            about = name
        price = hits[-2].value if len(hits) > 1 and qty and close(qty * hits[-2].value, right.value) else None
        if qty and price is None and qty != 1 and hits[0].value == qty and len(hits) == 2:
            price = None
        items.append(Item(about, qty, price, right.value))
        name = None
    return items


def _name_part(line: list[Segment], right: Money, hits: list[Money]) -> str:
    cut = min((h.box[0] for h in hits[-2:] if h.box[0] > 0.35), default=right.box[0])
    words = [w.text for s in line for w in s.words if w.x1 <= cut + 0.002 and not _SIGN_WORD.match(w.text)]
    return tidy(_LEAD_QTY.sub("", " ".join(words)))
