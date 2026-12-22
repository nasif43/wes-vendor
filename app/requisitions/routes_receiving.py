"""
Requisition receiving, QC, and invoice generation routes.

Handles:
- Receive form (GET/POST) — chronological partial shipment batches with distinct
  received, pending, and rejected quantities per line item
- Accepted Challan PDF generation (full-bleed letterhead, cumulative totals)
- QC completion and cumulative SupplierRating calculation
"""
import html as _html
import logging
import uuid
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import UserProfile
from app.database import get_db
from app.dependencies import get_current_user
from app.requisitions.models import ReceivedItem, Requisition, RequisitionStatus, RequisitionVendor
from app.utils.number_formatting import (
    amount_to_words_bangla,
    format_indian_number,
    format_quantity,
)

logger = logging.getLogger(__name__)
router = APIRouter()


async def _load_base_items(db: AsyncSession, req: Requisition) -> list[dict]:
    """Load ordered line items from the winning quotation (fallback to requisition items)."""
    from app.decisions.models import Decision

    items: list[dict] = []
    dec_res = await db.execute(select(Decision).where(Decision.requisition_id == req.id))
    dec = dec_res.scalar_one_or_none()

    if dec:
        wv_res = await db.execute(
            select(RequisitionVendor)
            .where(
                RequisitionVendor.requisition_id == req.id,
                RequisitionVendor.vendor_id == dec.winning_vendor_id,
            )
            .order_by(RequisitionVendor.created_at.desc())
        )
        winning_link = wv_res.scalars().first()
        if winning_link and winning_link.quotation and winning_link.quotation.form_data:
            fd = winning_link.quotation.form_data
            if fd.get("items"):
                for item in fd["items"]:
                    items.append({
                        "name": item.get("name", "Item"),
                        "description": item.get("description", ""),
                        "ordered_qty": float(item.get("qty") or 0),
                        "unit_price": float(item.get("price") or 0),
                    })

    if not items and req.items:
        for item in req.items:
            items.append({
                "name": item.get("name", "Item"),
                "description": item.get("description", ""),
                "ordered_qty": float(item.get("qty") or 0),
                "unit_price": 0.0,
            })

    return items


def _aggregate_cumulative_lines(all_ri_rows: list[ReceivedItem]) -> tuple[list[dict], float, float, float, float]:
    """Aggregate ReceivedItem rows across all batches into cumulative Challan line items."""
    cumulative_by_idx: dict[int, dict] = {}
    for r in all_ri_rows:
        idx = int(r.item_index or 0)
        entry = cumulative_by_idx.setdefault(idx, {
            "name": r.item_name,
            "ordered_qty": float(r.ordered_qty or 0),
            "received_qty": 0.0,
            "rejected_qty": 0.0,
            "unit_price": float(r.unit_price or 0),
            "reasons": [],
        })
        if float(r.ordered_qty or 0) > entry["ordered_qty"]:
            entry["ordered_qty"] = float(r.ordered_qty or 0)
        if float(r.unit_price or 0) > 0:
            entry["unit_price"] = float(r.unit_price or 0)
        entry["received_qty"] += float(r.received_qty or 0)
        entry["rejected_qty"] += float(r.rejected_qty or 0)
        if r.rejection_reason:
            entry["reasons"].append(f"B{int(r.batch_number or 1)}: {r.rejection_reason}")

    line_items: list[dict] = []
    grand_total = 0.0
    total_received = 0.0
    total_rejected = 0.0
    total_pending = 0.0
    for idx in sorted(cumulative_by_idx.keys()):
        e = cumulative_by_idx[idx]
        pending_cum = max(0.0, e["ordered_qty"] - e["received_qty"] - e["rejected_qty"])
        line_total = e["received_qty"] * e["unit_price"]
        grand_total += line_total
        total_received += e["received_qty"]
        total_rejected += e["rejected_qty"]
        total_pending += pending_cum
        line_items.append({
            "name": e["name"],
            "ordered_qty": e["ordered_qty"],
            "received_qty": e["received_qty"],
            "pending_qty": pending_cum,
            "rejected_qty": e["rejected_qty"],
            "unit_price": e["unit_price"],
            "line_total": line_total,
            "rejection_reason": "; ".join(e["reasons"]),
        })
    return line_items, grand_total, total_received, total_rejected, total_pending


async def summarize_receiving_history(
    db: AsyncSession,
    req: Requisition,
    base_items: list[dict] | None = None,
) -> tuple[list[dict], list[dict], int, dict]:
    """Compute chronological shipment batches and per-item received/rejected/pending totals."""
    if base_items is None:
        base_items = await _load_base_items(db, req)

    res = await db.execute(
        select(ReceivedItem)
        .where(ReceivedItem.requisition_id == req.id)
        .order_by(ReceivedItem.batch_number.asc(), ReceivedItem.received_at.asc(), ReceivedItem.id.asc())
    )
    rows = res.scalars().all()

    # Resolve receiver names in a single query
    user_ids = {r.received_by for r in rows if r.received_by}
    user_map: dict[str, str] = {}
    if user_ids:
        u_res = await db.execute(select(UserProfile).where(UserProfile.id.in_(user_ids)))
        for u in u_res.scalars().all():
            user_map[u.id] = u.full_name or u.username or u.email

    # Accumulate per item_index across all batches
    prev_received_map: dict[int, float] = {}
    prev_rejected_map: dict[int, float] = {}
    batches_by_num: dict[int, dict] = {}
    max_batch = 0

    for row in rows:
        idx = int(row.item_index or 0)
        rec = float(row.received_qty or 0)
        rej = float(row.rejected_qty or 0)
        pend = float(row.pending_qty or 0)
        bnum = int(row.batch_number or 1)
        if bnum > max_batch:
            max_batch = bnum

        prev_received_map[idx] = prev_received_map.get(idx, 0.0) + rec
        prev_rejected_map[idx] = prev_rejected_map.get(idx, 0.0) + rej

        if bnum not in batches_by_num:
            batches_by_num[bnum] = {
                "batch_number": bnum,
                "received_at": row.received_at,
                "challan_number": row.challan_number or req.invoice_number or f"Batch #{bnum}",
                "receiver_name": user_map.get(row.received_by or "", "QC Receiver"),
                "delivery_image_url": row.delivery_image_url,
                "challan_url": row.challan_url,
                "total_received": 0.0,
                "total_rejected": 0.0,
                "total_pending": 0.0,
                "items": [],
            }
        b = batches_by_num[bnum]
        b["total_received"] += rec
        b["total_rejected"] += rej
        b["total_pending"] += pend
        if not b["delivery_image_url"] and row.delivery_image_url:
            b["delivery_image_url"] = row.delivery_image_url
        if not b["challan_url"] and row.challan_url:
            b["challan_url"] = row.challan_url
        b["items"].append({
            "item_index": idx,
            "item_name": row.item_name,
            "ordered_qty": float(row.ordered_qty or 0),
            "received_qty": rec,
            "rejected_qty": rej,
            "pending_qty": pend,
            "rejection_reason": row.rejection_reason or "",
        })

    batches = [batches_by_num[k] for k in sorted(batches_by_num.keys())]

    enriched_items: list[dict] = []
    tot_ordered = 0.0
    tot_received = 0.0
    tot_rejected = 0.0
    tot_pending = 0.0

    for idx, item in enumerate(base_items):
        ordered = float(item.get("ordered_qty") or 0)
        p_rec = prev_received_map.get(idx, 0.0)
        p_rej = prev_rejected_map.get(idx, 0.0)
        remaining = max(0.0, ordered - p_rec - p_rej)
        tot_ordered += ordered
        tot_received += p_rec
        tot_rejected += p_rej
        tot_pending += remaining
        enriched_items.append({
            **item,
            "item_index": idx,
            "ordered_qty": ordered,
            "prev_received": p_rec,
            "prev_rejected": p_rej,
            "remaining_qty": remaining,
        })

    totals = {
        "ordered": tot_ordered,
        "received": tot_received,
        "rejected": tot_rejected,
        "pending": tot_pending,
        "batch_count": len(batches),
    }
    return enriched_items, batches, max_batch + 1, totals


@router.get("/{req_id}/receive", response_class=HTMLResponse)
async def receive_requisition_form(
    req_id: str,
    request: Request,
    user: UserProfile = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    from app.main import templates
    from app.settings.letterheads import get_active_letterhead_key, get_letterhead_choices

    result = await db.execute(select(Requisition).where(Requisition.id == req_id))
    req = result.scalar_one_or_none()
    if not req:
        return RedirectResponse(url="/requisitions", status_code=303)

    if not user.can_perform_qc:
        return RedirectResponse(
            url=f"/requisitions/{req_id}?error=Permission+denied", status_code=303
        )

    if req.status in (
        RequisitionStatus.DRAFT,
        RequisitionStatus.NEW,
        RequisitionStatus.CANCELLED,
        RequisitionStatus.REJECTED,
    ):
        return RedirectResponse(
            url=f"/requisitions/{req_id}?error=Cannot+record+delivery+for+a+{req.status.value}+requisition",
            status_code=303,
        )

    base_items = await _load_base_items(db, req)
    receive_items, batches, next_batch_number, totals = await summarize_receiving_history(db, req, base_items)

    letterheads = await get_letterhead_choices(db)
    active_letterhead_slot = await get_active_letterhead_key(db)

    return templates.TemplateResponse(
        request,
        "requisitions/receive.html",
        {
            "req": req,
            "user": user,
            "receive_items": receive_items,
            "batches": batches,
            "next_batch_number": next_batch_number,
            "receiving_totals": totals,
            "letterheads": letterheads,
            "active_letterhead_slot": active_letterhead_slot,
            "error": request.query_params.get("error"),
        },
    )


@router.post("/{req_id}/receive")
async def receive_requisition_submit(
    req_id: str,
    request: Request,
    invoice_number: str = Form(""),
    challan_number: str = Form(None),
    qc_done: bool = Form(False),
    qc_number: str = Form(None),
    receiver_number: str = Form(None),
    delivery_photo: UploadFile = File(None),
    invoice_file: UploadFile = File(None),
    challan_file: UploadFile = File(None),
    letterhead_slot: str = Form(None),
    user: UserProfile = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    from urllib.parse import quote_plus
    from app.decisions.models import Decision
    from app.storage import BUCKET_NAME, upload_file

    result = await db.execute(select(Requisition).where(Requisition.id == req_id))
    req = result.scalar_one_or_none()
    if not req:
        return RedirectResponse(url="/requisitions", status_code=303)

    if not user.can_perform_qc:
        return RedirectResponse(
            url=f"/requisitions/{req_id}?error=Permission+denied", status_code=303
        )

    if req.status in (
        RequisitionStatus.DRAFT,
        RequisitionStatus.NEW,
        RequisitionStatus.CANCELLED,
        RequisitionStatus.REJECTED,
    ):
        return RedirectResponse(
            url=f"/requisitions/{req_id}?error=Cannot+record+delivery+for+a+{req.status.value}+requisition",
            status_code=303,
        )

    # Delivery photo is mandatory on the first delivery
    if (not delivery_photo or not delivery_photo.filename) and not req.delivery_image_url:
        return RedirectResponse(
            url=f"/requisitions/{req_id}/receive?error=Delivery+photo+is+mandatory",
            status_code=303,
        )

    # Load prior shipment history so we know remaining open qty & next batch number
    base_items = await _load_base_items(db, req)
    prior_items, _, batch_number, _ = await summarize_receiving_history(db, req, base_items)
    prior_by_idx = {it["item_index"]: it for it in prior_items}

    final_challan_number = (challan_number or invoice_number or f"CH-{req.id[:8].upper()}-B{batch_number}").strip()

    # Parse per-item form data
    form_data = await request.form()
    item_names = form_data.getlist("item_name[]")
    ordered_qtys = form_data.getlist("ordered_qty[]")
    received_qtys = form_data.getlist("received_qty[]")
    rejected_qtys = form_data.getlist("rejected_qty[]")
    unit_prices = form_data.getlist("unit_price[]")
    rejection_reasons = form_data.getlist("rejection_reason[]")
    item_indices = form_data.getlist("item_index[]")

    # Pre-validate quantities BEFORE saving files or mutating DB rows
    parsed_rows: list[dict] = []
    for i, name in enumerate(item_names):
        try:
            idx = int(item_indices[i]) if i < len(item_indices) else i
            ordered = float(ordered_qtys[i]) if i < len(ordered_qtys) else 0.0
            received = float(received_qtys[i]) if i < len(received_qtys) and str(received_qtys[i]).strip() != "" else 0.0
            # CRITICAL: Unreceived units are PENDING by default, NEVER rejected unless explicitly entered!
            rejected = (
                float(rejected_qtys[i])
                if i < len(rejected_qtys) and str(rejected_qtys[i]).strip() != ""
                else 0.0
            )
            unit_price = float(unit_prices[i]) if i < len(unit_prices) else 0.0
            reason = rejection_reasons[i] if i < len(rejection_reasons) else ""
        except (ValueError, IndexError):
            continue

        if received < 0 or rejected < 0:
            return RedirectResponse(
                url=f"/requisitions/{req_id}/receive?error={quote_plus(f'Negative quantity not allowed for {name}')}",
                status_code=303,
            )

        prior = prior_by_idx.get(idx)
        prev_rec = float(prior["prev_received"]) if prior else 0.0
        prev_rej = float(prior["prev_rejected"]) if prior else 0.0
        remaining_before = max(0.0, ordered - prev_rec - prev_rej)

        if (received + rejected) > remaining_before + 1e-6:
            msg = (
                f"For '{name}', received ({format_quantity(received)}) + rejected ({format_quantity(rejected)}) "
                f"exceeds remaining pending qty ({format_quantity(remaining_before)})."
            )
            return RedirectResponse(
                url=f"/requisitions/{req_id}/receive?error={quote_plus(msg)}",
                status_code=303,
            )

        pending_after = max(0.0, remaining_before - received - rejected)
        parsed_rows.append({
            "item_index": idx,
            "item_name": name,
            "ordered_qty": ordered,
            "received_qty": received,
            "rejected_qty": rejected,
            "pending_qty": pending_after,
            "unit_price": unit_price,
            "rejection_reason": (reason or "").strip() or None,
        })

    # Handle delivery photo upload (per-batch + update latest on requisition)
    batch_delivery_image_url: str | None = None
    final_delivery_image_url = req.delivery_image_url or ""
    if delivery_photo and delivery_photo.filename:
        photo_bytes = await delivery_photo.read()
        if len(photo_bytes) > 0:
            ext = delivery_photo.filename.split(".")[-1].lower() if "." in delivery_photo.filename else "jpg"
            remote_path = f"deliveries/{req.id}/{uuid.uuid4()}.{ext}"
            content_type = delivery_photo.content_type or "image/jpeg"
            uploaded_url = await upload_file(BUCKET_NAME, remote_path, photo_bytes, content_type)
            if uploaded_url:
                batch_delivery_image_url = uploaded_url
                final_delivery_image_url = uploaded_url

    # Handle challan / invoice file upload
    manual_invoice_url = ""
    active_challan_file = challan_file or invoice_file
    if active_challan_file and active_challan_file.filename:
        inv_bytes = await active_challan_file.read()
        if len(inv_bytes) > 0:
            ext = active_challan_file.filename.split(".")[-1].lower() if "." in active_challan_file.filename else "pdf"
            remote_path = f"challans/{req.id}/{uuid.uuid4()}.{ext}"
            content_type = active_challan_file.content_type or "application/pdf"
            uploaded_url = await upload_file(BUCKET_NAME, remote_path, inv_bytes, content_type)
            if uploaded_url:
                manual_invoice_url = uploaded_url

    # Find winning work order(s) (if any)
    wo = None
    all_wos = []
    try:
        from app.work_orders.models import WorkOrder
        wo_res = await db.execute(
            select(WorkOrder).where(WorkOrder.requisition_id == req_id)
            .order_by(WorkOrder.issued_at.desc())
        )
        all_wos = wo_res.scalars().all()
        wo = all_wos[0] if all_wos else None
    except Exception:
        logger.warning("Could not find work order for req %s", req_id)

    # Create ReceivedItem rows for this batch
    batch_items_objs = []
    batch_received_total = 0.0
    batch_rejected_total = 0.0
    batch_pending_total = 0.0

    for row in parsed_rows:
        batch_received_total += row["received_qty"]
        batch_rejected_total += row["rejected_qty"]
        batch_pending_total += row["pending_qty"]

        ri = ReceivedItem(
            requisition_id=req_id,
            work_order_id=wo.id if wo else None,
            item_index=row["item_index"],
            item_name=row["item_name"],
            ordered_qty=row["ordered_qty"],
            received_qty=row["received_qty"],
            rejected_qty=row["rejected_qty"],
            pending_qty=row["pending_qty"],
            batch_number=batch_number,
            challan_number=final_challan_number,
            delivery_image_url=batch_delivery_image_url or final_delivery_image_url or None,
            challan_url=manual_invoice_url or None,
            received_by=user.id,
            unit_price=row["unit_price"],
            rejection_reason=row["rejection_reason"],
        )
        db.add(ri)
        batch_items_objs.append(ri)

    await db.flush()

    # Load cumulative totals across ALL batches (including this new one)
    all_ri_res = await db.execute(
        select(ReceivedItem)
        .where(ReceivedItem.requisition_id == req_id)
        .order_by(ReceivedItem.batch_number.asc(), ReceivedItem.received_at.asc(), ReceivedItem.id.asc())
    )
    all_ri_rows = all_ri_res.scalars().all()

    invoice_line_items, grand_total, total_received_cum, total_rejected_cum, total_pending_cum = (
        _aggregate_cumulative_lines(all_ri_rows)
    )

    # Close work order(s) & record cumulative supplier rating when QC is marked complete
    if all_wos and qc_done:
        completed_ts = datetime.now(UTC)
        for active_wo in all_wos:
            if active_wo.status != "closed":
                active_wo.delivery_completed_at = completed_ts
                active_wo.status = "closed"

    try:
        if wo and qc_done and all_ri_rows:
            from app.work_orders.service import create_supplier_rating
            await create_supplier_rating(
                db,
                work_order=wo,
                received_items=all_ri_rows,
                rated_by_id=user.id,
            )
    except Exception:
        logger.exception("Failed to create supplier rating for req %s", req_id)

    # Generate cumulative Accepted Challan PDF (full-bleed letterhead)
    invoice_pdf_url = manual_invoice_url
    try:
        from app.settings.letterheads import resolve_letterhead, resolve_letterhead_local_uri
        _, letterhead_url, lh_top_mm, lh_bot_mm = await resolve_letterhead(db, letterhead_slot)
        local_lh_uri = resolve_letterhead_local_uri(letterhead_url)

        winner_name = "N/A"
        dec_res = await db.execute(select(Decision).where(Decision.requisition_id == req_id))
        dec = dec_res.scalar_one_or_none()
        if dec and dec.winning_vendor:
            winner_name = dec.winning_vendor.company_name
        elif wo and wo.vendor:
            winner_name = wo.vendor.company_name

        lh_bg_img = (
            f"<img src='{local_lh_uri}' alt='' "
            f"style='position:fixed;top:-{lh_top_mm:.1f}mm;left:-14mm;width:210mm;height:297mm;z-index:-1;'>"
            if local_lh_uri
            else ""
        )
        page_margin_css = f"{lh_top_mm:.1f}mm 14mm {lh_bot_mm:.1f}mm 14mm" if local_lh_uri else "18mm 15mm"
        rows_html = ""
        for li in invoice_line_items:
            rows_html += (
                f"<tr>"
                f"<td style='border:1px solid #334155;padding:6px'>{_html.escape(str(li['name']))}</td>"
                f"<td style='border:1px solid #334155;padding:6px;text-align:center;font-family:monospace'>{format_quantity(li['ordered_qty'])}</td>"
                f"<td style='border:1px solid #334155;padding:6px;text-align:center;color:#15803d;font-weight:700;font-family:monospace'>{format_quantity(li['received_qty'])}</td>"
                f"<td style='border:1px solid #334155;padding:6px;text-align:center;color:#b45309;font-weight:700;font-family:monospace'>{format_quantity(li['pending_qty'])}</td>"
                f"<td style='border:1px solid #334155;padding:6px;text-align:center;color:#b91c1c;font-weight:700;font-family:monospace'>{format_quantity(li['rejected_qty'])}</td>"
                f"<td style='border:1px solid #334155;padding:6px;text-align:right;font-family:monospace'>BDT {format_indian_number(li['unit_price'])}</td>"
                f"<td style='border:1px solid #334155;padding:6px;text-align:right;font-family:monospace;font-weight:700'>BDT {format_indian_number(li['line_total'])}</td>"
                f"<td style='border:1px solid #334155;padding:6px;font-size:10px;color:#475569'>{_html.escape(str(li['rejection_reason'] or ''))}</td>"
                f"</tr>"
            )

        now_dt = datetime.now(UTC)
        try:
            dhaka_time = now_dt.astimezone(ZoneInfo("Asia/Dhaka"))
        except Exception:
            dhaka_time = now_dt
        challan_date = dhaka_time.strftime("%B %d, %Y")
        challan_time = dhaka_time.strftime("%I:%M %p")

        html_content = f"""
        <!DOCTYPE html><html>
        <head><meta charset="utf-8">
        <style>@page{{size:A4 portrait;margin:{page_margin_css};}} body{{font-family:'Noto Sans Bengali','SolaimanLipi','Helvetica Neue',Arial,sans-serif;color:#0f172a;line-height:1.45;background:transparent;font-size:10px;}}
        .wrap{{background:rgba(255,255,255,0.85);padding:10px 12px;border-radius:6px;}}
        h1{{font-size:17px;border-bottom:2px solid #0f172a;padding-bottom:6px;margin:4px 0 12px 0;text-align:center;color:#0f172a;}}
        table.meta{{width:100%;font-size:10.5px;margin-bottom:12px;}} table.meta td{{padding:2px 0;}}
        table.items{{border-collapse:collapse;width:100%;font-size:10px;margin-top:10px;}}
        table.items th{{border:1px solid #1e293b;padding:6px;background:rgba(241,245,249,0.92);font-size:9px;text-transform:uppercase;}}
        table.items tfoot td{{font-weight:700;background:rgba(248,250,252,0.92);}}
        .footer{{margin-top:20px;font-size:9.5px;color:#475569;text-align:center;border-top:1px solid #cbd5e1;padding-top:10px;}}
        </style></head>
        <body>{lh_bg_img}<div class="wrap">
        <p style="font-size:9.5px;color:#475569;margin:0 0 2px 0;">Challan No: <b>{_html.escape(final_challan_number)}</b> &nbsp;|&nbsp; Batch #{batch_number} &nbsp;|&nbsp; Date: {challan_date}</p>
        <h1>Accepted Challan (গৃহীত চালান)</h1>
        <table class="meta">
        <tr><td><b>Requisition:</b> {_html.escape(req.title)}</td><td><b>Supplier:</b> {_html.escape(winner_name)}</td></tr>
        <tr><td><b>Received by:</b> {_html.escape(user.full_name)}</td><td><b>Status:</b> {'QC Complete (Final)' if qc_done else f'Partial Receipt (Batch #{batch_number})'}</td></tr>
        </table>
        <table class="items">
        <thead><tr>
            <th>Item</th><th>Ordered</th><th style="color:#15803d">Received</th>
            <th style="color:#b45309">Pending</th><th style="color:#b91c1c">Rejected</th>
            <th>Unit Price</th><th>Accepted Total</th><th>Notes</th>
        </tr></thead>
        <tbody>{rows_html}</tbody>
        <tfoot>
        <tr><td colspan="6" style="text-align:right;border:1px solid #1e293b;padding:7px;font-weight:700">CUMULATIVE TOTAL PAYABLE:</td>
        <td style="border:1px solid #1e293b;padding:7px;text-align:right;font-family:monospace;font-weight:700">BDT {format_indian_number(grand_total)}</td>
        <td style="border:1px solid #1e293b;padding:7px"></td></tr>
        <tr><td colspan="8" style="border:1px solid #1e293b;padding:6px;background:rgba(248,250,252,0.92);font-size:10px;color:#334155">
        <b>In Words:</b> {amount_to_words_bangla(grand_total)}</td></tr>
        </tfoot>
        </table>
        <div class="footer">
            <p>Recorded by: <strong>{_html.escape(user.full_name)}</strong> &nbsp;|&nbsp; Date: <strong>{challan_date}</strong> &nbsp;|&nbsp; Time: <strong>{challan_time} BST</strong></p>
            <p style="font-size:8.5px;color:#64748b;margin-top:4px;">Payable reflects QC-accepted quantities only. Pending ({format_quantity(total_pending_cum)} units) and rejected ({format_quantity(total_rejected_cum)} units) are excluded from payment.</p>
        </div>
        </div></body></html>
        """
        from weasyprint import HTML as WP
        pdf_bytes = WP(string=html_content).write_pdf()
        if pdf_bytes:
            remote_path = f"challans/{req.id}/{uuid.uuid4()}.pdf"
            url = await upload_file(BUCKET_NAME, remote_path, pdf_bytes, "application/pdf")
            if url:
                invoice_pdf_url = url
                for ri in batch_items_objs:
                    if not ri.challan_url:
                        ri.challan_url = url
                # Email accepted challan to CC list
                try:
                    from app.email.resend import _apply_cc, get_cc_emails, send_batch, settings as email_settings
                    cc = await get_cc_emails()
                    html_email = f"""<h2>Accepted Challan Generated (Batch #{batch_number})</h2>
                    <p>The accepted challan for <strong>{_html.escape(req.title)}</strong> has been recorded.</p>
                    <p>Supplier: {_html.escape(winner_name)} | Cumulative Accepted Total: BDT {grand_total:.2f}</p>
                    <p>Challan: {_html.escape(final_challan_number)} | Pending: {format_quantity(total_pending_cum)} | Rejected: {format_quantity(total_rejected_cum)}</p>"""
                    payload = _apply_cc({
                        "from": f"Wener Supplier Management <{email_settings.mail_from}>",
                        "to": cc[:1] if cc else [email_settings.mail_from],
                        "subject": f"Accepted Challan (Batch #{batch_number}): {req.title} — BDT {grand_total:.2f}",
                        "html": html_email,
                        "attachments": [{"filename": f"Accepted_Challan_{final_challan_number}.pdf", "content": list(pdf_bytes)}],
                    }, cc[1:] if len(cc) > 1 else [])
                    await send_batch([payload])
                except Exception:
                    logger.exception("Failed to email accepted challan PDF")
                # Companion SMS to management CC phones
                try:
                    from app.sms.rml import build_challan_sms, send_sms_batch
                    base_url = str(request.base_url).rstrip("/")
                    challan_pdf_full_url = (
                        invoice_pdf_url
                        if invoice_pdf_url.startswith("http")
                        else f"{base_url}{invoice_pdf_url}"
                    )
                    challan_sms = await build_challan_sms(
                        supplier_name=winner_name,
                        requisition_title=req.title,
                        challan_number=final_challan_number,
                        grand_total=grand_total,
                        pdf_url=challan_pdf_full_url,
                        requisition_ref=req.reference_code if hasattr(req, "reference_code") else "",
                    )
                    if challan_sms:
                        await send_sms_batch(challan_sms)
                except Exception:
                    logger.warning("Failed to send accepted challan SMS")
    except Exception:
        logger.exception("Failed to generate accepted challan PDF for req %s", req_id)

    # Update requisition cumulative fields
    req.invoice_number = final_challan_number
    req.invoice_url = invoice_pdf_url
    req.received_pieces = int(round(total_received_cum))
    req.qc_number = qc_number
    req.receiver_number = receiver_number
    req.received_at = datetime.now(UTC)
    req.delivery_image_url = final_delivery_image_url or None
    req.qc_done = qc_done

    from app.requisitions.service import InvalidStateTransitionError, transition_requisition_status
    if qc_done:
        req.qc_done_by = user.id
        req.qc_done_at = datetime.now(UTC)
        try:
            await transition_requisition_status(
                db,
                requisition=req,
                target_status=RequisitionStatus.CLOSED,
                actor=user,
                action_name="QC_COMPLETED",
                notes=(
                    f"Batch #{batch_number} ({final_challan_number}). QC complete. "
                    f"Accepted: {format_quantity(total_received_cum)}, "
                    f"Pending: {format_quantity(total_pending_cum)}, "
                    f"Rejected: {format_quantity(total_rejected_cum)}. "
                    f"Total: BDT {grand_total:.2f}."
                ),
            )
        except InvalidStateTransitionError:
            req.status = RequisitionStatus.CLOSED
    else:
        try:
            await transition_requisition_status(
                db,
                requisition=req,
                target_status=RequisitionStatus.RECEIVING,
                actor=user,
                action_name="DELIVERY_RECEIVED",
                notes=(
                    f"Batch #{batch_number} ({final_challan_number}) recorded by {user.full_name}. "
                    f"This batch — Accepted: {format_quantity(batch_received_total)}, "
                    f"Rejected: {format_quantity(batch_rejected_total)}, "
                    f"Pending remaining: {format_quantity(batch_pending_total)}."
                ),
            )
        except InvalidStateTransitionError:
            req.status = RequisitionStatus.RECEIVING

    await db.flush()
    await db.commit()
    return RedirectResponse(
        url=f"/requisitions/{req_id}?success=Batch+{batch_number}+recorded+(Accepted:+{format_quantity(batch_received_total)},+Pending:+{format_quantity(batch_pending_total)},+Rejected:+{format_quantity(batch_rejected_total)})",
        status_code=303,
    )


@router.get("/{req_id}/invoice", response_class=HTMLResponse)
@router.get("/{req_id}/challan", response_class=HTMLResponse)
async def generate_invoice(
    req_id: str,
    request: Request,
    user: UserProfile = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Render a printable invoice for a closed/QC-passed requisition."""
    from app.decisions.models import Decision
    from app.main import templates

    result = await db.execute(select(Requisition).where(Requisition.id == req_id))
    req = result.scalar_one_or_none()
    if not req:
        return RedirectResponse(url="/requisitions", status_code=303)

    dec_res = await db.execute(select(Decision).where(Decision.requisition_id == req_id))
    decision = dec_res.scalar_one_or_none()

    winning_quotation = None
    if decision:
        wv_res = await db.execute(
            select(RequisitionVendor)
            .where(
                RequisitionVendor.requisition_id == req_id,
                RequisitionVendor.vendor_id == decision.winning_vendor_id,
            )
            .order_by(RequisitionVendor.created_at.desc())
        )
        winning_link = wv_res.scalars().first()
        if winning_link:
            winning_quotation = winning_link.quotation

    all_ri_res = await db.execute(
        select(ReceivedItem)
        .where(ReceivedItem.requisition_id == req_id)
        .order_by(ReceivedItem.batch_number.asc(), ReceivedItem.received_at.asc(), ReceivedItem.id.asc())
    )
    all_ri_rows = all_ri_res.scalars().all()
    cumulative_rows, cumulative_grand_total, cum_received, cum_rejected, cum_pending = (
        _aggregate_cumulative_lines(all_ri_rows)
    )
    _, receiving_batches, _, receiving_totals = await summarize_receiving_history(db, req)

    return templates.TemplateResponse(
        request,
        "requisitions/invoice.html",
        {
            "user": user,
            "req": req,
            "decision": decision,
            "winning_quotation": winning_quotation,
            "cumulative_rows": cumulative_rows,
            "cumulative_grand_total": cumulative_grand_total,
            "cum_received": cum_received,
            "cum_rejected": cum_rejected,
            "cum_pending": cum_pending,
            "receiving_batches": receiving_batches,
            "receiving_totals": receiving_totals,
        },
    )
