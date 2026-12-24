from datetime import date
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Name = Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)]
Money = Annotated[Decimal, Field(max_digits=18, decimal_places=4)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SessionIn(Strict):
    key: str = Field(max_length=200)


class PasteIn(Strict):
    text: str = Field(min_length=1, max_length=500_000)
    name: Name = "Pasted text"


class ItemIn(Strict):
    description: Annotated[str, StringConstraints(max_length=1000)] | None = None
    quantity: Money | None = None
    unit_price: Money | None = None
    amount: Money | None = None


class RecordPatch(Strict):
    """Send only what changed. An explicit null clears a field."""

    version: int
    kind: Literal["invoice", "receipt", "credit_note", "other"] | None = None
    invoice_number: Name | None = None
    invoice_date: date | None = None
    supplier_name: Name | None = None
    customer_name: Name | None = None
    subtotal: Money | None = None
    tax: Money | None = None
    discount: Money | None = None
    shipping: Money | None = None
    total: Money | None = None
    currency: (
        Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, pattern=r"^[A-Za-z]{3}$")] | None
    ) = None
    line_items: list[ItemIn] | None = Field(None, max_length=2000)


class ApproveIn(Strict):
    version: int


class DocumentPatch(Strict):
    is_copy: bool


class ReprocessIn(Strict):
    discard_corrections: bool = False


class ReconcileIn(Strict):
    left: list[UUID] = Field(min_length=1, max_length=500)
    right: list[UUID] = Field(min_length=1, max_length=500)
