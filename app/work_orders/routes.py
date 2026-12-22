"""
Work Order routes.
- Procurement issues work orders to winning suppliers (manual 2-step flow)
- Supports Draft Work Orders & read-only PO PDF previews across all official company letterheads
- Management can view work orders
- Work order PDF generated on issuance with selected or active default letterhead
"""
import logging
import os
import uuid as _uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import UserProfile, UserRole
from app.database import get_db
from app.dependencies import get_current_user
from app.settings.letterheads import (
    get_active_letterhead_key,
    get_all_letterheads,
    get_letterhead_choices,
    get_letterhead_display_name,
    resolve_letterhead,
)
from app.work_orders.models import WorkOrder
from app.work_orders.service import generate_work_order_pdf, send_work_order_email

logger = logging.getLogger(__name__)
router = APIRouter()


@router.get("", response_class=HTMLResponse)
async def list_work_orders(
    request: Request,
    search: str = "",
    user: UserProfile = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    from app.main import templates
    from app.requisitions.models import Requisition
    from app.vendors.models import Vendor

    stmt = (
        select(WorkOrder)
        .outerjoin(WorkOrder.requisition)
        .outerjoin(WorkOrder.vendor)
        .order_by(WorkOrder.issued_at.desc())
    )
    if not (user.can_see_all_requisitions or user.is_procurement):
        stmt = stmt.where(WorkOrder.issued_by == user.id)

    if search:
        clean = search.strip().removeprefix("WO-").removeprefix("wo-").removeprefix("REQ-").removeprefix("req-")
        stmt = stmt.where(
            or_(
                WorkOrder.id.ilike(f"%{clean}%"),
                WorkOrder.requisition_id.ilike(f"%{clean}%"),
                Requisition.title.ilike(f"%{search}%"),
                Vendor.company_name.ilike(f"%{search}%"),
            )
        )

    result = await db.execute(stmt)
    work_orders = result.scalars().all()
    letterheads = await get_letterhead_choices(db)
    active_letterhead_slot = await get_active_letterhead_key(db)
    return templates.TemplateResponse(
        request,
        "work_orders/list.html",
        {
            "user": user,
            "work_orders": work_orders,
            "search": search,
            "letterheads": letterheads,
            "active_letterhead_slot": active_letterhead_slot,
        },
    )


@router.get("/preview-sample")
async def preview_sample_work_order_pdf(
    letterhead_slot: str | None = None,
    user: UserProfile = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Render a read-only sample Draft PO PDF on any official letterhead for visual inspection.

    Zero DB writes, zero emails, zero SMS.
    """
    from types import SimpleNamespace

    resolved_key, letterhead_url, top_mm, bottom_mm = await resolve_letterhead(db, letterhead_slot)

    sample_req = SimpleNamespace(
        id="sample01-0000-0000-0000-000000000000",
        title="Sample Purchase Order (Letterhead Verification)",
        unit="Set",
    )
    sample_vendor = SimpleNamespace(
        company_name="Sample Supplier Co. Ltd.",
        contact_person="Authorized Representative",
        phone="+880 1700-000000",
        contact_email="supplier@example.com",
    )
    sample_quote = {
        "items": [
            {
                "name": "BLDC Circle Cutting Die (Complete Set)",
                "description": "Bearing metal diameter 132mm, industrial tooling grade",
                "qty": 2,
                "unit": "Set",
                "price": 40000,
            },
            {
                "name": "Switch Socket 10pcs Inner Box",
                "description": "350 GSM Art Card, 4-color offset print with matte lamination",
                "qty": 5000,
                "unit": "Pcs",
                "price": 8.5,
            },
            {
                "name": "Master Carton (5-Ply Corrugated)",
                "description": "Export quality kraft paper, black flexo print both sides",
                "qty": 250,
                "unit": "Pcs",
                "price": 62,
            },
        ],
        "delivery_days": "15",
        "payment_terms": "50% advance on PO confirmation, 50% after QC delivery",
        "warranty": "Standard manufacturing warranty",
        "notes": "Sample preview generated to verify letterhead header, watermark, and footer clearance.",
    }
    proxy = SimpleNamespace(
        id="sample01",
        reference_code="WO-SAMPLE01",
        issued_at=datetime.now(UTC),
        status="draft",
        notes=None,
        requisition=sample_req,
        vendor=sample_vendor,
        requisition_vendor=None,
        _quotation_data=sample_quote,
    )

    pdf_bytes = await generate_work_order_pdf(proxy, letterhead_url, top_mm=top_mm, bottom_mm=bottom_mm)
    if not pdf_bytes:
        raise HTTPException(status_code=500, detail="Failed to render sample work order PDF")

    fname = f"Sample_PO_{resolved_key or 'plain'}.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'inline; filename="{fname}"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/preview/{req_id}/{rv_id}")
async def preview_work_order_pdf(
    req_id: str,
    rv_id: str,
    letterhead_slot: str | None = None,
    user: UserProfile = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Read-only preview of a real Work Order PDF on the chosen letterhead before issuing.

    Does NOT create a DB record, change requisition status, or send any email/SMS.
    """
    from types import SimpleNamespace
    from app.requisitions.models import Requisition, RequisitionVendor

    if not (user.is_procurement or user.has_management_authority or user.role == UserRole.ADMIN):
        raise HTTPException(status_code=403, detail="Permission denied")

    req_result = await db.execute(select(Requisition).where(Requisition.id == req_id))
    req = req_result.scalar_one_or_none()
    if not req:
        raise HTTPException(status_code=404, detail="Requisition not found")
    if not (user.can_see_all_requisitions or req.created_by == user.id):
        raise HTTPException(status_code=403, detail="Permission denied")

    rv_result = await db.execute(select(RequisitionVendor).where(RequisitionVendor.id == rv_id))
    rv = rv_result.scalar_one_or_none()
    if not rv or rv.requisition_id != req_id:
        raise HTTPException(status_code=404, detail="Supplier link not found")

    # Enforce strict blind pricing invariant for procurement roles pre-award
    req_status_str = req.status.value if hasattr(req.status, "value") else str(req.status or "")
    is_post_award = req_status_str in ("awarded", "work_order_issued", "receiving", "received", "closed")
    if user.is_procurement_blind and not is_post_award:
        raise HTTPException(status_code=403, detail="Quotation pricing is hidden until award is finalized")

    resolved_key, letterhead_url, top_mm, bottom_mm = await resolve_letterhead(db, letterhead_slot)
    proxy = SimpleNamespace(
        id="draft000",
        reference_code=f"WO-{req.id[:8].upper()}",
        issued_at=datetime.now(UTC),
        status="draft",
        notes=None,
        requisition=req,
        vendor=rv.vendor,
        requisition_vendor=rv,
        _quotation_data=(rv.quotation.form_data if rv.quotation and rv.quotation.form_data else None),
    )

    pdf_bytes = await generate_work_order_pdf(proxy, letterhead_url, top_mm=top_mm, bottom_mm=bottom_mm)
    if not pdf_bytes:
        raise HTTPException(status_code=500, detail="Failed to generate preview PDF")

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'inline; filename="Draft_PO_{req.id[:8].upper()}_{resolved_key or "plain"}.pdf"',
            "Cache-Control": "no-store",
        },
    )


@router.post("/draft/{req_id}/{rv_id}")
async def save_draft_work_order(
    req_id: str,
    rv_id: str,
    notes: str = Form(""),
    letterhead_slot: str = Form(None),
    user: UserProfile = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Save a Draft Work Order locally for review & letterhead verification.

    Does NOT transition the requisition, and sends ZERO emails or SMS.
    """
    from app.audit.service import log_action
    from app.requisitions.models import Requisition, RequisitionStatus, RequisitionVendor

    if not (user.is_procurement or user.role == UserRole.ADMIN):
        return RedirectResponse(
            url=f"/requisitions/{req_id}?error=Only+Procurement+can+create+draft+work+orders",
            status_code=303,
        )

    req = (await db.execute(select(Requisition).where(Requisition.id == req_id))).scalar_one_or_none()
    if not req:
        return RedirectResponse(url="/requisitions", status_code=303)
    if not (user.can_see_all_requisitions or req.created_by == user.id):
        return RedirectResponse(url=f"/requisitions/{req_id}?error=Permission+denied", status_code=303)
    if req.status in (RequisitionStatus.CANCELLED, RequisitionStatus.REJECTED, RequisitionStatus.CLOSED):
        return RedirectResponse(
            url=f"/requisitions/{req_id}?error=Cannot+draft+work+order+on+a+{req.status.value}+requisition",
            status_code=303,
        )

    rv = (await db.execute(select(RequisitionVendor).where(RequisitionVendor.id == rv_id))).scalar_one_or_none()
    if not rv or rv.requisition_id != req_id:
        return RedirectResponse(url=f"/requisitions/{req_id}?error=Supplier+link+not+found", status_code=303)

    from app.decisions.models import Decision
    decision = (await db.execute(select(Decision).where(Decision.requisition_id == req_id))).scalar_one_or_none()
    if not decision or decision.winning_vendor_id != rv.vendor_id:
        return RedirectResponse(
            url=f"/requisitions/{req_id}?error=Work+orders+can+only+be+drafted+for+selected+award+winners",
            status_code=303,
        )

    # Reject if already issued
    issued_existing = (
        await db.execute(
            select(WorkOrder).where(
                WorkOrder.requisition_id == req_id,
                WorkOrder.vendor_id == rv.vendor_id,
                WorkOrder.status != "draft",
            )
        )
    ).scalars().first()
    if issued_existing:
        return RedirectResponse(
            url=f"/requisitions/{req_id}?error=Work+order+already+issued+for+this+supplier",
            status_code=303,
        )

    resolved_key, letterhead_url, top_mm, bottom_mm = await resolve_letterhead(db, letterhead_slot)

    # Reuse existing draft for same supplier if present
    wo = (
        await db.execute(
            select(WorkOrder).where(
                WorkOrder.requisition_id == req_id,
                WorkOrder.vendor_id == rv.vendor_id,
                WorkOrder.status == "draft",
            )
        )
    ).scalars().first()

    if wo:
        wo.letterhead_slot = resolved_key
        wo.requisition_vendor_id = rv_id
        wo.notes = notes or wo.notes
        wo.pdf_url = None
    else:
        wo = WorkOrder(
            requisition_id=req_id,
            vendor_id=rv.vendor_id,
            requisition_vendor_id=rv_id,
            issued_by=user.id,
            issued_at=datetime.now(UTC),
            letterhead_slot=resolved_key,
            notes=notes or None,
            status="draft",
        )
        db.add(wo)
        await db.flush()

    if rv.quotation and rv.quotation.form_data:
        wo._quotation_data = rv.quotation.form_data

    try:
        pdf_bytes = await generate_work_order_pdf(wo, letterhead_url, top_mm=top_mm, bottom_mm=bottom_mm)
        if pdf_bytes:
            from app.storage import BUCKET_NAME, upload_file
            remote_path = f"work_orders/{wo.id}/draft_{_uuid.uuid4()}.pdf"
            url = await upload_file(BUCKET_NAME, remote_path, pdf_bytes, "application/pdf")
            if url:
                wo.pdf_url = url
    except Exception:
        logger.exception("Failed to render draft work order PDF for WO %s", wo.id)

    await log_action(
        db,
        actor=user,
        action="WORK_ORDER_DRAFT_SAVED",
        entity_type="work_order",
        entity_id=wo.id,
        entity_label=f"Draft WO for {rv.vendor.company_name if rv.vendor else rv.vendor_id}",
        notes=f"Draft saved with letterhead '{resolved_key or 'plain'}' (no email/SMS sent).",
    )
    await db.commit()
    return RedirectResponse(url=f"/work-orders/{wo.id}?success=Draft+work+order+saved+(no+email+or+SMS+sent)", status_code=303)


@router.post("/issue/{req_id}/{rv_id}")
async def issue_work_order(
    request: Request,
    req_id: str,
    rv_id: str,
    notes: str = Form(""),
    letterhead_slot: str = Form(None),
    user: UserProfile = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Issue a work order for a winning supplier (requisition_vendor link).

    Called by Procurement after management selects winner.
    Promotes an existing draft WO if present, generates final PDF with the
    selected or active default letterhead, and emails/SMSs it to the supplier.
    """
    if not (user.is_procurement or user.role == UserRole.ADMIN):
        return RedirectResponse(
            url=f"/requisitions/{req_id}?error=Only+Procurement+can+issue+work+orders",
            status_code=303,
        )

    from app.audit.service import log_action
    from app.decisions.models import Decision
    from app.requisitions.models import Requisition, RequisitionStatus, RequisitionVendor
    from app.requisitions.service import transition_requisition_status

    req_result = await db.execute(select(Requisition).where(Requisition.id == req_id))
    req = req_result.scalar_one_or_none()
    if not req:
        return RedirectResponse(url="/requisitions", status_code=303)
    if not (user.can_see_all_requisitions or req.created_by == user.id):
        return RedirectResponse(url=f"/requisitions/{req_id}?error=Permission+denied", status_code=303)
    if req.status in (RequisitionStatus.CANCELLED, RequisitionStatus.REJECTED, RequisitionStatus.CLOSED):
        return RedirectResponse(
            url=f"/requisitions/{req_id}?error=Cannot+issue+work+order+on+a+{req.status.value}+requisition",
            status_code=303,
        )

    rv_result = await db.execute(select(RequisitionVendor).where(RequisitionVendor.id == rv_id))
    rv = rv_result.scalar_one_or_none()
    if not rv or rv.requisition_id != req_id:
        return RedirectResponse(url=f"/requisitions/{req_id}?error=Supplier+link+not+found", status_code=303)

    decision_res = await db.execute(select(Decision).where(Decision.requisition_id == req_id))
    decision = decision_res.scalar_one_or_none()
    if not decision or decision.winning_vendor_id != rv.vendor_id:
        return RedirectResponse(
            url=f"/requisitions/{req_id}?error=Work+orders+can+only+be+issued+to+selected+award+winners",
            status_code=303,
        )

    # Check if a NON-draft WO already issued for this supplier on this requisition (covers v1 + v2 links)
    existing = await db.execute(
        select(WorkOrder).where(
            WorkOrder.status != "draft",
            (WorkOrder.requisition_vendor_id == rv_id)
            | ((WorkOrder.requisition_id == req_id) & (WorkOrder.vendor_id == rv.vendor_id)),
        )
    )
    if existing.scalars().first():
        return RedirectResponse(
            url=f"/requisitions/{req_id}?error=Work+order+already+issued+for+this+supplier",
            status_code=303,
        )

    # Check for existing draft to promote instead of creating a duplicate row
    draft_wo = (
        await db.execute(
            select(WorkOrder).where(
                WorkOrder.requisition_id == req_id,
                WorkOrder.vendor_id == rv.vendor_id,
                WorkOrder.status == "draft",
            )
        )
    ).scalars().first()

    # Resolve selected letterhead (or fall back to active_letterhead / Wener Trading Co.)
    slot_input = letterhead_slot or (draft_wo.letterhead_slot if draft_wo else None)
    resolved_key, letterhead_url, top_mm, bottom_mm = await resolve_letterhead(db, slot_input)

    now_utc = datetime.now(UTC)
    if draft_wo:
        wo = draft_wo
        wo.requisition_vendor_id = rv_id
        wo.issued_by = user.id
        wo.issued_at = now_utc
        wo.delivery_started_at = now_utc
        wo.letterhead_slot = resolved_key
        if notes:
            wo.notes = notes
        wo.status = "issued"
    else:
        wo = WorkOrder(
            requisition_id=req_id,
            vendor_id=rv.vendor_id,
            requisition_vendor_id=rv_id,
            issued_by=user.id,
            issued_at=now_utc,
            delivery_started_at=now_utc,
            letterhead_slot=resolved_key,
            notes=notes or None,
            status="issued",
        )
        db.add(wo)
    await db.flush()

    if rv and rv.quotation and rv.quotation.form_data:
        wo._quotation_data = rv.quotation.form_data

    # Generate final official PDF (no draft banner because status == 'issued')
    pdf_bytes = None
    try:
        pdf_bytes = await generate_work_order_pdf(wo, letterhead_url, top_mm=top_mm, bottom_mm=bottom_mm)
        if pdf_bytes:
            from app.storage import BUCKET_NAME, upload_file
            remote_path = f"work_orders/{wo.id}/{_uuid.uuid4()}.pdf"
            url = await upload_file(BUCKET_NAME, remote_path, pdf_bytes, "application/pdf")
            if url:
                wo.pdf_url = url
    except Exception:
        logger.exception("Failed to generate work order PDF for WO %s", wo.id)

    req_result = await db.execute(select(Requisition).where(Requisition.id == req_id))
    req = req_result.scalar_one_or_none()
    if req and req.status == RequisitionStatus.AWARDED:
        await transition_requisition_status(
            db,
            requisition=req,
            target_status=RequisitionStatus.WORK_ORDER_ISSUED,
            actor=user,
            action_name="WORK_ORDER_ISSUED",
            notes=f"Work order issued to {rv.vendor.company_name} by {user.full_name} (letterhead: {resolved_key or 'plain'})",
        )

    await log_action(
        db,
        actor=user,
        action="WORK_ORDER_ISSUED",
        entity_type="work_order",
        entity_id=wo.id,
        entity_label=f"WO for {rv.vendor.company_name if rv.vendor else rv.vendor_id}",
        notes=f"Work order issued for requisition #{req_id}",
    )

    await db.flush()
    await db.commit()

    # Send email + companion SMS (after commit so WO has all data)
    email_sent = False
    if pdf_bytes and rv.vendor and (rv.vendor.contact_email or rv.vendor.phone):
        try:
            base_url = str(request.base_url).rstrip("/")
            wo_pdf_link = f"{base_url}/vendor-quote/{rv.unique_link_token}/work-order.pdf"
            email_sent = await send_work_order_email(wo, pdf_bytes, pdf_url=wo_pdf_link)
        except Exception:
            logger.exception("Failed to email/SMS work order for WO %s", wo.id)

    if email_sent:
        result_message = "Work+order+issued+and+emailed"
    elif pdf_bytes:
        result_message = "Work+order+issued,+but+email+delivery+failed"
    else:
        result_message = "Work+order+issued,+but+PDF+generation+failed"

    return RedirectResponse(
        url=(
            f"/requisitions/{req_id}?success={result_message}"
            if email_sent
            else f"/requisitions/{req_id}?error={result_message}"
        ),
        status_code=303,
    )


@router.get("/{wo_id}", response_class=HTMLResponse)
async def view_work_order(
    request: Request,
    wo_id: str,
    user: UserProfile = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    from app.main import templates

    result = await db.execute(select(WorkOrder).where(WorkOrder.id == wo_id))
    wo = result.scalar_one_or_none()
    if not wo:
        return RedirectResponse(url="/work-orders", status_code=303)
    if not (user.can_see_all_requisitions or user.is_procurement or wo.issued_by == user.id):
        return RedirectResponse(url="/work-orders?error=Permission+denied", status_code=303)
    quote_data = None
    if wo.requisition_vendor and wo.requisition_vendor.quotation:
        quote_data = wo.requisition_vendor.quotation.form_data
    letterheads = await get_letterhead_choices(db)
    resolved_key, _, _, _ = await resolve_letterhead(db, wo.letterhead_slot)
    letterhead_label = await get_letterhead_display_name(db, wo.letterhead_slot)
    return templates.TemplateResponse(
        request,
        "work_orders/detail.html",
        {
            "user": user,
            "wo": wo,
            "quote_data": quote_data,
            "letterheads": letterheads,
            "selected_letterhead_slot": resolved_key,
            "letterhead_label": letterhead_label,
        },
    )


@router.post("/{wo_id}/letterhead")
async def update_draft_work_order_letterhead(
    wo_id: str,
    letterhead_slot: str = Form(""),
    notes: str = Form(None),
    user: UserProfile = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Switch the letterhead (and optional notes) on a draft work order and regenerate its preview PDF."""
    if not (user.is_procurement or user.role == UserRole.ADMIN):
        return RedirectResponse(url=f"/work-orders/{wo_id}?error=Permission+denied", status_code=303)

    wo = (await db.execute(select(WorkOrder).where(WorkOrder.id == wo_id))).scalar_one_or_none()
    if not wo:
        return RedirectResponse(url="/work-orders", status_code=303)
    if wo.status != "draft":
        return RedirectResponse(url=f"/work-orders/{wo_id}?error=Only+draft+work+orders+can+be+modified", status_code=303)

    resolved_key, letterhead_url, top_mm, bottom_mm = await resolve_letterhead(db, letterhead_slot)
    wo.letterhead_slot = resolved_key
    if notes is not None:
        wo.notes = notes.strip() or None

    try:
        pdf_bytes = await generate_work_order_pdf(wo, letterhead_url, top_mm=top_mm, bottom_mm=bottom_mm)
        if pdf_bytes:
            from app.storage import BUCKET_NAME, upload_file
            remote_path = f"work_orders/{wo.id}/draft_{_uuid.uuid4()}.pdf"
            url = await upload_file(BUCKET_NAME, remote_path, pdf_bytes, "application/pdf")
            if url:
                wo.pdf_url = url
    except Exception:
        logger.exception("Failed to regenerate draft PDF for WO %s", wo.id)

    await db.commit()
    return RedirectResponse(url=f"/work-orders/{wo.id}?success=Draft+letterhead+updated", status_code=303)


@router.post("/{wo_id}/issue")
async def issue_existing_draft_work_order(
    request: Request,
    wo_id: str,
    letterhead_slot: str = Form(None),
    user: UserProfile = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Promote an existing draft WorkOrder directly to issued."""
    wo = (await db.execute(select(WorkOrder).where(WorkOrder.id == wo_id))).scalar_one_or_none()
    if not wo:
        return RedirectResponse(url="/work-orders", status_code=303)
    return await issue_work_order(
        request=request,
        req_id=wo.requisition_id,
        rv_id=wo.requisition_vendor_id,
        notes=wo.notes or "",
        letterhead_slot=letterhead_slot or wo.letterhead_slot,
        user=user,
        db=db,
    )


@router.post("/{wo_id}/delete")
async def delete_draft_work_order(
    wo_id: str,
    user: UserProfile = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Delete an unissued draft WorkOrder."""
    if not (user.is_procurement or user.role == UserRole.ADMIN):
        return RedirectResponse(url=f"/work-orders/{wo_id}?error=Permission+denied", status_code=303)

    wo = (await db.execute(select(WorkOrder).where(WorkOrder.id == wo_id))).scalar_one_or_none()
    if not wo:
        return RedirectResponse(url="/work-orders", status_code=303)
    if wo.status != "draft":
        return RedirectResponse(url=f"/work-orders/{wo_id}?error=Issued+work+orders+cannot+be+deleted", status_code=303)

    req_id = wo.requisition_id
    await db.delete(wo)
    await db.commit()
    return RedirectResponse(url=f"/requisitions/{req_id}?success=Draft+work+order+deleted", status_code=303)


@router.get("/{wo_id}/pdf")
async def download_work_order_pdf(
    wo_id: str,
    letterhead_slot: str | None = None,
    user: UserProfile = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Serve or dynamically regenerate the Work Order PDF.

    Supports optional ?letterhead_slot=<key> query override for instant read-only
    comparison without altering the stored PDF or DB record.
    """
    from app.config import get_settings
    from app.storage import BUCKET_NAME, upload_file

    result = await db.execute(select(WorkOrder).where(WorkOrder.id == wo_id))
    wo = result.scalar_one_or_none()
    if not wo:
        raise HTTPException(status_code=404, detail="Work Order not found")
    if not (user.can_see_all_requisitions or user.is_procurement or wo.issued_by == user.id):
        raise HTTPException(status_code=403, detail="Permission denied")

    settings = get_settings()
    pdf_bytes = None
    override_slot = letterhead_slot.strip() if isinstance(letterhead_slot, str) and letterhead_slot.strip() else None

    # Check cached PDF only when not requesting an ad-hoc letterhead preview override
    if not override_slot and wo.pdf_url:
        clean_path = (
            wo.pdf_url
            .replace("http://localhost:8000", "")
            .replace("http://127.0.0.1:8000", "")
            .replace(settings.app_url, "")
            .removeprefix("/uploads/")
        )
        full_path = os.path.join(settings.upload_dir, clean_path)
        if os.path.exists(full_path) and os.path.getsize(full_path) > 0:
            try:
                with open(full_path, "rb") as f:
                    pdf_bytes = f.read()
            except Exception:
                logger.warning("Failed to read cached PDF file at %s, will regenerate", full_path)
                pdf_bytes = None

    # Regenerate on missing cache or preview override
    if not pdf_bytes:
        effective_slot = override_slot or wo.letterhead_slot
        _, letterhead_url, top_mm, bottom_mm = await resolve_letterhead(db, effective_slot)

        pdf_bytes = await generate_work_order_pdf(wo, letterhead_url, top_mm=top_mm, bottom_mm=bottom_mm)
        if not pdf_bytes:
            raise HTTPException(status_code=500, detail="Failed to generate work order PDF")

        # Cache back to disk only when rendering the canonical saved letterhead
        if not override_slot:
            try:
                remote_path = f"work_orders/{wo.id}/{_uuid.uuid4()}.pdf"
                new_url = await upload_file(BUCKET_NAME, remote_path, pdf_bytes, "application/pdf")
                if new_url:
                    wo.pdf_url = new_url
                    await db.commit()
            except Exception:
                logger.warning("Failed to cache regenerated PDF for WO %s", wo.id)

    filename = f"PO_{wo.reference_code}.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'inline; filename="{filename}"',
            "Cache-Control": "no-store" if override_slot else "private, max-age=3600",
        },
    )
