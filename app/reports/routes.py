"""Dynamic, filterable Procurement Reports & Analytics routes (HTML A4 view + CSV export)."""
from __future__ import annotations

import csv
import io
import logging
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, StreamingResponse
from sqlalchemy import select as sa_select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.auth.models import UserProfile
from app.categories.models import Category
from app.database import get_db
from app.decisions.models import Decision
from app.dependencies import get_current_user
from app.requisitions.models import ReceivedItem, Requisition, RequisitionStatus, RequisitionVendor
from app.vendors.models import Vendor

logger = logging.getLogger(__name__)
router = APIRouter()

DHAKA_TZ = ZoneInfo("Asia/Dhaka")

CANONICAL_STATUS_LABELS: dict[str, str] = {
    "draft": "Draft",
    "new": "RFQ / Tender",
    "in_progress": "Quotation / In Review",
    "negotiating": "Negotiating (v2)",
    "awarded": "Awarded",
    "work_order_issued": "WO Issued",
    "receiving": "Receiving",
    "closed": "Closed",
    "cancelled": "Cancelled",
}


def _canonical_status(raw_status) -> str:
    val = raw_status.value if hasattr(raw_status, "value") else str(raw_status or "draft")
    val = val.lower().replace("-", "_")
    if val == "submitted":
        return "awarded"
    if val == "received":
        return "receiving"
    if val == "rejected":
        return "cancelled"
    return val if val in CANONICAL_STATUS_LABELS else "draft"


def _parse_iso_date(raw: str | None) -> date | None:
    if not raw:
        return None
    try:
        return date.fromisoformat(raw.strip())
    except ValueError:
        return None


def _to_dhaka_date(dt: datetime | None) -> date | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(DHAKA_TZ).date()


def _extract_awarded_value(req: Requisition, decision: Decision | None) -> float | None:
    if not decision or not decision.winning_vendor_id:
        return None
    winning_links = [
        vl for vl in (req.vendor_links or [])
        if vl.vendor_id == decision.winning_vendor_id and vl.quotation is not None
    ]
    if not winning_links:
        return None
    winning_links.sort(key=lambda x: (x.negotiation_version or 1, x.created_at or datetime.min.replace(tzinfo=UTC)))
    q = winning_links[-1].quotation
    if not q or not q.form_data:
        return None
    fd = q.form_data
    raw_price = fd.get("price")
    if raw_price is not None:
        try:
            return float(raw_price)
        except (TypeError, ValueError):
            pass
    items = fd.get("items") or []
    total = 0.0
    for it in items:
        try:
            total += float(it.get("qty", 0) or 0) * float(it.get("price", 0) or 0)
        except (TypeError, ValueError):
            pass
    return total if total > 0 else None


async def _build_report_context(
    db: AsyncSession,
    user: UserProfile,
    *,
    date_mode: str = "range",
    date_on: str = "",
    date_from: str = "",
    date_to: str = "",
    date_field: str = "created",
    status_filter: str = "all",
    payment_filter: str = "all",
    vendor_id: str = "",
    category_id: str = "",
    creator_id: str = "",
    search: str = "",
    view: str = "register",
    sort: str = "date_desc",
) -> dict:
    can_see_prices = not getattr(user, "is_procurement_blind", False) and getattr(user, "can_see_quotes", True)

    # Load requisitions with relationships in batched queries
    req_stmt = (
        sa_select(Requisition)
        .options(
            selectinload(Requisition.creator),
            selectinload(Requisition.vendor_links).selectinload(RequisitionVendor.vendor).selectinload(Vendor.categories),
            selectinload(Requisition.vendor_links).selectinload(RequisitionVendor.quotations),
        )
        .order_by(Requisition.created_at.desc())
    )
    if not user.can_see_all_requisitions:
        req_stmt = req_stmt.where(Requisition.created_by == user.id)

    req_res = await db.execute(req_stmt)
    all_reqs = list(req_res.scalars().all())
    req_ids = [r.id for r in all_reqs]

    decisions_map: dict[str, Decision] = {}
    received_map: dict[str, list[ReceivedItem]] = {}
    if req_ids:
        dec_res = await db.execute(
            sa_select(Decision)
            .options(selectinload(Decision.winning_vendor).selectinload(Vendor.categories))
            .where(Decision.requisition_id.in_(req_ids))
        )
        for d in dec_res.scalars().all():
            decisions_map[d.requisition_id] = d

        rec_res = await db.execute(
            sa_select(ReceivedItem).where(ReceivedItem.requisition_id.in_(req_ids))
        )
        for ri in rec_res.scalars().all():
            received_map.setdefault(ri.requisition_id, []).append(ri)

    # Filter dropdown option lists
    vendors_res = await db.execute(
        sa_select(Vendor).where(Vendor.is_active == True, Vendor.is_temporary == False).order_by(Vendor.company_name)  # noqa: E712
    )
    all_vendors = list(vendors_res.scalars().all())

    cats_res = await db.execute(sa_select(Category).order_by(Category.name))
    all_categories = list(cats_res.scalars().all())

    users_res = await db.execute(sa_select(UserProfile).where(UserProfile.is_active == True).order_by(UserProfile.full_name))  # noqa: E712
    all_creators = list(users_res.scalars().all())

    # Resolve calendar boundaries
    parsed_on = _parse_iso_date(date_on) if date_mode == "single" else None
    parsed_from = parsed_on if parsed_on else _parse_iso_date(date_from)
    parsed_to = parsed_on if parsed_on else _parse_iso_date(date_to)
    if parsed_from and parsed_to and parsed_from > parsed_to:
        parsed_from, parsed_to = parsed_to, parsed_from

    search_q = (search or "").strip().lower()
    norm_status_filter = (status_filter or "all").strip().lower()
    norm_payment_filter = (payment_filter or "all").strip().lower()

    rows: list[dict] = []
    for req in all_reqs:
        canon_status = _canonical_status(req.status)
        decision = decisions_map.get(req.id)
        winning_vendor = decision.winning_vendor if decision else None

        # Date filter
        target_dt = req.qc_done_at if date_field == "qc_done" else req.created_at
        target_date = _to_dhaka_date(target_dt)
        if parsed_from or parsed_to:
            if target_date is None:
                continue
            if parsed_from and target_date < parsed_from:
                continue
            if parsed_to and target_date > parsed_to:
                continue

        # Status filter
        if norm_status_filter != "all":
            if norm_status_filter == "active":
                if canon_status in ("closed", "cancelled"):
                    continue
            elif canon_status != norm_status_filter:
                continue

        # Payment filter
        pay_status = (req.payment_status or "pending").lower()
        if norm_payment_filter != "all" and pay_status != norm_payment_filter:
            continue

        # Vendor filter (matches winning vendor or invited vendor)
        if vendor_id:
            invited_vids = {vl.vendor_id for vl in (req.vendor_links or [])}
            win_vid = winning_vendor.id if winning_vendor else None
            if vendor_id != win_vid and vendor_id not in invited_vids:
                continue

        # Category filter (matches any category on winning or invited vendors)
        if category_id:
            cat_ids: set[str] = set()
            if winning_vendor and getattr(winning_vendor, "categories", None):
                cat_ids.update(c.id for c in winning_vendor.categories)
            for vl in (req.vendor_links or []):
                if vl.vendor and getattr(vl.vendor, "categories", None):
                    cat_ids.update(c.id for c in vl.vendor.categories)
            if category_id not in cat_ids:
                continue

        # Creator filter
        if creator_id and req.created_by != creator_id:
            continue

        # Text search
        if search_q:
            haystack = " ".join([
                req.title or "",
                req.reference_code or "",
                req.invoice_number or "",
                winning_vendor.company_name if winning_vendor else "",
                req.creator.full_name if req.creator else "",
            ]).lower()
            if search_q not in haystack:
                continue

        # Lead time days
        duration_days: float | None = None
        if req.qc_done_at:
            start_ref = (decision.approved_at if decision and decision.approved_at else None) or req.created_at
            if start_ref:
                s_dt = start_ref if start_ref.tzinfo else start_ref.replace(tzinfo=UTC)
                e_dt = req.qc_done_at if req.qc_done_at.tzinfo else req.qc_done_at.replace(tzinfo=UTC)
                diff = (e_dt - s_dt).total_seconds() / 86400.0
                if diff >= 0:
                    duration_days = round(diff, 1)

        # QC breakdown
        rec_items = received_map.get(req.id, [])
        accepted_qty = sum(float(i.received_qty or 0) for i in rec_items)
        rejected_qty = sum(float(i.rejected_qty or 0) for i in rec_items)
        qc_total = accepted_qty + rejected_qty
        qc_pass_rate = round((accepted_qty / qc_total) * 100.0, 1) if qc_total > 0 else (100.0 if req.qc_done else None)

        # Awarded value (hidden for blind procurement)
        awarded_value = _extract_awarded_value(req, decision) if can_see_prices else None

        rows.append({
            "requisition": req,
            "decision": decision,
            "winning_vendor": winning_vendor,
            "canonical_status": canon_status,
            "status_label": CANONICAL_STATUS_LABELS.get(canon_status, canon_status.title()),
            "duration_days": duration_days,
            "awarded_value": awarded_value,
            "accepted_qty": accepted_qty,
            "rejected_qty": rejected_qty,
            "qc_pass_rate": qc_pass_rate,
            "quote_count": sum(1 for vl in (req.vendor_links or []) if vl.status == "submitted" or vl.quotation),
            "invited_count": len(req.vendor_links or []),
        })

    # Sorting
    def _dt_key(r: dict):
        d = r["requisition"].qc_done_at if date_field == "qc_done" else r["requisition"].created_at
        if d is None:
            return datetime.min.replace(tzinfo=UTC)
        return d if d.tzinfo else d.replace(tzinfo=UTC)

    if sort == "date_asc":
        rows.sort(key=_dt_key)
    elif sort == "value_desc":
        rows.sort(key=lambda r: (r["awarded_value"] is not None, r["awarded_value"] or 0.0), reverse=True)
    elif sort == "value_asc":
        rows.sort(key=lambda r: (r["awarded_value"] is None, r["awarded_value"] or 0.0))
    elif sort == "lead_asc":
        rows.sort(key=lambda r: (r["duration_days"] is None, r["duration_days"] or 0.0))
    elif sort == "lead_desc":
        rows.sort(key=lambda r: (r["duration_days"] is not None, r["duration_days"] or 0.0), reverse=True)
    else:
        rows.sort(key=_dt_key, reverse=True)

    # Dynamic Summary KPIs
    lead_vals = [r["duration_days"] for r in rows if r["duration_days"] is not None]
    qc_rates = [r["qc_pass_rate"] for r in rows if r["qc_pass_rate"] is not None]
    total_val = sum(r["awarded_value"] or 0.0 for r in rows) if can_see_prices else None
    paid_val = sum(
        (r["awarded_value"] or 0.0) for r in rows if (r["requisition"].payment_status or "").lower() == "paid"
    ) if can_see_prices else None
    pending_val = ((total_val or 0.0) - (paid_val or 0.0)) if can_see_prices else None

    kpis = {
        "total_count": len(rows),
        "closed_count": sum(1 for r in rows if r["canonical_status"] == "closed"),
        "active_count": sum(1 for r in rows if r["canonical_status"] not in ("closed", "cancelled")),
        "cancelled_count": sum(1 for r in rows if r["canonical_status"] == "cancelled"),
        "paid_count": sum(1 for r in rows if (r["requisition"].payment_status or "").lower() == "paid"),
        "pending_count": sum(1 for r in rows if (r["requisition"].payment_status or "pending").lower() != "paid"),
        "total_value": total_val,
        "paid_value": paid_val,
        "pending_value": pending_val,
        "avg_lead_days": round(sum(lead_vals) / len(lead_vals), 1) if lead_vals else None,
        "avg_qc_pass_rate": round(sum(qc_rates) / len(qc_rates), 1) if qc_rates else None,
    }

    # Supplier Spend & Performance Aggregation
    sup_map: dict[str, dict] = {}
    for r in rows:
        wv = r["winning_vendor"]
        if not wv:
            continue
        entry = sup_map.setdefault(wv.id, {
            "vendor_id": wv.id,
            "company_name": wv.company_name,
            "order_count": 0,
            "total_value": 0.0,
            "lead_days": [],
            "paid_count": 0,
        })
        entry["order_count"] += 1
        if can_see_prices and r["awarded_value"]:
            entry["total_value"] += r["awarded_value"]
        if r["duration_days"] is not None:
            entry["lead_days"].append(r["duration_days"])
        if (r["requisition"].payment_status or "").lower() == "paid":
            entry["paid_count"] += 1

    supplier_breakdown = []
    max_sup_metric = max(
        ((e["total_value"] if (can_see_prices and total_val and total_val > 0) else e["order_count"]) for e in sup_map.values()),
        default=1,
    )
    for e in sup_map.values():
        avg_ld = round(sum(e["lead_days"]) / len(e["lead_days"]), 1) if e["lead_days"] else None
        metric = e["total_value"] if (can_see_prices and total_val and total_val > 0) else e["order_count"]
        supplier_breakdown.append({
            "vendor_id": e["vendor_id"],
            "company_name": e["company_name"],
            "order_count": e["order_count"],
            "total_value": e["total_value"] if can_see_prices else None,
            "avg_lead_days": avg_ld,
            "paid_count": e["paid_count"],
            "bar_pct": round((metric / max_sup_metric) * 100.0, 1) if max_sup_metric else 0,
            "share_pct": round((e["total_value"] / total_val) * 100.0, 1) if (can_see_prices and total_val) else None,
        })
    supplier_breakdown.sort(
        key=lambda x: (x["total_value"] or 0.0, x["order_count"]),
        reverse=True,
    )

    # Status Pipeline Breakdown
    status_counts: dict[str, dict] = {
        key: {"key": key, "label": label, "count": 0, "value": 0.0}
        for key, label in CANONICAL_STATUS_LABELS.items()
    }
    for r in rows:
        bucket = status_counts.get(r["canonical_status"])
        if bucket:
            bucket["count"] += 1
            if can_see_prices and r["awarded_value"]:
                bucket["value"] += r["awarded_value"]
    max_st = max((b["count"] for b in status_counts.values()), default=1) or 1
    status_breakdown = []
    for b in status_counts.values():
        status_breakdown.append({
            **b,
            "bar_pct": round((b["count"] / max_st) * 100.0, 1),
            "share_pct": round((b["count"] / len(rows)) * 100.0, 1) if rows else 0.0,
        })

    # Period Label for A4 Print Header
    if parsed_on:
        period_label = f"Date: {parsed_on.strftime('%b %d, %Y')}"
    elif parsed_from and parsed_to:
        period_label = f"{parsed_from.strftime('%b %d, %Y')} – {parsed_to.strftime('%b %d, %Y')}"
    elif parsed_from:
        period_label = f"From {parsed_from.strftime('%b %d, %Y')}"
    elif parsed_to:
        period_label = f"Through {parsed_to.strftime('%b %d, %Y')}"
    else:
        period_label = "All Dates"

    today_dhaka = datetime.now(DHAKA_TZ).date()

    return {
        "report_data": rows,
        "kpis": kpis,
        "supplier_breakdown": supplier_breakdown,
        "status_breakdown": status_breakdown,
        "can_see_prices": can_see_prices,
        "all_vendors": all_vendors,
        "all_categories": all_categories,
        "all_creators": all_creators,
        "status_options": list(CANONICAL_STATUS_LABELS.items()),
        "period_label": period_label,
        "generated_at": datetime.now(DHAKA_TZ).strftime("%b %d, %Y · %I:%M %p BST"),
        "today_iso": today_dhaka.isoformat(),
        "presets": {
            "today": (today_dhaka.isoformat(), today_dhaka.isoformat()),
            "last_7": ((today_dhaka - timedelta(days=6)).isoformat(), today_dhaka.isoformat()),
            "last_30": ((today_dhaka - timedelta(days=29)).isoformat(), today_dhaka.isoformat()),
            "this_month": (today_dhaka.replace(day=1).isoformat(), today_dhaka.isoformat()),
            "this_quarter": (
                date(today_dhaka.year, ((today_dhaka.month - 1) // 3) * 3 + 1, 1).isoformat(),
                today_dhaka.isoformat(),
            ),
            "this_year": (date(today_dhaka.year, 1, 1).isoformat(), today_dhaka.isoformat()),
        },
        "filters": {
            "date_mode": date_mode if date_mode in ("range", "single") else "range",
            "date_on": parsed_on.isoformat() if parsed_on else "",
            "date_from": parsed_from.isoformat() if (parsed_from and date_mode != "single") else "",
            "date_to": parsed_to.isoformat() if (parsed_to and date_mode != "single") else "",
            "date_field": date_field if date_field in ("created", "qc_done") else "created",
            "status": norm_status_filter,
            "payment": norm_payment_filter,
            "vendor_id": vendor_id,
            "category_id": category_id,
            "creator_id": creator_id,
            "search": search,
            "view": view if view in ("register", "suppliers", "pipeline", "lead_time") else "register",
            "sort": sort,
        },
    }


@router.get("/", response_class=HTMLResponse)
@router.get("", response_class=HTMLResponse, include_in_schema=False)
async def list_reports(
    request: Request,
    date_mode: str = "range",
    date_on: str = "",
    date_from: str = "",
    date_to: str = "",
    date_field: str = "created",
    status: str = "all",
    payment: str = "all",
    vendor_id: str = "",
    category_id: str = "",
    creator_id: str = "",
    search: str = "",
    view: str = "register",
    sort: str = "date_desc",
    user: UserProfile = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        ctx = await _build_report_context(
            db,
            user,
            date_mode=date_mode,
            date_on=date_on,
            date_from=date_from,
            date_to=date_to,
            date_field=date_field,
            status_filter=status,
            payment_filter=payment,
            vendor_id=vendor_id,
            category_id=category_id,
            creator_id=creator_id,
            search=search,
            view=view,
            sort=sort,
        )
    except Exception:
        logger.exception("Error loading dynamic reports")
        ctx = {
            "report_data": [],
            "kpis": {"total_count": 0, "closed_count": 0, "active_count": 0, "cancelled_count": 0, "paid_count": 0, "pending_count": 0, "total_value": None, "paid_value": None, "pending_value": None, "avg_lead_days": None, "avg_qc_pass_rate": None},
            "supplier_breakdown": [],
            "status_breakdown": [],
            "can_see_prices": False,
            "all_vendors": [],
            "all_categories": [],
            "all_creators": [],
            "status_options": list(CANONICAL_STATUS_LABELS.items()),
            "period_label": "All Dates",
            "generated_at": "",
            "today_iso": date.today().isoformat(),
            "presets": {},
            "filters": {"date_mode": "range", "date_on": "", "date_from": "", "date_to": "", "date_field": "created", "status": "all", "payment": "all", "vendor_id": "", "category_id": "", "creator_id": "", "search": "", "view": "register", "sort": "date_desc"},
        }

    from app.main import templates
    return templates.TemplateResponse(request, "reports/list.html", {"user": user, **ctx})


@router.get("/export.csv")
async def export_reports_csv(
    date_mode: str = "range",
    date_on: str = "",
    date_from: str = "",
    date_to: str = "",
    date_field: str = "created",
    status: str = "all",
    payment: str = "all",
    vendor_id: str = "",
    category_id: str = "",
    creator_id: str = "",
    search: str = "",
    sort: str = "date_desc",
    user: UserProfile = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Export the exact filtered report dataset as CSV (respecting blind-pricing rules)."""
    ctx = await _build_report_context(
        db,
        user,
        date_mode=date_mode,
        date_on=date_on,
        date_from=date_from,
        date_to=date_to,
        date_field=date_field,
        status_filter=status,
        payment_filter=payment,
        vendor_id=vendor_id,
        category_id=category_id,
        creator_id=creator_id,
        search=search,
        sort=sort,
    )

    buf = io.StringIO()
    writer = csv.writer(buf)
    headers = [
        "Reference",
        "Title",
        "Status",
        "Created Date (BST)",
        "QC Completed Date (BST)",
        "Awarded Supplier",
        "Officer",
        "Challan / Invoice No",
        "Lead Time (Days)",
        "QC Pass Rate (%)",
        "Payment Status",
    ]
    if ctx["can_see_prices"]:
        headers.append("Awarded Value (BDT)")
    writer.writerow(headers)

    for item in ctx["report_data"]:
        req = item["requisition"]
        wv = item["winning_vendor"]
        row = [
            req.reference_code,
            req.title,
            item["status_label"],
            _to_dhaka_date(req.created_at).isoformat() if req.created_at else "",
            _to_dhaka_date(req.qc_done_at).isoformat() if req.qc_done_at else "",
            wv.company_name if wv else "",
            req.creator.full_name if req.creator else "",
            req.invoice_number or "",
            item["duration_days"] if item["duration_days"] is not None else "",
            item["qc_pass_rate"] if item["qc_pass_rate"] is not None else "",
            req.payment_status or "pending",
        ]
        if ctx["can_see_prices"]:
            row.append(f"{item['awarded_value']:.2f}" if item["awarded_value"] is not None else "")
        writer.writerow(row)

    buf.seek(0)
    filename = f"wener_procurement_report_{ctx['today_iso']}.csv"
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
