"""Spreadsheets that list invoices: headings people really use, and cells that do not fit."""

from decimal import Decimal

import pytest

from app import embed
from app.db import close_pool, tx


def csv_of(*rows: str) -> bytes:
    return "\n".join(rows).encode()


def listed(send, records, *rows, name="list.csv"):
    doc = send({name: csv_of(*rows)})[name]
    assert doc["status"] == "completed", doc["error"]
    return records(doc)


@pytest.mark.parametrize(
    "heading",
    [
        "Invoice No,Vendor,Invoice Date,Amount Due",
        "Supplier Invoice No,Supplier,Invoice Date,Total",
        "Vendor Invoice Number,Vendor Name,Date,Balance Due",
        "Invoice #,Supplier,Invoice Date,Invoice Amount",
        "Inv. No.,Seller,Date,Total Payable",
    ],
)
def test_common_headings_give_one_record_per_row(send, records, heading):
    rows = listed(
        send, records, heading, "A-1,Acme,2025-03-20,100.00", "A-2,Bolt,2025-03-21,200.00", "A-3,Core,2025-03-22,300.00"
    )
    assert [(r["invoice_number"], r["supplier_name"], Decimal(r["total"])) for r in rows] == [
        ("A-1", "Acme", 100),
        ("A-2", "Bolt", 200),
        ("A-3", "Core", 300),
    ]


@pytest.mark.parametrize("code", ["Vendor ID", "Supplier Code", "Vendor No.", "Supplier VAT Number"])
def test_a_code_is_not_a_name(send, records, code):
    rows = listed(
        send, records, f"Invoice No,{code},Vendor Name,Invoice Date,Total", "B-1,V1001,Acme,2025-03-20,100.00"
    )
    assert rows[0]["supplier_name"] == "Acme"
    rows = listed(send, records, f"Invoice No,{code},Invoice Date,Total", "B-2,V1001,2025-03-20,100.00", name="b.csv")
    assert rows[0]["supplier_name"] is None and "missing_field" in [i["code"] for i in rows[0]["issues"]]


def test_the_invoice_total_wins_over_what_is_still_due(send, records):
    rows = listed(send, records, "Invoice No,Supplier,Date,Amount Due,Total", "C-1,Acme,2025-03-20,40.00,100.00")
    assert Decimal(rows[0]["total"]) == 100


def test_one_impossible_cell_costs_one_cell(send, records):
    long_name = "Very long name " * 400
    rows = listed(
        send,
        records,
        "Invoice No,Supplier,Invoice Date,Total",
        "D-1,Acme,2025-03-20,100.00",
        "D-2,Bolt,2025-03-21,1234567890123456",
        f"D-3,{long_name},2025-03-22,300.00",
        "D-4,Nul\x00 Ltd,2025-03-22,400.00",
    )
    assert [r["invoice_number"] for r in rows] == ["D-1", "D-2", "D-3", "D-4"]
    assert rows[0]["status"] == "valid" or not [i for i in rows[0]["issues"] if i["severity"] == "error"]
    assert rows[1]["total"] is None and "invalid_number" in [i["code"] for i in rows[1]["issues"]]
    assert 290 < len(rows[2]["supplier_name"]) <= 300 and rows[2]["status"] == "needs_review"
    assert rows[3]["supplier_name"] == "Nul Ltd"


def test_a_list_that_was_not_understood_says_so(send, records):
    body = [f"{n},Acme,2025-03-20,{n}00.00" for n in range(1, 9)]
    rows = listed(send, records, "Ref,Who,When,Money", *body)
    assert "looks_like_a_list" in [i["code"] for r in rows for i in r["issues"]]


def test_a_large_register_is_saved_quickly_and_its_duplicates_found(send, client, monkeypatch):
    """Also after a large file was deleted, when the database's statistics describe a nearly empty table."""
    monkeypatch.setattr(embed, "embed", lambda texts: [None] * len(texts))
    head = "Invoice No,Supplier,Invoice Date,Total"
    rows = [f"Z-{n},Sup {n % 97},2025-03-{n % 28 + 1:02d},{n}.00" for n in range(1, 5001)]
    old = send({"old.csv": csv_of(head, *rows)})["old.csv"]
    client.delete(f"/api/documents/{old['id']}")
    with tx() as conn:
        conn.execute("ANALYZE records")
        conn.execute("ALTER ROLE CURRENT_USER SET statement_timeout = '20s'")
    close_pool()
    try:
        doc = send({"big.csv": csv_of(head, *rows, "Z-7,Sup 7,2025-03-08,7.00")})["big.csv"]
    finally:
        with tx() as conn:
            conn.execute("ALTER ROLE CURRENT_USER RESET statement_timeout")
        close_pool()
    assert doc["records"] == 5001, doc["error"]
    found = client.get("/api/records", params={"issue": "duplicate_invoice"}).json()
    assert found["total"] == 1 and found["records"][0]["seq"] == 5001
