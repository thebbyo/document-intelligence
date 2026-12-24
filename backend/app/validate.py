"""Checks one record against itself. Checks against other records live in store.py, in SQL."""

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from .config import settings
from .extract.model import MONEY_FIELDS, Extraction
from .extract.numbers import AMBIGUOUS_SIGNS, find_currency

D0 = Decimal(0)
CENT = Decimal("0.02")

NAMES = {
    "invoice_number": "Invoice number",
    "invoice_date": "Invoice date",
    "supplier_name": "Supplier",
    "customer_name": "Customer",
    "subtotal": "Subtotal",
    "tax": "Tax",
    "discount": "Discount",
    "shipping": "Shipping",
    "total": "Total",
    "currency": "Currency",
}
# What each kind of paper is expected to carry. Shops do not print a customer on a till receipt.
REQUIRED = {
    "invoice": {
        "invoice_number": "error",
        "invoice_date": "error",
        "supplier_name": "error",
        "total": "error",
        "customer_name": "warning",
        "currency": "warning",
        "subtotal": "info",
        "tax": "info",
    },
    "receipt": {"total": "error", "supplier_name": "warning", "invoice_date": "warning", "currency": "info"},
    "credit_note": {"invoice_number": "error", "invoice_date": "error", "supplier_name": "error", "total": "error"},
}


@dataclass
class Issue:
    code: str
    severity: str
    message: str
    field: str | None = None
    suggestion: str | None = None


def expected_total(x: Extraction) -> Decimal | None:
    if x.get("subtotal") is None:
        return None
    return x.get("subtotal") + (x.get("tax") or D0) - (x.get("discount") or D0) + (x.get("shipping") or D0)


def tax_included(x: Extraction) -> bool:
    """Prices already contain the tax, so the tax line is information and not an addition."""
    sub, tax, total = x.get("subtotal"), x.get("tax"), x.get("total")
    if not tax or sub is None or total is None:
        return False
    return abs(expected_total(x) - tax - total) <= CENT


def adds_up(x: Extraction) -> bool:
    expected, total = expected_total(x), x.get("total")
    return expected is not None and total is not None and abs(expected - total) <= CENT


def validate(x: Extraction, today: date | None = None) -> list[Issue]:
    if x.kind == "other":
        unknown = Issue("not_an_invoice", "warning", "No invoice or receipt was recognised here. Check the page.")
        return [unknown, *_list(x)]
    issues = [
        *_list(x),
        *_missing(x),
        *_unreadable(x),
        *_amounts(x),
        *_totals(x),
        *_items(x),
        *_dates(x, today or date.today()),
        *_currency(x),
        *_confidence(x),
    ]
    return issues


def _list(x: Extraction):
    if x.unlisted_rows:
        yield Issue(
            "looks_like_a_list",
            "warning",
            f"This sheet has {x.unlisted_rows:,} rows that look like a list, but its headings were not recognised. "
            "Name the columns Invoice number, Date, Supplier and Total, and upload it again.",
        )


def _currency(x: Extraction):
    ev = x.evidence.get("currency")
    hit = find_currency(ev.text) if ev and ev.source != "manual" else None
    if hit and hit[1] in AMBIGUOUS_SIGNS:
        yield Issue(
            "assumed_currency",
            "info",
            f'Only "{hit[1]}" is printed, which several currencies share. {x.get("currency")} is an assumption.',
            "currency",
        )


def _missing(x: Extraction):
    for name, severity in REQUIRED[x.kind].items():
        if x.get(name) is not None or name in x.unreadable:
            continue
        yield Issue("missing_field", severity, f"{NAMES[name]} was not found on the document.", name, _derived(x, name))


def _derived(x: Extraction, name: str) -> str | None:
    """Offers a value that follows from the others. It is shown to a person and never filled in."""
    sub, tax, total = x.get("subtotal"), x.get("tax"), x.get("total")
    extra = (x.get("shipping") or D0) - (x.get("discount") or D0)
    if name == "total" and sub is not None and tax is not None:
        return str(sub + tax + extra)
    if name == "tax" and sub is not None and total is not None and total - sub - extra >= 0:
        return str(total - sub - extra)
    if name == "subtotal" and tax is not None and total is not None:
        return str(total - tax - extra)
    return None


def _unreadable(x: Extraction):
    for name, raw in x.unreadable.items():
        yield Issue(
            "invalid_number",
            "error",
            f'{NAMES[name]} reads "{raw}", which is not a valid number.',
            name,
            _derived(x, name),
        )
    for name, raw in x.rejected.items():
        if x.get(name) is None and name in NAMES:
            yield Issue(
                "ungrounded_value",
                "info",
                f'The AI suggested "{raw[:80]}", but that text is not on the page, so it was not used.',
                name,
            )


def _amounts(x: Extraction):
    credit = x.kind == "credit_note"
    for name in MONEY_FIELDS:
        value = x.get(name)
        if value is not None and value < 0 and not credit:
            yield Issue(
                "negative_amount", "error", f"{NAMES[name]} is negative on a document that is not a credit note.", name
            )
    total = x.get("total")
    if total == 0:
        yield Issue("zero_total", "warning", "Total is zero.", "total")
    base, tax = x.get("subtotal"), x.get("tax")
    if base and tax and base > 0 and tax / base > Decimal("0.4"):
        yield Issue(
            "unusual_tax", "warning", f"Tax is {tax / base:.0%} of the subtotal, which is unusually high.", "tax"
        )


def _totals(x: Extraction):
    expected, total = expected_total(x), x.get("total")
    if expected is None or total is None or abs(expected - total) <= CENT:
        return
    if tax_included(x):
        severity = "info" if x.kind == "receipt" else "warning"
        yield Issue("tax_included", severity, "The total matches only if the subtotal already includes tax.", "total")
        return
    yield Issue(
        "total_mismatch",
        "error",
        f"Subtotal, tax and other charges come to {_fmt(expected)}, but the total is {_fmt(total)}.",
        "total",
        str(expected),
    )


def _items(x: Extraction):
    if not x.items:
        if x.kind == "invoice" and x.get("total") is not None:
            yield Issue("no_line_items", "info", "No line items were found.", "line_items")
        return
    for n, item in enumerate(x.items, 1):
        if None in (item.quantity, item.unit_price, item.amount):
            continue
        product = item.quantity * item.unit_price
        # Printed unit prices are rounded, so the allowance grows with quantity.
        if abs(product - item.amount) > max(CENT, abs(item.quantity) * Decimal("0.006")):
            yield Issue(
                "line_mismatch",
                "warning",
                f"Line {n}: {_fmt(item.quantity)} × {_fmt(item.unit_price)} is {_fmt(product)}, but the line shows {_fmt(item.amount)}.",
                f"line_items.{n}",
                str(product.quantize(Decimal("0.01"))),
            )
    if any(i.amount is None for i in x.items):
        return
    lines = sum(i.amount for i in x.items)
    room = max(CENT, Decimal("0.01") * len(x.items))
    # Line amounts may be net, gross, or net after discount; any of these is consistent.
    targets = [t for t in (x.get("subtotal"), x.get("total"), _net(x)) if t is not None]
    if targets and all(abs(lines - t) > room for t in targets):
        compared = x.get("subtotal") if x.get("subtotal") is not None else x.get("total")
        name = "subtotal" if x.get("subtotal") is not None else "total"
        yield Issue(
            "items_mismatch",
            "warning",
            f"Line items add up to {_fmt(lines)}, but the {name} is {_fmt(compared)}.",
            name,
            str(lines),
        )


def _net(x: Extraction) -> Decimal | None:
    if x.get("total") is None:
        return None
    return x.get("total") - (x.get("tax") or D0) - (x.get("shipping") or D0) + (x.get("discount") or D0)


def _dates(x: Extraction, today: date):
    issued = x.get("invoice_date")
    if issued is None:
        return
    if issued > today + timedelta(days=1):
        yield Issue("future_date", "warning", f"Invoice date {issued.isoformat()} is in the future.", "invoice_date")
    elif issued < today - timedelta(days=365 * 15):
        yield Issue(
            "old_date", "warning", f"Invoice date {issued.isoformat()} is more than 15 years ago.", "invoice_date"
        )
    note = x.evidence["invoice_date"].note if "invoice_date" in x.evidence else None
    if note and x.evidence["invoice_date"].source != "manual":
        raw = x.evidence["invoice_date"].text
        yield Issue(
            "ambiguous_date",
            "warning",
            f'"{raw}" was read as {issued.isoformat()}, but day and month could be swapped.',
            "invoice_date",
        )


def _confidence(x: Extraction):
    for name, ev in x.evidence.items():
        if ev.confidence >= settings().review_below or name == "invoice_date" and ev.note:
            continue  # an ambiguous date has its own, clearer message
        detail = f" {ev.note}." if ev.note else ""
        yield Issue("low_confidence", "warning", f"{NAMES.get(name, name)} was read with low confidence.{detail}", name)


def _fmt(value: Decimal) -> str:
    text = f"{value:,.4f}".rstrip("0").rstrip(".")
    return f"{value:,.2f}" if "." not in text or len(text.split(".")[1]) < 2 else text
