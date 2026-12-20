"""Unit tests for deduplicated requisition dropdown catalog (titles, items, units)."""
from types import SimpleNamespace

import pytest

from app.requisitions.catalog import (
    DEFAULT_ITEM_OPTIONS,
    DEFAULT_UNIT_OPTIONS,
    build_dropdown_catalog_from_requisitions,
)


def test_dropdown_catalog_deduplicates_items_case_and_whitespace_and_preserves_originals():
    reqs = [
        SimpleNamespace(
            title="Wener Switch Box Batch 2",
            unit="Pcs",
            items=[
                {"name": "  PP Virgin   Materials ", "description": "Latest grade spec", "qty": 50, "unit": "Bags"},
                {"name": "40W LED Batten Carton", "description": "5-ply corrugated", "qty": 500, "unit": "Pcs"},
            ],
        ),
        SimpleNamespace(
            title="wener switch box batch 2",  # duplicate title differing only by case
            unit="Roll",
            items=[
                {"name": "pp virgin materials", "description": "Older spec", "qty": 30, "unit": "bags"},
                {"name": "40W LED Batten Carton", "description": "", "qty": 200, "unit": ""},
                {"name": "Custom Brass Screw", "description": "M4 x 12mm", "qty": 1000, "unit": "Box-100"},
            ],
        ),
    ]

    catalog = build_dropdown_catalog_from_requisitions(reqs)

    # Titles deduplicated
    assert catalog["titles"] == ["Wener Switch Box Batch 2"]

    # Previous items deduplicated, sorted by frequency, keeping most recent non-empty spec/unit
    prev_items = [i for i in catalog["items"] if i["source"] == "previous"]
    assert len(prev_items) == 3
    by_lower = {i["name"].lower(): i for i in prev_items}
    assert by_lower["pp virgin materials"]["count"] == 2
    assert by_lower["pp virgin materials"]["description"] == "Latest grade spec"
    assert by_lower["pp virgin materials"]["unit"] == "Bags"
    assert by_lower["40w led batten carton"]["count"] == 2
    assert by_lower["40w led batten carton"]["description"] == "5-ply corrugated"
    assert by_lower["custom brass screw"]["count"] == 1

    # Original standard options NOT already present in previous_items are preserved
    std_items = [i for i in catalog["items"] if i["source"] == "standard"]
    assert all(i["name"].lower() != "pp virgin materials" for i in std_items)
    assert len(std_items) == len(DEFAULT_ITEM_OPTIONS) - 1

    # Original units + custom historical unit preserved and deduplicated
    units_lower = [u.lower() for u in catalog["units"]]
    for default_u in DEFAULT_UNIT_OPTIONS:
        assert default_u.lower() in units_lower
    assert "box-100" in units_lower
    assert len(units_lower) == len(set(units_lower))
