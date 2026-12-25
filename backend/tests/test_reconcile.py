"""Pairing and line comparison, without files or a database."""

import time
from datetime import date
from decimal import Decimal as D

from app.reconcile import compare_lines, reconcile


def invoice(number="1001", supplier="Acme Ltd", total="120.00", items=(), **more):
    base = {"id": "x", "document_id": "y", "filename": "f", "page_from": 1, "customer_name": None, "currency": "GBP"}
    money = {"subtotal": None, "tax": None, "total": D(total)}
    when = {"invoice_date": date(2025, 3, 1)}
    return {**base, **money, **when, "invoice_number": number, "supplier_name": supplier, "items": list(items), **more}


def line(description, quantity="1", unit_price="10.00", amount="10.00"):
    return {
        "description": description,
        "quantity": D(quantity),
        "unit_price": D(unit_price),
        "amount": D(amount),
    }


def counts(left, right):
    summary, rows = reconcile(left, right)
    return (summary["match"], summary["mismatch"], summary["missing_right"], summary["missing_left"]), rows


def test_a_shared_number_does_not_pair_two_suppliers():
    found, _ = counts([invoice()], [invoice(supplier="Borealis Paper", total="75.00")])
    assert found == (0, 0, 1, 1)


def test_one_wrong_field_is_reported_and_does_not_split_the_pair():
    assert counts([invoice()], [invoice(total="75.00")])[0] == (0, 1, 0, 0)
    assert counts([invoice()], [invoice(supplier="Borealis Paper")])[0] == (0, 1, 0, 0)


def test_a_missing_supplier_is_no_reason_to_keep_a_pair_apart():
    assert counts([invoice(supplier=None)], [invoice(total="75.00")])[0] == (0, 1, 0, 0)


def test_the_right_supplier_is_chosen_among_equal_numbers():
    ours = [invoice(), invoice(supplier="Borealis Paper", total="75.00")]
    assert counts(ours, ours[::-1])[0] == (2, 0, 0, 0)


def test_line_order_and_small_reading_errors_do_not_matter():
    a = [line("Safety gloves, nitrile L"), line("Hand sanitiser 5L", "2", "5.00")]
    b = [line("hand sanitlser 5L", "2", "5.00"), line("Safety gloves nitrile L")]
    assert compare_lines(a, b) == []


def test_changed_and_missing_lines():
    a = [line("Paper"), line("Toner", "4", "5.00", "20.00")]
    b = [line("Paper", "2", "5.00"), line("Desk chair", "1", "20.00", "20.00")]
    found = {(d["line"], d["field"], d["left"], d["right"]) for d in compare_lines(a, b)}
    assert found == {
        ("Paper", "quantity", "1", "2"),
        ("Paper", "unit_price", "10.00", "5.00"),
        ("Toner", "line", "20.00", None),
        ("Desk chair", "line", None, "20.00"),
    }


def test_the_same_goods_listed_twice_are_paired_by_their_numbers():
    a = [line("Paper", "1"), line("Paper", "3", "10.00", "30.00")]
    assert compare_lines(a, a[::-1]) == []


def test_lines_on_one_side_only_are_shown_as_not_compared():
    found, rows = counts([invoice(items=[line("Paper")])], [invoice()])
    assert found == (1, 0, 0, 0) and "line_items" in rows[0]["unchecked"] and rows[0]["lines"] == []


def test_long_invoices_are_compared_quickly():
    a = [line(f"Part number {n} in steel", str(n + 1)) for n in range(1500)]
    b = [line(f"Part number {n} in stee1", str(n + 1)) for n in range(1500)]
    start = time.monotonic()
    compare_lines(a, b)
    assert compare_lines(a, a[::-1]) == [] and time.monotonic() - start < 10
