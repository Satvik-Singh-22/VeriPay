"""T1.6: normalisation of numbers, dates, currency, units and names."""

from __future__ import annotations

import pytest

from app.normalisation.currency import normalise_currency
from app.normalisation.dates import normalise_date, parse_date
from app.normalisation.invoice_number import invoice_number_key
from app.normalisation.names import normalise_vendor_name, vendor_name_key
from app.normalisation.numbers import parse_decimal, parse_int, parse_percentage
from app.normalisation.tax import detect_tax_inclusive
from app.normalisation.units import normalise_unit


def test_indian_grouping_is_parsed() -> None:
    assert str(parse_decimal("1,00,000")) == "100000"
    assert str(parse_decimal("₹1,00,000.00")) == "100000.00"
    assert str(parse_decimal("Rs. 1,000")) == "1000"


def test_null_is_not_zero_and_zero_is_zero() -> None:
    assert parse_decimal(None) is None
    assert parse_decimal("") is None
    assert parse_decimal("N/A") is None
    assert parse_decimal("0") == 0
    assert parse_decimal("0.00") == 0


def test_int_and_percentage_parsing() -> None:
    assert parse_int("10") == 10
    assert parse_int("10.5") is None
    assert parse_percentage("18%") == 18
    assert parse_percentage("18.0 %") == 18


def test_missing_placeholders_never_become_zero() -> None:
    assert parse_decimal("-") is None
    assert parse_decimal("--") is None
    assert parse_decimal("not applicable") is None


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("15/11/2026", "2026-11-15"),
        ("2026-11-15", "2026-11-15"),
        ("15 Nov 2026", "2026-11-15"),
        ("15th Nov 2026", "2026-11-15"),
        ("01/02/27", "2027-02-01"),
    ],
)
def test_dates_are_parsed_day_first(value: str, expected: str) -> None:
    assert normalise_date(value).isoformat() == expected


def test_unparseable_dates_are_missing() -> None:
    assert parse_date("garbage") is None
    assert normalise_date("") is None


def test_currency_symbols_and_codes_map_to_iso() -> None:
    assert normalise_currency("₹1,00,000") == "INR"
    assert normalise_currency("Rs. 100") == "INR"
    assert normalise_currency("INR") == "INR"
    assert normalise_currency("USD") == "USD"
    assert normalise_currency("XYZ") is None


def test_units_are_canonicalised() -> None:
    assert normalise_unit("nos") == "NOS"
    assert normalise_unit("pcs") == "PCS"
    assert normalise_unit("box") == "BOX"
    assert normalise_unit(None) is None


def test_vendor_names_are_cleaned_and_keyed() -> None:
    assert normalise_vendor_name("Acme & Sons Pvt Ltd") == "ACME AND SONS PVT LTD"
    assert (
        vendor_name_key("ABC Supplies Pvt Ltd")
        == vendor_name_key("ABC Supplies Private Limited")
    )
    assert normalise_vendor_name(None) is None


def test_invoice_number_keys_are_normalised() -> None:
    assert invoice_number_key("INV-1042") == "INV1042"
    assert invoice_number_key("inv 1042") == "INV1042"
    assert invoice_number_key("INV-0123") == "INV123"


def test_tax_inclusive_detection() -> None:
    assert detect_tax_inclusive("Price inclusive of taxes") is True
    assert detect_tax_inclusive("Price exclusive of taxes") is False
    assert detect_tax_inclusive("No mention here") is None
