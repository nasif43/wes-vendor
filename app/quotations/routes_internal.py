import math
from typing import Any, Optional

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import UserProfile
from app.database import get_db
from app.dependencies import get_current_user
from app.requisitions.models import Requisition, RequisitionVendor
from app.settings.models import SystemSettings

router = APIRouter()


@router.get("/inbox", response_class=HTMLResponse)
async def quotation_inbox(
    request: Request,
    user: UserProfile = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    from app.main import templates

    # Procurement officers, managers, operations manager, and admins can all view the quotation status inbox
    role_val = user.role.value if hasattr(user.role, "value") else str(user.role or "")
    if not (user.is_procurement or user.can_see_quotes or user.is_management or role_val == "admin"):
        await db.commit()
        return RedirectResponse(url="/requisitions?error=Permission+denied", status_code=303)

    from app.requisitions.models import RequisitionStatus, RequisitionVendor
    from sqlalchemy.orm import selectinload

    stmt = (
        select(Requisition)
        .options(
            selectinload(Requisition.vendor_links).selectinload(RequisitionVendor.vendor),
            selectinload(Requisition.vendor_links).selectinload(RequisitionVendor.quotations),
            selectinload(Requisition.creator),
        )
        .where(
            Requisition.status.in_([
                RequisitionStatus.NEW,
                RequisitionStatus.IN_PROGRESS,
                RequisitionStatus.NEGOTIATING,
            ])
        )
        .order_by(Requisition.created_at.desc())
    )

    # Role-based requisition scope: Executives see their own, managers and admin see all
    if not user.can_see_all_requisitions:
        stmt = stmt.where(Requisition.created_by == user.id)

    result = await db.execute(stmt)
    requisitions = result.scalars().all()
    return templates.TemplateResponse(
        request, "quotations/inbox.html", {"user": user, "requisitions": requisitions}
    )


@router.get("/detail/{requisition_vendor_id}", response_class=HTMLResponse)
async def quotation_detail(
    request: Request,
    requisition_vendor_id: str,
    user: UserProfile = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    from app.main import templates
    from sqlalchemy.orm import selectinload

    result = await db.execute(
        select(RequisitionVendor)
        .options(
            selectinload(RequisitionVendor.requisition),
            selectinload(RequisitionVendor.vendor),
            selectinload(RequisitionVendor.quotations),
        )
        .where(RequisitionVendor.id == requisition_vendor_id)
    )
    link = result.scalar_one_or_none()
    if not link:
        await db.commit()
        return RedirectResponse(url="/requisitions", status_code=303)

    if not (user.can_see_all_requisitions or (link.requisition and link.requisition.created_by == user.id)):
        await db.commit()
        return RedirectResponse(url="/requisitions?error=Permission+denied", status_code=303)

    hide_price = user.is_procurement_blind
    return templates.TemplateResponse(
        request, "quotations/detail.html", {"user": user, "link": link, "hide_price": hide_price}
    )


@router.post("/detail/{requisition_vendor_id}/status")
async def update_quotation_status(
    requisition_vendor_id: str,
    status: str = Form(...),
    user: UserProfile = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if not user.can_see_quotes:
        await db.commit()
        return RedirectResponse(url="/requisitions?error=Permission+denied", status_code=303)

    valid_statuses = {"pending", "submitted", "accepted", "flagged"}
    clean_status = status.strip().lower()
    if clean_status not in valid_statuses:
        await db.commit()
        return RedirectResponse(
            url=f"/quotations/detail/{requisition_vendor_id}?error=Invalid+status", status_code=303
        )

    from sqlalchemy.orm import selectinload
    result = await db.execute(
        select(RequisitionVendor)
        .options(
            selectinload(RequisitionVendor.requisition),
            selectinload(RequisitionVendor.vendor),
            selectinload(RequisitionVendor.quotations),
        )
        .where(RequisitionVendor.id == requisition_vendor_id)
    )
    link = result.scalar_one_or_none()
    if link:
        if not (user.can_see_all_requisitions or (link.requisition and link.requisition.created_by == user.id)):
            await db.commit()
            return RedirectResponse(url="/requisitions?error=Permission+denied", status_code=303)
        # Prevent state corruption: never downgrade a link with an existing quotation back to 'pending'
        if clean_status == "pending" and link.quotations:
            await db.commit()
            return RedirectResponse(
                url=f"/quotations/detail/{requisition_vendor_id}?error=Cannot+reset+a+submitted+quotation+back+to+pending",
                status_code=303,
            )
        if clean_status in ("submitted", "accepted", "flagged") and not link.quotations:
            await db.commit()
            return RedirectResponse(
                url=f"/quotations/detail/{requisition_vendor_id}?error=Cannot+update+status+before+supplier+submits+a+quotation",
                status_code=303,
            )
        old_status = link.status
        link.status = clean_status
        from app.audit.service import log_action
        await log_action(
            db,
            actor=user,
            action="QUOTATION_STATUS_UPDATED",
            entity_type="requisition_vendor",
            entity_id=link.id,
            entity_label=link.requisition.title if link.requisition else "Quotation Link",
            notes=f"Quotation status updated from {old_status} -> {clean_status} for vendor {link.vendor.company_name if link.vendor else ''}",
        )
        await db.flush()

    await db.commit()
    return RedirectResponse(
        url=f"/quotations/detail/{requisition_vendor_id}?success=1", status_code=303
    )


@router.post("/detail/{requisition_vendor_id}/forward-cc")
async def forward_quotation_to_cc(
    requisition_vendor_id: str,
    request: Request,
    user: UserProfile = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    from sqlalchemy.orm import selectinload
    from app.email.resend import resolve_cc_emails, send_batch, settings as email_settings
    from app.quotations.routes_vendor import _generate_quotation_pdf
    from app.audit.service import log_action

    if not user.can_see_quotes:
        await db.commit()
        return RedirectResponse(url="/quotations/inbox?error=Permission+denied", status_code=303)

    result = await db.execute(
        select(RequisitionVendor)
        .options(
            selectinload(RequisitionVendor.vendor),
            selectinload(RequisitionVendor.requisition),
            selectinload(RequisitionVendor.quotations),
        )
        .where(RequisitionVendor.id == requisition_vendor_id)
    )
    link = result.scalar_one_or_none()
    if not link:
        await db.commit()
        return RedirectResponse(url="/quotations/inbox?error=Quotation+link+not+found", status_code=303)

    creator = link.requisition.creator if (link.requisition and hasattr(link.requisition, "creator")) else None
    cc = await resolve_cc_emails(for_user=creator)
    if not cc:
        await db.commit()
        return RedirectResponse(
            url=f"/quotations/detail/{requisition_vendor_id}?error=No+CC+recipients+configured.+Add+management+emails+in+Settings+first.",
            status_code=303,
        )

    # Check if quote is submitted
    if not link.quotation and link.status != "submitted":
        await db.commit()
        return RedirectResponse(
            url=f"/quotations/detail/{requisition_vendor_id}?error=No+quotation+submitted+by+this+supplier+yet.",
            status_code=303,
        )
    form_data = link.quotation.form_data if (link.quotation and link.quotation.form_data) else {}

    vendor_name = link.vendor.company_name if link.vendor else "Supplier"
    req_title = link.requisition.title if link.requisition else "Quotation"
    view_url = f"{str(request.base_url).rstrip('/')}/quotations/detail/{link.id}"

    pdf_bytes = _generate_quotation_pdf(
        form_data,
        req_title=req_title,
        vendor_name=vendor_name,
    )

    submitted_str = "Recent"
    if link.quotation and link.quotation.submitted_at:
        try:
            from zoneinfo import ZoneInfo
            from datetime import timezone as _tz, timedelta as _td
            dt = link.quotation.submitted_at
            dhaka = dt.astimezone(ZoneInfo("Asia/Dhaka")) if dt.tzinfo else dt.replace(tzinfo=_tz.utc).astimezone(ZoneInfo("Asia/Dhaka"))
            submitted_str = dhaka.strftime("%B %d, %Y at %I:%M %p BST")
        except Exception:
            submitted_str = link.quotation.submitted_at.strftime("%B %d, %Y (%I:%M %p)")

    req_ref = link.requisition.reference_code if (link.requisition and hasattr(link.requisition, "reference_code")) else ""
    prefix = f"[{req_ref}] " if req_ref else ""
    from app.email.resend import _format_recipient_cc_box, _email_footer
    cc_box = _format_recipient_cc_box(
        to=link.vendor.contact_email or "No email",
        vendor_name=vendor_name,
        company_name=link.vendor.company_name,
        contact_person=link.vendor.contact_person,
    )
    footer = _email_footer()

    compare_url = f"{str(request.base_url).rstrip('/')}/quotations/compare/{link.requisition_id}"
    html = f"""
    {cc_box}
    <h2>Quotation Copy: {vendor_name}</h2>
    <p>Submitted quotation copy forwarded for requisition: <strong>{req_title}</strong>.</p>
    <table style="font-family:sans-serif;font-size:13px;margin:16px 0;line-height:1.6;">
      <tr><td style="padding:4px 8px;color:#666;">Supplier:</td><td style="padding:4px 8px;font-weight:bold;">{vendor_name}</td></tr>
      <tr><td style="padding:4px 8px;color:#666;">Contact:</td><td style="padding:4px 8px;">{link.vendor.contact_person or '—'} ({link.vendor.contact_email or '—'})</td></tr>
      <tr><td style="padding:4px 8px;color:#666;">Negotiation Round:</td><td style="padding:4px 8px;font-weight:bold;">Round {link.negotiation_version}</td></tr>
      <tr><td style="padding:4px 8px;color:#666;">Submitted At:</td><td style="padding:4px 8px;">{submitted_str}</td></tr>
      <tr><td style="padding:4px 8px;color:#666;">Forwarded By:</td><td style="padding:4px 8px;">{user.full_name} ({user.email})</td></tr>
    </table>
    <div style="margin: 20px 0 16px 0;">
      <a href="{compare_url}" style="display:inline-block;background:#1d4ed8;color:#ffffff;padding:11px 22px;border-radius:8px;text-decoration:none;font-weight:700;font-size:13px;box-shadow:0 1px 3px rgba(0,0,0,0.1);">
        📊 Compare All Quotations Side-by-Side
      </a>
    </div>
    <p><a href="{view_url}" style="font-size:13px;color:#2563eb;">View this specific quotation details in portal &rarr;</a></p>
    <p style="font-size:12px;color:#888;margin-top:20px;">The official quotation summary PDF is attached.</p>
    {footer}
    """

    payload = {
        "from": f"Wener Supplier Management <{email_settings.mail_from}>",
        "to": cc,
        "subject": f"{prefix}Quotation Copy: {req_title} - {vendor_name}",
        "html": html,
    }
    if pdf_bytes:
        payload["attachments"] = [{
            "filename": f"Quotation_{vendor_name.replace(' ', '_')}.pdf",
            "content": list(pdf_bytes),
            "content_type": "application/pdf"
        }]

    sent = await send_batch([payload])
    try:
        from app.sms.rml import build_forward_quote_cc_sms, send_sms_batch
        base_url = str(request.base_url).rstrip("/")
        quote_pdf_url = f"{base_url}/vendor-quote/{link.unique_link_token}/quote.pdf"
        fwd_sms = await build_forward_quote_cc_sms(
            vendor_name=vendor_name,
            requisition_title=req_title,
            compare_url=compare_url,
            view_url=view_url,
            quote_pdf_url=quote_pdf_url,
            requisition_ref=req_ref,
        )
        if fwd_sms:
            await send_sms_batch(fwd_sms)
    except Exception:
        pass
    if not sent:
        await db.commit()
        return RedirectResponse(
            url=f"/quotations/detail/{requisition_vendor_id}?error=Failed+to+forward+email+via+Resend.+Check+Resend+API+key+or+quota.",
            status_code=303,
        )

    await log_action(
        db,
        actor=user,
        action="QUOTATION_FORWARDED_TO_CC",
        entity_type="requisition_vendor",
        entity_id=link.id,
        entity_label=req_title,
        notes=f"Forwarded quotation copy for {vendor_name} to CCs: {', '.join(cc)} by {user.full_name}.",
    )
    await db.flush()
    await db.commit()

    referer = request.headers.get("referer") or ""
    if link.requisition_id and f"/requisitions/{link.requisition_id}" in referer:
        return RedirectResponse(
            url=f"/requisitions/{link.requisition_id}?success=Quotation+copy+and+PDF+for+{vendor_name.replace(' ', '+')}+forwarded+to+CCs",
            status_code=303,
        )

    return RedirectResponse(
        url=f"/quotations/detail/{requisition_vendor_id}?success=Quotation+copy+and+PDF+forwarded+to+CCs",
        status_code=303,
    )




def _safe_float(val: Any) -> float | None:
    """Safely convert strings, Decimals, or numbers with commas/scientific notation to float."""
    if val is None or val == "":
        return None
    try:
        clean = str(val).replace(",", "").strip()
        v = float(clean)
        if math.isnan(v) or math.isinf(v):
            return None
        return v
    except (ValueError, TypeError):
        return None


def get_entry_total_price(entry: Any, req_qty: float = 1.0) -> float:
    """
    Calculate the total offer price for a vendor entry or quotation link.
    Supports fallback keys in form_data:
    - 'total_price', 'total', 'grand_total'
    - 'unit_price', 'price', 'rate'
    - 'items' list with per-item 'price', 'unit_price', 'qty', 'total_price'
    - 'quoted_quantity', 'qty', 'quantity'
    Returns float('inf') if no valid positive price can be resolved.
    """
    if not entry:
        return float("inf")

    # 1. Resolve link, quotation, form_data, and quoted_quantity
    link = None
    quotation = None
    fd = None
    quoted_qty = None

    if isinstance(entry, dict):
        link = entry.get("active") or entry.get("link")
        quotation = getattr(link, "quotation", None) if link else entry.get("quotation")
        if quotation:
            fd = getattr(quotation, "form_data", None)
            quoted_qty = getattr(quotation, "quoted_quantity", None)
        else:
            fd = entry.get("form_data")
            quoted_qty = entry.get("quoted_quantity")
            if fd is None and (
                "total_price" in entry
                or "grand_total" in entry
                or "total" in entry
                or "unit_price" in entry
                or "price" in entry
                or "items" in entry
            ):
                fd = entry
    elif isinstance(getattr(entry, "form_data", None), dict):  # e.g. Quotation
        quotation = entry
        fd = entry.form_data
        quoted_qty = getattr(entry, "quoted_quantity", None)
    elif hasattr(entry, "quotation") and getattr(entry, "quotation", None) is not None:  # e.g. RequisitionVendor
        link = entry
        quotation = entry.quotation
        if quotation:
            fd = getattr(quotation, "form_data", None)
            quoted_qty = getattr(quotation, "quoted_quantity", None)

    if not isinstance(fd, dict):
        return float("inf")

    # 2. Check top-level explicit total price keys first
    for tot_key in ("total_price", "grand_total", "total"):
        tot_val = _safe_float(fd.get(tot_key))
        if tot_val is not None and tot_val > 0:
            return tot_val

    # 3. Check itemized line items
    items = fd.get("items")
    if items and isinstance(items, list):
        # In vendor_form.html, hidden #price is set to the grand total by JS
        raw_price = _safe_float(fd.get("price"))
        if raw_price is not None and raw_price > 0:
            return raw_price

        # Fallback: compute sum of item subtotals (unit_price * qty or total_price)
        total = 0.0
        has_val = False
        for it in items:
            if not isinstance(it, dict):
                continue
            item_tot = _safe_float(it.get("total_price")) or _safe_float(it.get("total"))
            if item_tot is not None and item_tot > 0:
                total += item_tot
                has_val = True
            else:
                unit_p = (
                    _safe_float(it.get("unit_price"))
                    or _safe_float(it.get("price"))
                    or _safe_float(it.get("rate"))
                )
                if unit_p is not None and unit_p > 0:
                    it_qty = _safe_float(it.get("qty")) or _safe_float(it.get("quantity"))
                    qty = it_qty if it_qty is not None and it_qty > 0 else 1.0
                    total += unit_p * qty
                    has_val = True

        if has_val and total > 0:
            return total
        return float("inf")

    # 4. Single-item quote: resolve unit price and quantity
    unit_price = (
        _safe_float(fd.get("unit_price"))
        or _safe_float(fd.get("price"))
        or _safe_float(fd.get("rate"))
    )
    if unit_price is not None and unit_price > 0:
        # Resolve quantity
        q_val = (
            _safe_float(quoted_qty)
            or _safe_float(fd.get("quoted_quantity"))
            or _safe_float(fd.get("qty"))
            or _safe_float(fd.get("quantity"))
        )
        effective_qty = q_val if q_val is not None and q_val > 0 else (req_qty if req_qty > 0 else 1.0)
        return unit_price * effective_qty

    return float("inf")




@router.get("/compare/{req_id}", response_class=HTMLResponse)
async def compare_quotations(
    request: Request,
    req_id: str,
    user: UserProfile = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    from app.main import templates

    if not user.can_see_quotes:
        await db.commit()
        return RedirectResponse(url=f"/requisitions/{req_id}?error=Permission+denied", status_code=303)

    result = await db.execute(select(Requisition).where(Requisition.id == req_id))
    req = result.scalar_one_or_none()
    if not req:
        await db.commit()
        return RedirectResponse(url="/requisitions", status_code=303)

    if not (user.can_see_all_requisitions or req.created_by == user.id):
        await db.commit()
        return RedirectResponse(url="/requisitions?error=Permission+denied", status_code=303)

    from app.decisions.models import Decision

    from sqlalchemy.orm import selectinload
    result = await db.execute(
        select(RequisitionVendor)
        .options(
            selectinload(RequisitionVendor.vendor),
            selectinload(RequisitionVendor.quotations),
            selectinload(RequisitionVendor.shortlisted_items),
        )
        .where(RequisitionVendor.requisition_id == req_id)
    )
    links = result.scalars().all()

    dec_res = await db.execute(
        select(Decision).where(Decision.requisition_id == req_id)
    )
    decision = dec_res.scalar_one_or_none()

    # Build deduplicated vendor map: prefer v2 over v1 as the "active" card.
    # Also attach full quote history (all versions) per vendor_id for the collapsible panel.
    vendor_map: dict = {}  # vendor_id -> {"active": link, "history": [link, ...]}
    for link in links:
        if not link.quotation:
            continue  # skip pending / non-submitted
        vid = link.vendor_id
        if vid not in vendor_map:
            vendor_map[vid] = {"active": link, "history": [link]}
        else:
            vendor_map[vid]["history"].append(link)
            # v2 always wins as the active card
            if link.negotiation_version > vendor_map[vid]["active"].negotiation_version:
                vendor_map[vid]["active"] = link

    # Sort each vendor's history newest-first, then calculate total offer price for sorting
    def latest_submitted_at(entry):
        dates = [
            q.submitted_at
            for lnk in entry["history"]
            for q in lnk.quotations
            if q.submitted_at
        ]
        return max(dates) if dates else None

    req_qty = float(req.quantity or 1.0)
    req_items = req.items or []

    for entry in vendor_map.values():
        entry["history"].sort(key=lambda l: l.negotiation_version, reverse=True)
        entry["total_price"] = get_entry_total_price(entry, req_qty)
        sub_dt = latest_submitted_at(entry)
        entry["submission_timestamp"] = sub_dt.timestamp() if sub_dt else 0
        link = entry.get("active")
        fd = link.quotation.form_data if (link and link.quotation and link.quotation.form_data) else {}
        try:
            entry["delivery_days"] = float(fd.get("delivery_days") or 999999)
        except (ValueError, TypeError):
            entry["delivery_days"] = 999999

        # Map itemized quotes
        q_items = fd.get("items") or []
        item_map = {}
        if q_items:
            if link and link.shortlisted_items:
                sorted_si = sorted(link.shortlisted_items, key=lambda x: x.item_index)
                for si, q_item in zip(sorted_si, q_items):
                    u_p = (
                        _safe_float(q_item.get("unit_price"))
                        or _safe_float(q_item.get("price"))
                        or _safe_float(q_item.get("rate"))
                        or 0.0
                    )
                    q_q = (
                        _safe_float(q_item.get("qty"))
                        or _safe_float(q_item.get("quantity"))
                        or 0.0
                    )
                    item_tot = _safe_float(q_item.get("total_price")) or _safe_float(q_item.get("total"))
                    total = item_tot if (item_tot is not None and item_tot > 0) else (u_p * (q_q or 1.0))
                    item_map[si.item_index] = {
                        "unit_price": u_p,
                        "qty": q_q,
                        "total": total,
                    }
            else:
                for idx, q_item in enumerate(q_items):
                    u_p = (
                        _safe_float(q_item.get("unit_price"))
                        or _safe_float(q_item.get("price"))
                        or _safe_float(q_item.get("rate"))
                        or 0.0
                    )
                    q_q = (
                        _safe_float(q_item.get("qty"))
                        or _safe_float(q_item.get("quantity"))
                        or 0.0
                    )
                    item_tot = _safe_float(q_item.get("total_price")) or _safe_float(q_item.get("total"))
                    total = item_tot if (item_tot is not None and item_tot > 0) else (u_p * (q_q or 1.0))
                    item_map[idx] = {
                        "unit_price": u_p,
                        "qty": q_q,
                        "total": total,
                    }
        elif (
            fd.get("price") is not None
            or fd.get("unit_price") is not None
            or fd.get("total_price") is not None
            or fd.get("grand_total") is not None
            or fd.get("total") is not None
        ):
            quoted_q = _safe_float(link.quotation.quoted_quantity) if (link and link.quotation) else None
            q_q = (
                quoted_q
                if quoted_q is not None and quoted_q > 0
                else (_safe_float(fd.get("qty")) or _safe_float(fd.get("quantity")) or req_qty)
            )
            u_p = (
                _safe_float(fd.get("unit_price"))
                or _safe_float(fd.get("price"))
                or _safe_float(fd.get("rate"))
            )
            tot = _safe_float(fd.get("total_price")) or _safe_float(fd.get("grand_total")) or _safe_float(fd.get("total"))
            if u_p is not None and u_p > 0:
                tot = u_p * q_q
            elif tot is not None and tot > 0:
                u_p = tot / q_q if q_q > 0 else tot
            else:
                u_p, tot = 0.0, 0.0
            item_map[0] = {
                "unit_price": u_p or 0.0,
                "qty": q_q,
                "total": tot or 0.0,
            }
        entry["item_map"] = item_map

    # Sort vendors by total price ascending (companies with least total price first).
    # Inf / missing prices are placed at the end; secondary sort by submission date desc.
    vendor_entries = sorted(
        vendor_map.values(),
        key=lambda e: (
            e["total_price"],
            -(latest_submitted_at(e).timestamp() if latest_submitted_at(e) else 0),
        ),
    )

    valid_prices = [e["total_price"] for e in vendor_entries if e["total_price"] < float("inf")]
    lowest_price = min(valid_prices) if valid_prices else None

    for idx, entry in enumerate(vendor_entries):
        entry["rank"] = idx + 1
        tp = entry["total_price"]
        if lowest_price is not None and tp < float("inf"):
            entry["is_lowest"] = (tp == lowest_price)
            delta = tp - lowest_price
            entry["delta_price"] = delta
            entry["delta_percent"] = (delta / lowest_price * 100) if lowest_price > 0 else 0
        else:
            entry["is_lowest"] = False
            entry["delta_price"] = None
            entry["delta_percent"] = None

    # Calculate lowest rate per line item across all vendors
    item_lowest_rates = {}
    num_items = len(req_items) if req_items else 1
    for idx in range(num_items):
        item_prices = []
        for entry in vendor_entries:
            im = entry.get("item_map", {})
            if idx in im and im[idx]["unit_price"] > 0:
                item_prices.append(im[idx]["unit_price"])
        if item_prices:
            item_lowest_rates[idx] = min(item_prices)

    # Flat list of active links (for the shortlist matrix, backward-compat)
    active_links = [e["active"] for e in vendor_entries]

    # Fetch letterheads
    letterheads = {}
    for slot in ["1", "2", "3", "4"]:
        url_row = await db.get(SystemSettings, f"letterhead_{slot}")
        if url_row and url_row.value:
            name_row = await db.get(SystemSettings, f"letterhead_{slot}_name")
            letterheads[slot] = name_row.value if name_row else f"Letterhead {slot}"

    return templates.TemplateResponse(
        request, "quotations/compare.html", {
            "user": user,
            "req": req,
            "links": links,
            "vendor_entries": vendor_entries,
            "active_links": active_links,
            "decision": decision,
            "letterheads": letterheads,
            "item_lowest_rates": item_lowest_rates,
        }
    )

