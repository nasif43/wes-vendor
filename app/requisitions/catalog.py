"""Deduplicated dropdown catalog for Requisition creation & editing.

Combines standard/original procurement options with deduplicated historical
requisition titles, line items (name + last spec + last unit), and units.
"""
from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.requisitions.models import Requisition, RequisitionStatus

DEFAULT_UNIT_OPTIONS: list[str] = [
    "Pcs",
    "Bags",
    "KG",
    "Set",
    "Box",
    "Carton",
    "Roll",
    "Pair",
    "Meter",
    "Liter",
    "Sheet",
    "Packet",
    "Ream",
    "Bottle",
    "Unit",
]

# Original baseline items preserved alongside all historical requisition items
DEFAULT_ITEM_OPTIONS: list[dict[str, str]] = [
    {
        "name": "PP Virgin Materials",
        "description": "Virgin Polymer Raw Material",
        "unit": "Bags",
    },
    {
        "name": "ABS Virgin Materials",
        "description": "ABS Virgin Polymer Raw Material",
        "unit": "Bags",
    },
    {
        "name": "Switch / Socket Inner Box (10 Pcs)",
        "description": "300 GSM Swedish Board, 4-Color Print, Glossy Lamination, Die-cutting with Glue Pasting",
        "unit": "Pcs",
    },
    {
        "name": "Switch / Socket Master Carton (100 Pcs)",
        "description": "5-Ply Corrugated, 150 GSM Local Liner + 120 GSM Media Paper",
        "unit": "Pcs",
    },
    {
        "name": "LED Light Single Packet Box",
        "description": "300 GSM Swedish Board, 4-Color Print, UV Lamination, Die-cutting with Glue Pasting",
        "unit": "Pcs",
    },
    {
        "name": "LED Light Master Carton",
        "description": "5-Ply Corrugated, 150 GSM Local Liner + 120 GSM Media Paper",
        "unit": "Pcs",
    },
    {
        "name": "Wener Product Price List",
        "description": "8.5 x 11 Inch, 150 GSM Art Paper, 4-Color Both Side Print",
        "unit": "Pcs",
    },
    {
        "name": "Rawl Plug Poly Bag",
        "description": "PC Material, 4-Color Print",
        "unit": "KG",
    },
]


def _norm_key(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip()).lower()


def _clean_text(text: str | None) -> str:
    return re.sub(r"\s+", " ", (text or "").strip())


def build_dropdown_catalog_from_requisitions(
    requisitions: list[Requisition],
) -> dict:
    """Pure function: deduplicate titles, items, and units from requisition rows."""
    # 1. Deduplicated Titles (newest first, case-insensitive)
    titles: list[str] = []
    seen_titles: set[str] = set()

    # 2. Deduplicated Items keyed by normalized item name
    # Track frequency + most recent non-empty description & unit
    item_map: dict[str, dict] = {}

    # 3. Deduplicated Units (original defaults + any historical units)
    units: list[str] = list(DEFAULT_UNIT_OPTIONS)
    seen_units: set[str] = {_norm_key(u) for u in units}

    for req in requisitions:
        # Titles
        clean_title = _clean_text(getattr(req, "title", None))
        if clean_title and len(clean_title) >= 2:
            t_key = _norm_key(clean_title)
            if t_key not in seen_titles:
                seen_titles.add(t_key)
                titles.append(clean_title)

        # Req-level fallback unit
        req_unit = _clean_text(getattr(req, "unit", None))
        if req_unit:
            u_key = _norm_key(req_unit)
            if u_key not in seen_units:
                seen_units.add(u_key)
                units.append(req_unit)

        # Line items JSON list
        raw_items = getattr(req, "items", None)
        if isinstance(raw_items, list):
            for it in raw_items:
                if not isinstance(it, dict):
                    continue
                name = _clean_text(it.get("name"))
                if not name:
                    continue
                key = _norm_key(name)
                desc = (it.get("description") or "").strip()
                unit = _clean_text(it.get("unit")) or req_unit

                if unit:
                    u_key = _norm_key(unit)
                    if u_key not in seen_units:
                        seen_units.add(u_key)
                        units.append(unit)

                if key not in item_map:
                    item_map[key] = {
                        "name": name,
                        "description": desc,
                        "unit": unit,
                        "count": 1,
                        "source": "previous",
                    }
                else:
                    entry = item_map[key]
                    entry["count"] += 1
                    # Keep most recent non-empty spec/unit (requisitions arrive newest-first)
                    if not entry["description"] and desc:
                        entry["description"] = desc
                    if not entry["unit"] and unit:
                        entry["unit"] = unit

    # Sort previous items by usage frequency desc, then alphabetically
    previous_items = sorted(
        item_map.values(),
        key=lambda x: (-x["count"], x["name"].lower()),
    )

    # Merge original standard options that weren't already in previous_items
    standard_items: list[dict] = []
    for preset in DEFAULT_ITEM_OPTIONS:
        key = _norm_key(preset["name"])
        if key not in item_map:
            standard_items.append({
                "name": preset["name"],
                "description": preset["description"],
                "unit": preset["unit"],
                "count": 0,
                "source": "standard",
            })

    return {
        "titles": titles[:50],
        "items": previous_items + standard_items,
        "previous_count": len(previous_items),
        "units": units,
    }


async def get_requisition_dropdown_catalog(db: AsyncSession) -> dict:
    """Query historical requisitions and return deduplicated dropdown options."""
    result = await db.execute(
        select(Requisition)
        .where(
            Requisition.status.notin_([
                RequisitionStatus.CANCELLED.value,
                RequisitionStatus.REJECTED.value,
            ])
        )
        .order_by(Requisition.created_at.desc())
        .limit(300)
    )
    requisitions = list(result.scalars().all())
    return build_dropdown_catalog_from_requisitions(requisitions)
