"""Numbers, dates and labels: the places where a wrong guess costs money."""

from datetime import date
from decimal import Decimal

import pytest

from app.extract.dates import detect_order, find_date
from app.extract.model import invoice_key, party_key
from app.extract.numbers import detect_decimal, find_currency, parse_amount


@pytest.mark.parametrize(
    "text, decimal, want",
    [
        ("1,234.56", None, "1234.56"),
        ("1.234,56", None, "1234.56"),
        ("$ 1 234,56", ",", "1234.56"),
        ("1'234.50", None, "1234.50"),
        ("1,23,456.00", None, "123456.00"),
        ("60.000", None, "60000"),
        ("60.000", ".", "60.000"),
        ("1,000", ".", "1000"),
        ("(45.00)", None, "-45.00"),
        ("-45.00", None, "-45.00"),
        ("45.00-", None, "-45.00"),
        ("€99", None, "99"),
        ("USD 12.5", None, "12.5"),
        ("0.125", None, "0.125"),
    ],
)
def test_amounts(text, decimal, want):
    assert parse_amount(text, decimal) == Decimal(want)


@pytest.mark.parametrize("text", ["1,2O4.S0", "12.34.56,7", "abc", "", "1,23.4.5", "000123"])
def test_text_that_is_not_a_clean_amount_is_refused(text):
    assert parse_amount(text) is None


def test_decimal_mark_is_decided_by_the_document():
    assert detect_decimal(["1.234,50 and 88,20"]) == ","
    assert detect_decimal(["1,234.50 and 88.20"]) == "."
    assert detect_decimal(["1,000 and 2.000"]) is None


@pytest.mark.parametrize(
    "text, want",
    [
        ("2025-03-04", date(2025, 3, 4)),
        ("4 March 2025", date(2025, 3, 4)),
        ("Mar 4, 2025", date(2025, 3, 4)),
        ("04-Mar-25", date(2025, 3, 4)),
        ("25/12/2024", date(2024, 12, 25)),
        ("12/25/2024", date(2024, 12, 25)),
        ("31.01.2025", date(2025, 1, 31)),
    ],
)
def test_clear_dates(text, want):
    value, _, ambiguous = find_date(text)
    assert (value, ambiguous) == (want, False)


def test_swappable_date_is_reported_as_ambiguous():
    assert find_date("03/04/2025") == (date(2025, 4, 3), "03/04/2025", True)
    assert find_date("03/04/2025", "MDY") == (date(2025, 3, 4), "03/04/2025", False)


def test_another_date_on_the_page_settles_the_order():
    assert detect_order(["issued 03/04/2025, due 03/28/2025"]) == "MDY"
    assert detect_order(["issued 03/04/2025"]) is None


@pytest.mark.parametrize("text", ["31/02/2025", "99/99/2025", "2025-13-40", "no date"])
def test_impossible_dates_are_refused(text):
    assert find_date(text) is None


def test_currency_words_need_a_number_beside_them():
    assert find_currency("TRY OUR NEW MENU 12.00") is None
    assert find_currency("Total USD 12.00")[0] == "USD"
    assert find_currency("Total (GBP) 12.00")[0] == "GBP"
    assert find_currency("$12.00")[2] < 0.7  # a bare dollar sign is not proof of US dollars


def test_keys_ignore_formatting():
    assert invoice_key("INV-0042") == invoice_key("inv 42") == invoice_key("Invoice#0042") == "42"
    assert party_key("Acme, Inc.") == party_key("ACME INC") == "acme"


def test_a_stray_price_does_not_turn_thousands_into_decimals():
    page = ["Nasi 60.000", "Pajak 5.455", "Total 65.455", "v1.50"]
    assert parse_amount("60.000", detect_decimal(page)) == Decimal("60000")
    assert parse_amount("1.234", detect_decimal(["1.234 kg", "12.50", "15.43"])) == Decimal("1.234")
