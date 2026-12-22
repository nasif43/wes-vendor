import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.quotations.models import Quotation
from app.requisitions.models import RequisitionVendor
from app.storage import BUCKET_NAME, upload_file
from app.utils.number_formatting import (
    amount_to_words_bangla,
    format_indian_number,
    format_quantity,
)

def _generate_quotation_pdf(form_data: dict | None, req_title: str, vendor_name: str) -> bytes | None:
    """Generate quotation PDF from form data. Returns None on failure."""
    try:
        from weasyprint import HTML
        table_html = ""
        grand_total = 0.0
        if form_data and form_data.get("items"):
            rows = []
            for item in form_data["items"]:
                qty = item.get("qty", 0)
                item_price = item.get("price", 0)
                try:
                    total = float(qty) * float(item_price)
                except (ValueError, TypeError):
                    total = 0.0
                grand_total += total
                qty_display = format_quantity(qty)
                price_display = format_indian_number(item_price)
                total_display = format_indian_number(total)
                rows.append(
                    f"<tr>"
                    f"<td style='border:1px solid #ccc;padding:6px'>{item.get('name','')}</td>"
                    f"<td style='border:1px solid #ccc;padding:6px'>{item.get('description','')}</td>"
                    f"<td style='border:1px solid #ccc;padding:6px;text-align:center'>{qty_display}</td>"
                    f"<td style='border:1px solid #ccc;padding:6px;text-align:right;font-family:monospace'>BDT {price_display}</td>"
                    f"<td style='border:1px solid #ccc;padding:6px;text-align:right;font-family:monospace;font-weight:700'>BDT {total_display}</td>"
                    f"</tr>"
                )
            table_html = (
                "<table style='border-collapse:collapse;width:100%;font-size:12px;margin-top:16px;'>"
                "<thead style='background:#e2e8f0;'><tr>"
                "<th style='border:1px solid #ccc;padding:6px;'>Item</th>"
                "<th style='border:1px solid #ccc;padding:6px;'>Description</th>"
                "<th style='border:1px solid #ccc;padding:6px;'>Qty</th>"
                "<th style='border:1px solid #ccc;padding:6px;'>Unit Price</th>"
                "<th style='border:1px solid #ccc;padding:6px;'>Total</th>"
                "</tr></thead><tbody>"
                + "".join(rows)
                + f"</tbody><tfoot><tr>"
                f"<td colspan='4' style='border:1px solid #ccc;padding:6px;text-align:right;font-weight:700;'>Grand Total:</td>"
                f"<td style='border:1px solid #ccc;padding:6px;text-align:right;font-family:monospace;font-weight:700;'>BDT {format_indian_number(grand_total)}</td>"
                f"</tr></tfoot></table>"
            )

        raw_price = (form_data or {}).get("price", grand_total)
        try:
            total_price = float(raw_price)
        except (ValueError, TypeError):
            total_price = grand_total

        delivery_days = (form_data or {}).get("delivery_days", "—")

        from datetime import datetime as _dt, timezone as _tz, timedelta as _td
        from zoneinfo import ZoneInfo
        now_utc = _dt.now(_tz.utc)
        try:
            dhaka_time = now_utc.astimezone(ZoneInfo("Asia/Dhaka"))
        except Exception:
            dhaka_time = now_utc.astimezone(_tz(_td(hours=6)))
        sub_date = dhaka_time.strftime("%B %d, %Y")
        sub_time = dhaka_time.strftime("%I:%M %p BST")

        from app.utils.terms import supplier_terms_pdf_box_html
        terms_box_html = supplier_terms_pdf_box_html("Terms &amp; Conditions")

        html_content = f"""
        <!DOCTYPE html><html>
        <head><meta charset="utf-8">
        <style>@page{{margin:40px;}} body{{font-family:'Helvetica Neue',Arial,sans-serif;color:#1a1a1a;line-height:1.5;}}
        h1{{font-size:20px;border-bottom:2px solid #333;padding-bottom:6px;margin-bottom:14px;}}
        table.meta{{width:100%;font-size:13px;margin-bottom:12px;}} table.meta td{{padding:3px 0;}}
        .pdf-footer{{margin-top:32px;font-size:11px;color:#666;border-top:1px solid #ccc;padding-top:8px;}}
        </style></head>
        <body>
        <h1>Quotation</h1>
        <table class="meta">
        <tr><td><b>Requisition:</b> {req_title}</td><td><b>Supplier:</b> {vendor_name}</td></tr>
        <tr><td><b>Total Price:</b> BDT {format_indian_number(total_price)}</td><td><b>Delivery:</b> {delivery_days} days</td></tr>
        <tr><td colspan="2"><b>Amount in Words:</b> {amount_to_words_bangla(total_price)}</td></tr>
        </table>
        {table_html}
        {terms_box_html}
        <div class="pdf-footer">
            Submitted by: <b>{vendor_name}</b> | Date: <b>{sub_date}</b> | Time: <b>{sub_time}</b> | Wener Supplier Platform
        </div>
        </body></html>
        """
        return HTML(string=html_content).write_pdf()
    except Exception as exc:
        import logging
        logging.getLogger(__name__).warning("PDF generation failed: %s", exc)
        return None

router = APIRouter()


@router.get("/{token}", response_class=HTMLResponse)
async def vendor_quote_form(
    request: Request,
    token: str,
    db: AsyncSession = Depends(get_db),
):
    from app.main import templates

    result = await db.execute(
        select(RequisitionVendor).where(RequisitionVendor.unique_link_token == token)
    )
    link = result.scalar_one_or_none()
    if not link:
        return templates.TemplateResponse(
            request, "quotations/vendor_invalid.html", status_code=404
        )
        
    supplier_items = None  # None means show all items
    if link.shortlisted_items:
        from app.requisitions.models import ShortlistedItem
        supplier_items = []
        req_items = link.requisition.items or [] if link.requisition else []
        for si in sorted(link.shortlisted_items, key=lambda x: x.item_index):
            if si.item_index < len(req_items):
                item = dict(req_items[si.item_index])
                item['shortlisted_qty'] = float(si.shortlisted_qty)
                item['original_index'] = si.item_index
                supplier_items.append(item)

    # Already-submitted suppliers always see confirmation page (even after award/close)
    if link.quotation:
        return templates.TemplateResponse(
            request,
            "quotations/vendor_thanks.html",
            {"vendor": link.vendor, "req": link.requisition, "supplier_items": supplier_items},
        )

    req_status_val = (
        link.requisition.status.value
        if (link.requisition and hasattr(link.requisition.status, "value"))
        else str(link.requisition.status or "") if link.requisition else ""
    )
    if req_status_val in (
        "cancelled", "rejected", "closed", "awarded",
        "work_order_issued", "receiving", "received", "submitted",
    ):
        return templates.TemplateResponse(
            request, "quotations/vendor_invalid.html", status_code=403
        )

    if link.status == 'cancelled':
        return templates.TemplateResponse(
            request, "quotations/vendor_invalid.html", status_code=403
        )

    return templates.TemplateResponse(
        request,
        "quotations/vendor_form.html",
        {"link": link, "vendor": link.vendor, "req": link.requisition, "token": token, "supplier_items": supplier_items},
    )


@router.post("/{token}", response_class=HTMLResponse)
async def submit_quotation(
    request: Request,
    token: str,
    submission_type: str = Form(...),
    price: str = Form(""),
    currency: str = Form("BDT"),
    delivery_days: str = Form(""),
    payment_terms: str = Form(""),
    warranty: str = Form(""),
    notes: str = Form(""),
    quoted_quantity: str = Form(""),
    quote_image: UploadFile = File(None),
    company_name: str = Form(""),
    contact_person: str = Form(""),
    phone: str = Form(""),
    contact_email: str = Form(""),
    db: AsyncSession = Depends(get_db),
):
    from app.main import templates
    req_form = await request.form()

    result = await db.execute(
        select(RequisitionVendor).where(RequisitionVendor.unique_link_token == token)
    )
    link = result.scalar_one_or_none()
    if not link:
        return templates.TemplateResponse(
            request, "quotations/vendor_invalid.html", status_code=404
        )
        
    if link.quotation:
        return RedirectResponse(url=f"/vendor-quote/{token}", status_code=303)

    req_status_val = (
        link.requisition.status.value
        if (link.requisition and hasattr(link.requisition.status, "value"))
        else str(link.requisition.status or "") if link.requisition else ""
    )
    if req_status_val in (
        "cancelled", "rejected", "closed", "awarded",
        "work_order_issued", "receiving", "received", "submitted",
    ):
        return templates.TemplateResponse(
            request, "quotations/vendor_invalid.html", status_code=403
        )
        
    if link.status == 'cancelled':
        return templates.TemplateResponse(
            request, "quotations/vendor_invalid.html", status_code=403
        )

    if link.vendor and link.vendor.is_temporary:
        if not company_name or not contact_person or not phone or not contact_email:
            return templates.TemplateResponse(
                request,
                "quotations/vendor_form.html",
                {
                    "link": link,
                    "vendor": link.vendor,
                    "req": link.requisition,
                    "token": token,
                    "error": "All contact details (Company Name, Contact Person, Phone, Email) are required.",
                },
                status_code=400,
            )
        link.vendor.company_name = company_name
        link.vendor.contact_person = contact_person
        link.vendor.phone = phone
        link.vendor.contact_email = contact_email
        link.vendor.is_temporary = False  # They've identified themselves — no longer unlisted
        await db.flush()

    image_url = None
    if quote_image and quote_image.filename:
        contents = await quote_image.read()
        if len(contents) > 0:
            ext = quote_image.filename.split(".")[-1] if "." in (quote_image.filename or "") else "jpg"
            remote_path = f"quotations/{link.id}/{uuid.uuid4()}.{ext}"
            content_type = quote_image.content_type or "image/jpeg"
            image_url = await upload_file(BUCKET_NAME, remote_path, contents, content_type)

    if not image_url and (not link.quotation or not link.quotation.image_url):
        return templates.TemplateResponse(
            request,
            "quotations/vendor_form.html",
            {
                "link": link,
                "vendor": link.vendor,
                "req": link.requisition,
                "token": token,
                "error": "দরপত্রের ছবি বা ডকুমেন্ট আপলোড করা বাধ্যতামূলক (Quote image or document is mandatory).",
            },
            status_code=400,
        )

    form_data = None
    if submission_type == "form":
        item_prices = req_form.getlist("item_price[]")
        item_original_indices = req_form.getlist("item_original_index[]")
        items = []
        if item_prices and link.requisition and link.requisition.items:
            req_items = link.requisition.items
            if link.shortlisted_items:
                # only the shortlisted items are shown
                shortlisted_sorted = sorted(link.shortlisted_items, key=lambda x: x.item_index)
                visible_items = [
                    req_items[si.item_index] 
                    for si in shortlisted_sorted 
                    if si.item_index < len(req_items)
                ]
                for si, item, p in zip(shortlisted_sorted, visible_items, item_prices):
                    items.append({
                        "name": item.get("name"),
                        "description": item.get("description"),
                        "qty": float(si.shortlisted_qty) if si.shortlisted_qty is not None else item.get("qty"),
                        "price": float(p) if p else 0.0
                    })
            else:
                # all items shown
                for item, p in zip(req_items, item_prices):
                    items.append({
                        "name": item.get("name"),
                        "description": item.get("description"),
                        "qty": item.get("qty"),
                        "price": float(p) if p else 0.0
                    })
        
        form_data = {
            "price": price,
            "items": items,
            "currency": "BDT",  # Locked globally to BDT
            "delivery_days": delivery_days,
            "payment_terms": payment_terms or None,
            "warranty": warranty or None,
        }

    quote_ver = 2 if link.negotiation_version == 2 else 1

    # Parse optional quoted quantity
    quoted_qty = None
    if quoted_quantity:
        try:
            quoted_qty = float(quoted_quantity)
            if quoted_qty <= 0:
                quoted_qty = None
        except (ValueError, TypeError):
            quoted_qty = None

    quotation = Quotation(
        requisition_vendor_id=link.id,
        submission_type=submission_type,
        image_url=image_url,
        form_data=form_data,
        notes=notes or None,
        quote_version=quote_ver,
        quoted_quantity=quoted_qty,
    )
    from sqlalchemy.exc import IntegrityError
    try:
        db.add(quotation)
        link.status = "submitted"
        if link.requisition:
            from app.requisitions.models import RequisitionStatus
            if link.requisition.status in (RequisitionStatus.DRAFT, RequisitionStatus.NEW):
                from app.requisitions.service import transition_requisition_status
                await transition_requisition_status(
                    db,
                    requisition=link.requisition,
                    target_status=RequisitionStatus.IN_PROGRESS,
                    actor=None,
                    action_name="QUOTATION_RECEIVED",
                    notes=f"Quotation submitted by supplier {link.vendor.company_name if link.vendor else 'Supplier'}",
                )
        await db.flush()
    except IntegrityError:
        await db.rollback()
        return RedirectResponse(url=f"/vendor-quote/{token}", status_code=303)

    # ── Audit log for Quotation Submission ─────────────────────────────────────
    from app.audit.models import AuditLog
    vendor_display = link.vendor.company_name if link.vendor else "Supplier"
    vendor_email = link.vendor.contact_email if link.vendor else "vendor@external"
    db.add(
        AuditLog(
            actor_name=vendor_display,
            actor_email=vendor_email,
            actor_role="vendor",
            action="QUOTATION_SUBMITTED",
            entity_type="quotation",
            entity_id=quotation.id,
            entity_label=link.requisition.title if link.requisition else "Quotation",
            notes=f"Quotation ({submission_type}) submitted by {vendor_display} for Requisition #{link.requisition_id}",
        )
    )
    await db.flush()



    # Send notification emails & companion SMS
    try:
        from app.email.resend import build_submission_notification, build_submission_confirmation, send_batch
        from app.sms.rml import (
            build_submission_confirmation_sms,
            build_submission_notification_sms,
            send_sms_batch,
        )
        email_params = []
        sms_params = []
        base_url = str(request.base_url).rstrip("/")
        quote_pdf_url = f"{base_url}/vendor-quote/{token}/quote.pdf"

        # Generate PDF for attachments
        pdf_bytes = _generate_quotation_pdf(
            form_data,
            req_title=link.requisition.title if link.requisition else "Quotation",
            vendor_name=link.vendor.company_name if link.vendor else "Supplier",
        )

        req_ref = link.requisition.reference_code if (link.requisition and hasattr(link.requisition, "reference_code")) else ""

        if link.requisition and link.requisition.creator:
            view_url = f"{base_url}/quotations/detail/{link.id}"
            compare_url = f"{base_url}/quotations/compare/{link.requisition_id}" if link.requisition_id else None
            
            is_blind = False
            if hasattr(link.requisition.creator, "is_procurement_blind"):
                is_blind = link.requisition.creator.is_procurement_blind
                
            if link.requisition.creator.email:
                notification_payloads = await build_submission_notification(
                    to=link.requisition.creator.email,
                    vendor_name=link.vendor.company_name if link.vendor else "Supplier",
                    requisition_title=link.requisition.title,
                    view_url=view_url,
                    pdf_bytes=pdf_bytes,
                    is_blind=is_blind,
                    compare_url=compare_url,
                    requisition_ref=req_ref,
                    officer_user=link.requisition.creator,
                )
                email_params.extend(notification_payloads)

            sms_params.extend(
                await build_submission_notification_sms(
                    to_phone=getattr(link.requisition.creator, "phone", None),
                    vendor_name=link.vendor.company_name if link.vendor else "Supplier",
                    requisition_title=link.requisition.title,
                    view_url=view_url,
                    quote_pdf_url=quote_pdf_url,
                    is_blind=is_blind,
                    compare_url=compare_url,
                    requisition_ref=req_ref,
                    officer_user=link.requisition.creator,
                )
            )

        if link.vendor:
            if link.vendor.contact_email:
                email_params.append(
                    await build_submission_confirmation(
                        to=link.vendor.contact_email,
                        vendor_name=link.vendor.contact_person or link.vendor.company_name,
                        requisition_title=link.requisition.title if link.requisition else "Quotation",
                        pdf_bytes=pdf_bytes,
                        company_name=link.vendor.company_name if link.vendor else None,
                        contact_person=link.vendor.contact_person if link.vendor else None,
                        requisition_ref=req_ref,
                        for_user=link.requisition.creator if link.requisition else None,
                    )
                )
            sms_params.extend(
                await build_submission_confirmation_sms(
                    to_phone=link.vendor.phone,
                    vendor_name=link.vendor.contact_person or link.vendor.company_name,
                    requisition_title=link.requisition.title if link.requisition else "Quotation",
                    quote_pdf_url=quote_pdf_url,
                    company_name=link.vendor.company_name if link.vendor else None,
                    contact_person=link.vendor.contact_person if link.vendor else None,
                    requisition_ref=req_ref,
                )
            )

        if email_params:
            await send_batch(email_params)
        if sms_params:
            await send_sms_batch(sms_params)
    except Exception as e:
        import logging
        logging.getLogger(__name__).exception("Failed to send submission emails/SMS: %s", e)

    await db.commit()
    return RedirectResponse(url=f"/vendor-quote/{token}", status_code=303)


@router.get("/{token}/rfq.pdf")
async def vendor_rfq_pdf(
    token: str,
    db: AsyncSession = Depends(get_db),
):
    """Token-authenticated RFQ PDF download for suppliers (used in SMS & portal links)."""
    from datetime import UTC, datetime
    from sqlalchemy.orm import selectinload
    from app.reports.pdf_service import generate_rfq_pdf

    result = await db.execute(
        select(RequisitionVendor)
        .options(
            selectinload(RequisitionVendor.vendor),
            selectinload(RequisitionVendor.requisition),
            selectinload(RequisitionVendor.shortlisted_items),
        )
        .where(RequisitionVendor.unique_link_token == token)
    )
    link = result.scalar_one_or_none()
    if not link or not link.requisition:
        raise HTTPException(status_code=404, detail="RFQ document not found")
    if link.status == "cancelled" or link.requisition.status in ("cancelled", "rejected"):
        raise HTTPException(status_code=403, detail="This RFQ has been cancelled")

    req = link.requisition
    vendor_name = link.vendor.company_name if link.vendor else "Supplier"

    items_for_pdf = req.items or []
    if link.shortlisted_items:
        items_for_pdf = []
        for s_item in link.shortlisted_items:
            desc = ""
            if req.items and 0 <= s_item.item_index < len(req.items):
                desc = req.items[s_item.item_index].get("description", "")
            items_for_pdf.append({
                "name": s_item.item_name,
                "description": desc,
                "shortlisted_qty": s_item.shortlisted_qty,
                "qty": s_item.shortlisted_qty,
            })

    issuer_name = (
        (req.creator.full_name or req.creator.username)
        if getattr(req, "creator", None)
        else "Procurement"
    )
    pdf_bytes = generate_rfq_pdf(
        req,
        vendor_name,
        items_for_pdf,
        issuer_name=issuer_name,
        issued_at=link.link_sent_at or link.created_at or datetime.now(UTC),
    )
    if not pdf_bytes:
        raise HTTPException(status_code=500, detail="Could not generate RFQ PDF")

    filename = f"RFQ_{req.reference_code}.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{filename}"'},
    )


@router.get("/{token}/quote.pdf")
async def vendor_submitted_quote_pdf(
    token: str,
    db: AsyncSession = Depends(get_db),
):
    """Token-authenticated PDF of the supplier's submitted quotation copy."""
    from sqlalchemy.orm import selectinload

    result = await db.execute(
        select(RequisitionVendor)
        .options(
            selectinload(RequisitionVendor.vendor),
            selectinload(RequisitionVendor.requisition),
            selectinload(RequisitionVendor.quotations),
        )
        .where(RequisitionVendor.unique_link_token == token)
    )
    link = result.scalar_one_or_none()
    if not link or not link.quotation:
        raise HTTPException(status_code=404, detail="Submitted quotation not found")

    req_title = link.requisition.title if link.requisition else "Quotation"
    vendor_name = link.vendor.company_name if link.vendor else "Supplier"
    pdf_bytes = _generate_quotation_pdf(
        link.quotation.form_data or {},
        req_title=req_title,
        vendor_name=vendor_name,
    )
    if not pdf_bytes:
        raise HTTPException(status_code=500, detail="Could not generate quotation PDF")

    safe_vendor = vendor_name.replace(" ", "_")
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="Quotation_{safe_vendor}.pdf"'},
    )


@router.get("/{token}/work-order.pdf")
async def vendor_work_order_pdf(
    token: str,
    db: AsyncSession = Depends(get_db),
):
    """Token-authenticated Work Order PDF download for the awarded supplier."""
    from sqlalchemy.orm import selectinload
    from app.work_orders.models import WorkOrder
    from app.work_orders.service import generate_work_order_pdf
    from app.settings.models import SystemSettings

    result = await db.execute(
        select(RequisitionVendor)
        .options(
            selectinload(RequisitionVendor.vendor),
            selectinload(RequisitionVendor.requisition),
            selectinload(RequisitionVendor.quotations),
        )
        .where(RequisitionVendor.unique_link_token == token)
    )
    link = result.scalar_one_or_none()
    if not link:
        raise HTTPException(status_code=404, detail="Link not found")

    wo_res = await db.execute(
        select(WorkOrder)
        .where(
            WorkOrder.requisition_vendor_id == link.id,
            WorkOrder.status != "draft",
        )
        .order_by(WorkOrder.issued_at.desc())
    )
    wo = wo_res.scalars().first()
    if not wo:
        raise HTTPException(status_code=404, detail="Work order not issued yet")

    from app.settings.letterheads import resolve_letterhead
    _, letterhead_url, top_mm, bottom_mm = await resolve_letterhead(db, wo.letterhead_slot)
    if link.quotation and link.quotation.form_data:
        wo._quotation_data = link.quotation.form_data

    pdf_bytes = await generate_work_order_pdf(wo, letterhead_url, top_mm=top_mm, bottom_mm=bottom_mm)
    if not pdf_bytes:
        raise HTTPException(status_code=500, detail="Could not generate work order PDF")

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="WorkOrder_{wo.id[:8].upper()}.pdf"'},
    )
