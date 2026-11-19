"""
Unit tests for quotation pricing resolution and fallbacks.
Tests the module-level get_entry_total_price and _safe_float functions in app.quotations.routes_internal.
"""
from unittest.mock import MagicMock
import pytest

from app.quotations.routes_internal import _safe_float, get_entry_total_price


class TestSafeFloat:
    def test_none_and_empty(self):
        assert _safe_float(None) is None
        assert _safe_float("") is None
        assert _safe_float("   ") is None

    def test_valid_numbers(self):
        assert _safe_float(100) == 100.0
        assert _safe_float(123.45) == 123.45
        assert _safe_float("500") == 500.0
        assert _safe_float("1250.75") == 1250.75

    def test_strings_with_commas(self):
        assert _safe_float("1,00,000.00") == 100000.0
        assert _safe_float("2,500") == 2500.0
        assert _safe_float(" 1,234,567.89 ") == 1234567.89

    def test_scientific_notation(self):
        assert _safe_float("3E+4") == 30000.0
        assert _safe_float("3e+04") == 30000.0
        assert _safe_float("1.5e3") == 1500.0

    def test_non_finite_and_invalid(self):
        assert _safe_float("abc") is None
        assert _safe_float("inf") is None
        assert _safe_float("-inf") is None
        assert _safe_float("nan") is None
        assert _safe_float(float("inf")) is None
        assert _safe_float(float("-inf")) is None
        assert _safe_float(float("nan")) is None


class TestGetEntryTotalPrice:
    def test_empty_or_none_entry(self):
        assert get_entry_total_price(None) == float("inf")
        assert get_entry_total_price({}) == float("inf")
        assert get_entry_total_price({"form_data": {}}) == float("inf")
        assert get_entry_total_price({"active": None}) == float("inf")

    def test_explicit_total_keys_in_form_data(self):
        # total_price key
        assert get_entry_total_price({"form_data": {"total_price": 50000.0}}) == 50000.0
        assert get_entry_total_price({"form_data": {"total_price": "50,000.00"}}) == 50000.0

        # grand_total key
        assert get_entry_total_price({"form_data": {"grand_total": 75000.0}}) == 75000.0
        assert get_entry_total_price({"form_data": {"grand_total": "75,000"}}) == 75000.0

        # total key
        assert get_entry_total_price({"form_data": {"total": 80000.0}}) == 80000.0

        # precedence: total_price takes precedence over unit_price / price
        entry = {"form_data": {"total_price": 10000.0, "unit_price": 500.0, "price": 500.0}}
        assert get_entry_total_price(entry, req_qty=5.0) == 10000.0

    def test_seed_data_schema(self):
        # Seed data format: form_data contains unit_price and total_price
        seed_data = {
            "form_data": {
                "unit_price": 120.0,
                "currency": "BDT",
                "total_price": 12000.0,
                "delivery_timeline": "7 days",
            }
        }
        assert get_entry_total_price(seed_data) == 12000.0

    def test_single_item_quotation_calculations(self):
        # unit_price with default req_qty
        assert get_entry_total_price({"form_data": {"unit_price": 250.0}}, req_qty=10.0) == 2500.0

        # unit_price with quoted_quantity in form_data
        assert (
            get_entry_total_price(
                {"form_data": {"unit_price": 250.0, "quoted_quantity": 4.0}},
                req_qty=10.0,
            )
            == 1000.0
        )

        # unit_price with qty in form_data
        assert (
            get_entry_total_price(
                {"form_data": {"unit_price": 150.0, "qty": "3E+4"}},
                req_qty=1.0,
            )
            == 4500000.0
        )

        # fallback key 'price'
        assert get_entry_total_price({"form_data": {"price": 100.0}}, req_qty=5.0) == 500.0

        # fallback key 'rate'
        assert get_entry_total_price({"form_data": {"rate": 200.0}}, req_qty=3.0) == 600.0

    def test_multi_item_quotation_calculations(self):
        # 1. Top-level price is present and positive
        entry_with_top_price = {
            "form_data": {
                "price": 50000.0,
                "items": [
                    {"name": "Item 1", "price": 25000.0, "qty": 1},
                    {"name": "Item 2", "price": 25000.0, "qty": 1},
                ],
            }
        }
        assert get_entry_total_price(entry_with_top_price) == 50000.0

        # 2. Top-level price missing / zero: sums unit_price * qty
        entry_without_top_price = {
            "form_data": {
                "items": [
                    {"name": "Item 1", "unit_price": 100.0, "qty": 2.0},
                    {"name": "Item 2", "price": 50.0, "qty": 4.0},
                ]
            }
        }
        assert get_entry_total_price(entry_without_top_price) == 400.0

        # 3. Items with total_price or total
        entry_with_item_totals = {
            "form_data": {
                "items": [
                    {"name": "Item 1", "total_price": 1500.0},
                    {"name": "Item 2", "total": 2500.0},
                ]
            }
        }
        assert get_entry_total_price(entry_with_item_totals) == 4000.0

        # 4. Items with scientific notation
        entry_scientific = {
            "form_data": {
                "items": [
                    {"name": "Switch Socket", "price": 5.5, "qty": "3E+4"}
                ]
            }
        }
        assert get_entry_total_price(entry_scientific) == 165000.0

        # 5. Items with comma-formatted prices
        entry_commas = {
            "form_data": {
                "items": [
                    {"name": "Cable", "price": "1,200.00", "qty": "10"}
                ]
            }
        }
        assert get_entry_total_price(entry_commas) == 12000.0

    def test_polymorphic_entry_structures(self):
        # RequisitionVendor link structure
        mock_quotation = MagicMock()
        mock_quotation.form_data = {"unit_price": 500.0}
        mock_quotation.quoted_quantity = 2.0

        mock_link = MagicMock()
        mock_link.quotation = mock_quotation

        # Dict with active link
        entry_active = {"active": mock_link, "history": []}
        assert get_entry_total_price(entry_active) == 1000.0

        # Dict with quotation directly
        entry_quote = {"quotation": mock_quotation}
        assert get_entry_total_price(entry_quote) == 1000.0

        # Object with quotation attribute
        assert get_entry_total_price(mock_link) == 1000.0

        # Object with form_data attribute
        assert get_entry_total_price(mock_quotation) == 1000.0

        # Direct dictionary of form_data
        assert get_entry_total_price({"total_price": 35000.0}) == 35000.0

    def test_edge_cases_and_invalid_data(self):
        # Zero or negative prices
        assert get_entry_total_price({"form_data": {"total_price": 0.0}}) == float("inf")
        assert get_entry_total_price({"form_data": {"total_price": -500.0}}) == float("inf")
        assert get_entry_total_price({"form_data": {"unit_price": 0.0}}) == float("inf")

        # Corrupted / invalid prices
        assert get_entry_total_price({"form_data": {"price": "N/A"}}) == float("inf")
        assert get_entry_total_price({"form_data": {"price": "inf"}}) == float("inf")
        assert get_entry_total_price({"form_data": {"price": "nan"}}) == float("inf")
        assert get_entry_total_price({"form_data": {"items": [{"price": "xyz"}]}}) == float("inf")
