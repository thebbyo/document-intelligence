"""Spreadsheets that list many invoices: one per row, or one per group of line rows."""

import re
from decimal import Decimal

from ..ingest.layout import Page, words_from_grid
from .dates import detect_order, find_date
from .model import MONEY_FIELDS, Evidence, Extraction, Item, invoice_key
from .numbers import CURRENCY_CODES, detect_decimal, find_currency, parse_amount

I = re.IGNORECASE
_PARTY = r"(?:supplier|vendor|seller|merchant|payee|customer|client|buyer)"
_CODE = r"(?:id|code|no|num|number|nr|ref|reference|#|account|acct|(?:vat|tax|gst|abn|ein)\b.*|address|e-?mail|phone|city|country)"
# Checked in order. Names on the right of _FALLBACK are used only when nothing better is in the sheet.
_HEADINGS = [
    ("amount_due", re.compile(r"^(?:total|amount|balance|net)\W*(?:due|payable|outstanding|owed|owing)\b", I)),
    ("ignored", re.compile(rf"^{_PARTY}\W*{_CODE}\W*$", I)),
    ("item_code", re.compile(r"^(?:item|product|part|sku|article)\W*(?:id|code|no|num|number|nr|ref|#)?\W*$", I)),
    ("ignored", re.compile(r"due|paid|payment|status|ship(?:ped)?\b|deliver|order", I)),
    (
        "invoice_number",
        re.compile(
            rf"^(?:{_PARTY}(?:'?s)?\s*)?(?:tax\s*)?(?:invoice|inv|bill|document|doc|receipt|voucher)\W*(?:no|num|number|nr|id|ref|#|reference)?\W*$",
            I,
        ),
    ),
    (
        "invoice_date",
        re.compile(r"^(?:invoice|inv|bill|document|doc|issue|posting|receipt)?\W*date\W*(?:of issue|issued)?$", I),
    ),
    ("supplier_name", re.compile(r"supplier|vendor|seller|merchant|^from$|payee|issued by", I)),
    ("customer_name", re.compile(r"customer|client|buyer|bill(?:ed)?\s*to|sold\s*to|^to$", I)),
    ("currency", re.compile(r"currency|^ccy$|^curr\.?$", I)),
    ("quantity", re.compile(r"^(?:qty|quantity|units|hours)\W*$", I)),
    ("unit_price", re.compile(r"^(?:unit\s*(?:price|cost|rate)|price|rate)\b", I)),
    (
        "amount",
        re.compile(
            r"^(?:line\s*(?:total|amount|value)|ext(?:ended)?\s*(?:price|amount)|item\s*(?:total|amount))\W*$", I
        ),
    ),
    ("description", re.compile(r"description|^item|product|particulars|details|^service", I)),
    ("subtotal", re.compile(r"sub[\s_-]*total|^net\b|taxable|before\s*tax|excl", I)),
    (
        "tax",
        re.compile(
            r"^(?:total\s*)?(?:tax|vat|gst|sales\s*tax)(?:\s*(?:amount|amt|total|value))?\W*(?:\([a-z]{3}\))?$", I
        ),
    ),
    ("discount", re.compile(r"discount", I)),
    ("shipping", re.compile(r"shipping|freight|carriage", I)),
    ("total", re.compile(r"total|gross|^amount|^value$|^(?:invoice|inv|bill)\W*(?:amount|amt|value)", I)),
]
_FALLBACK = {"amount_due": "total", "item_code": "description"}
_ITEM_ROLES = {"quantity", "unit_price", "amount", "description"}
FOOTER = re.compile(r"^(?:grand\s*)?(?:total|sum|subtotal)s?\b", I)


def to_text(rows: list[list[str]]) -> str:
    return "\n".join("\t".join(r) for r in rows)


def to_rows(text: str) -> list[list[str]]:
    return [line.split("\t") for line in text.split("\n")]


def find_header(rows: list[list[str]]) -> tuple[int, dict[str, int]] | None:
    """The first row that names an invoice column plus at least two more fields."""
    for r, row in enumerate(rows[:20]):
        cols: dict[str, int] = {}
        for c, cell in enumerate(row):
            name = _role(cell)
            if name and name not in cols:
                cols[name] = c
        cols.pop("ignored", None)
        for spare, name in _FALLBACK.items():
            if spare in cols:
                cols.setdefault(name, cols[spare])
                del cols[spare]
        fields = set(cols)
        if "invoice_number" in fields and len(fields) >= 3 and fields & {"total", "subtotal", "amount"}:
            # An invoice form can say "Invoice No | Date | Total" once; a register fills the rows below.
            below = [r2 for r2 in rows[r + 1 : r + 6] if _cell(r2, cols["invoice_number"])]
            if below and any(re.search(r"\d", _cell(b, cols["invoice_number"])) for b in below):
                return r, cols
    return None


def _role(cell: str) -> str | None:
    text = re.sub(r"[_\s]+", " ", cell).strip()
    if not text or len(text) > 40 or re.search(r"\d{2}", text):
        return None
    return next((name for name, pattern in _HEADINGS if pattern.search(text)), None)


def _cell(row: list[str], c: int | None) -> str:
    return row[c].strip() if c is not None and c < len(row) else ""


def extract_register(page: Page, rows: list[list[str]], typed: bool) -> list[Extraction] | None:
    header = find_header(rows)
    if not header:
        return None
    top, cols = header
    body = [(n, r) for n, r in enumerate(rows[top + 1 :], top + 1) if any(r)]
    money_cols = [cols[k] for k in (*MONEY_FIELDS, "amount", "unit_price") if k in cols]
    decimal = "." if typed else detect_decimal(_cell(r, c) for _, r in body[:2000] for c in money_cols)
    order = detect_order(_cell(r, cols.get("invoice_date")) for _, r in body)
    per_line = bool(cols.keys() & {"amount", "quantity"}) and "description" in cols

    records: list[Extraction] = []
    current: Extraction | None = None
    width, height = max(len(r) for r in rows), len(rows)
    for n, row in body:
        number = _cell(row, cols["invoice_number"])
        if FOOTER.match(number) or not number and FOOTER.match(next(filter(None, row), "")):
            continue
        same = (
            current is not None
            and per_line
            and (not number or invoice_key(number) == invoice_key(current.get("invoice_number")))
        )
        if not same:
            current = _read_row(page, row, n, cols, decimal, order, width, height)
            records.append(current)
        if per_line and current is not None:
            money = [parse_amount(_cell(row, cols.get(k)), decimal) for k in ("quantity", "unit_price", "amount")]
            if any(v is not None for v in money):
                current.items.append(Item(_cell(row, cols.get("description")) or None, *money))
    return records


def _read_row(page: Page, row, n, cols, decimal, order, width, height) -> Extraction:
    out = Extraction(page_from=page.no, page_to=page.no, extractor="sheet")
    for name, c in cols.items():
        raw = _cell(row, c)
        if not raw or name in _ITEM_ROLES:
            continue
        box = (c / width, n / height, (c + 1) / width, (n + 1) / height)
        value, confidence, note = raw, 0.99, None
        if name in MONEY_FIELDS:
            value = parse_amount(raw, decimal)
            if isinstance(value, Decimal) and "currency" not in cols and (hit := find_currency(raw)):
                out.put("currency", hit[0], Evidence(hit[2], raw, page.no, box, "sheet"))
        elif name == "invoice_date":
            hit = find_date(raw, order)
            value = hit[0] if hit else None
            if hit and hit[2]:
                confidence, note = 0.6, "Day and month could be swapped"
        elif name == "currency":
            code = raw.upper()
            hit = find_currency(f"{raw} 1")
            value = code if code in CURRENCY_CODES else hit[0] if hit else None
        if value is None:
            out.unreadable[name] = raw
            continue
        out.put(name, value, Evidence(confidence, raw, page.no, box, "sheet", note))
    return out


def unlisted_rows(rows: list[list[str]], items: int) -> int:
    """How many rows look like entries of a list, when far fewer of them were read as line items."""
    entries = [r for r in rows if sum(bool(c) for c in r) >= 3 and any(re.search(r"\d", c) for c in r)]
    return len(entries) if len(entries) >= 5 and items < len(entries) / 2 else 0


def as_form(page: Page, rows: list[list[str]]) -> Page:
    """A sheet drawn like an invoice goes through the same layout rules as a PDF."""
    words, width, height = words_from_grid(rows)
    return Page(page.no, page.method, width, height, words, page.text, page.label)
