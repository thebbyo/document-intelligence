"""What extraction produces, whichever extractor ran."""

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

MONEY_FIELDS = ("subtotal", "tax", "discount", "shipping", "total")
TEXT_FIELDS = ("invoice_number", "supplier_name", "customer_name", "currency")
MAX_TEXT = 300
FIELDS = ("invoice_number", "invoice_date", "supplier_name", "customer_name", "currency", *MONEY_FIELDS)


@dataclass
class Evidence:
    """Where a value came from. `text` is verbatim, so a reviewer can compare it with the page."""

    confidence: float
    text: str = ""
    page: int | None = None
    box: tuple[float, float, float, float] | None = None
    source: str = "rules"
    note: str | None = None

    def dump(self) -> dict:
        out = {
            "confidence": round(self.confidence, 2),
            "text": self.text[:300],
            "page": self.page,
            "source": self.source,
            "box": [round(v, 4) for v in self.box] if self.box else None,
        }
        if self.note:
            out["note"] = self.note
        return out


@dataclass
class Item:
    description: str | None = None
    quantity: Decimal | None = None
    unit_price: Decimal | None = None
    amount: Decimal | None = None


@dataclass
class Extraction:
    kind: str = "invoice"
    page_from: int = 1
    page_to: int = 1
    values: dict[str, str | date | Decimal] = field(default_factory=dict)
    evidence: dict[str, Evidence] = field(default_factory=dict)
    items: list[Item] = field(default_factory=list)
    extractor: str = "rules"
    # Text that sat beside a money label but was not a number: field -> raw text.
    unreadable: dict[str, str] = field(default_factory=dict)
    # Values an AI model returned that could not be found on the page: field -> raw text.
    rejected: dict[str, str] = field(default_factory=dict)
    # Tokens an AI model charged for, so that what it costs can be measured.
    usage: dict[str, int] = field(default_factory=dict)
    # Rows of a sheet that look like a list of invoices but have headings the rules do not know.
    unlisted_rows: int = 0

    def get(self, name: str):
        return self.values.get(name)

    def put(self, name: str, value, evidence: Evidence) -> None:
        if value is None or value == "":
            return
        if isinstance(value, str) and len(value) > MAX_TEXT:
            value, evidence.confidence = value[:MAX_TEXT].rstrip(), min(evidence.confidence, 0.5)
            evidence.note = f"Shortened to {MAX_TEXT} characters"
        self.values[name] = value
        self.evidence[name] = evidence

    def drop(self, name: str) -> None:
        self.values.pop(name, None)
        self.evidence.pop(name, None)


def invoice_key(number: str | None) -> str | None:
    """INV-0042, inv 42 and Inv#0042 are the same invoice to a person."""
    if not number:
        return None
    key = re.sub(r"[^A-Z0-9]", "", number.upper())
    key = re.sub(r"^(INVOICE|INV|NO)(?=\d)", "", key)
    return re.sub(r"^0+(?=\d)", "", key) or None


_LEGAL = re.compile(
    r"\b(incorporated|inc|llc|ltd|limited|gmbh|corp|corporation|co|company|plc|llp|pvt|private|sa|srl|bv|ag|pte|sdn|bhd)\b"
)


def party_key(name: str | None) -> str | None:
    if not name:
        return None
    plain = re.sub(r"[^\w\s]", " ", name.lower())
    return " ".join(_LEGAL.sub(" ", plain).split()) or " ".join(plain.split()) or None
