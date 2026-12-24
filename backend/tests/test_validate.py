"""One test per rule, in both directions: it fires on the fault and stays quiet without it."""

from datetime import date, timedelta
from decimal import Decimal as D

import pytest

from app.extract.model import Evidence, Extraction, Item
from app.validate import validate

TODAY = date(2025, 6, 30)
GOOD = {
    "invoice_number": "A-1",
    "invoice_date": date(2025, 6, 1),
    "supplier_name": "Acme",
    "customer_name": "Beta",
    "currency": "GBP",
    "subtotal": D("100.00"),
    "tax": D("20.00"),
    "total": D("120.00"),
}


def make(kind="invoice", items=None, confidence=0.95, **changes) -> Extraction:
    x = Extraction(kind=kind)
    for name, value in {**GOOD, **changes}.items():
        x.put(name, value, Evidence(confidence))
    x.items = items if items is not None else [Item("Widget", D(2), D("50.00"), D("100.00"))]
    return x


def codes(x) -> dict[str, str]:
    return {i.code: i.severity for i in validate(x, TODAY)}


def test_a_consistent_invoice_has_no_issues():
    assert codes(make()) == {}


@pytest.mark.parametrize(
    "name, severity",
    [
        ("invoice_number", "error"),
        ("invoice_date", "error"),
        ("supplier_name", "error"),
        ("total", "error"),
        ("customer_name", "warning"),
        ("currency", "warning"),
        ("tax", "info"),
    ],
)
def test_missing_field(name, severity):
    found = [i for i in validate(make(**{name: None}), TODAY) if i.code == "missing_field"]
    assert [(i.field, i.severity) for i in found] == [(name, severity)]


def test_missing_total_comes_with_a_suggestion_but_is_not_filled_in():
    x = make(total=None)
    assert next(i for i in validate(x, TODAY) if i.field == "total").suggestion == "120.00"
    assert x.get("total") is None


def test_receipts_do_not_need_a_number_or_customer():
    assert codes(make("receipt", invoice_number=None, customer_name=None)) == {}


def test_total_mismatch():
    issue = next(i for i in validate(make(total=D("130.00")), TODAY) if i.code == "total_mismatch")
    assert (
        issue.severity == "error"
        and "120.00" in issue.message
        and "130.00" in issue.message
        and issue.suggestion == "120.00"
    )
    assert "total_mismatch" not in codes(make(total=D("120.01")))  # rounding


def test_discount_and_shipping_are_part_of_the_sum():
    assert codes(make(discount=D("10.00"), shipping=D("5.00"), total=D("115.00"))) == {}


def test_tax_left_out_of_an_invoice_total_needs_a_look():
    assert codes(make(total=D("100.00")))["tax_included"] == "warning"
    assert codes(make("receipt", total=D("100.00")))["tax_included"] == "info"


def test_line_items_against_themselves_and_the_subtotal():
    assert "line_mismatch" in codes(make(items=[Item("Widget", D(3), D("50.00"), D("100.00"))]))
    assert "items_mismatch" in codes(make(items=[Item("Widget", D(1), D("50.00"), D("50.00"))]))
    gross = [Item("Widget", D(2), D("60.00"), D("120.00"))]
    assert "items_mismatch" not in codes(make(items=gross))  # lines that include tax are consistent with the total


def test_unreadable_and_negative_amounts():
    x = make(total=None)
    x.unreadable["total"] = "1,2O4.S0"
    assert codes(x) == {"invalid_number": "error"}
    assert "negative_amount" in codes(make(total=D("-120.00")))
    credit = make("credit_note", subtotal=D("-100.00"), tax=D("-20.00"), total=D("-120.00"), items=[])
    assert "negative_amount" not in codes(credit)


@pytest.mark.parametrize("when, code", [(TODAY + timedelta(days=40), "future_date"), (date(2001, 1, 1), "old_date")])
def test_dates_out_of_range(when, code):
    assert code in codes(make(invoice_date=when))


def test_swappable_date_is_flagged_until_a_person_confirms_it():
    x = make()
    x.evidence["invoice_date"].note = "Day and month could be swapped"
    assert "ambiguous_date" in codes(x)
    x.evidence["invoice_date"].source = "manual"
    assert "ambiguous_date" not in codes(x)


def test_low_confidence_and_unusual_tax():
    assert "low_confidence" in codes(make(confidence=0.4))
    assert "unusual_tax" in codes(make(tax=D("60.00"), total=D("160.00")))
