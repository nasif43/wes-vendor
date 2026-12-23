import logging
from datetime import UTC, datetime
from uuid import uuid4

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import UploadFile as StarletteUploadFile

from app.audit.service import log_action
from app.auth.models import UserProfile, UserRole
from app.categories.models import Category
from app.database import get_db
from app.dependencies import get_current_user
from app.requisitions.models import Requisition, RequisitionStatus
from app.settings.models import SystemSettings
from app.requisitions.models import RequisitionVendor

logger = logging.getLogger(__name__)
router = APIRouter()

ALLOWED_DEMAND_MIME_TYPES = {
    "application/pdf": "pdf",
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/webp": "webp",
    "image/gif": "gif",
}
MAX_DEMAND_FILE_BYTES = 15 * 1024 * 1024  # 15 MB per file
DEFAULT_MAX_DEMAND_ATTACHMENTS = 1  # Bump to enable multi-attachment without schema changes


async def _save_demand_attachments(
    req_id: str,
    raw_files: list,
    *,
    max_files: int = DEFAULT_MAX_DEMAND_ATTACHMENTS,
    visibility: str = "internal",
) -> list[dict]:
    """Validate and store demand requisition PDF/image uploads. Returns structured metadata list."""
    from app.storage import BUCKET_NAME, upload_file

    saved: list[dict] = []
    for f in raw_files:
        if len(saved) >= max_files:
            break
        if not isinstance(f, StarletteUploadFile) and not hasattr(f, "read"):
            continue
        filename = (getattr(f, "filename", None) or "").strip()
        content_type = (getattr(f, "content_type", None) or "").lower().strip()
        if not filename and not content_type:
            continue
        data = await f.read()
        if not data or len(data) > MAX_DEMAND_FILE_BYTES:
            continue

        ext = ALLOWED_DEMAND_MIME_TYPES.get(content_type)
        if not ext and "." in filename:
            cand = filename.rsplit(".", 1)[-1].lower()
            if cand in ("pdf", "png", "jpg", "jpeg", "webp", "gif"):
                ext = "jpg" if cand == "jpeg" else cand
                if not content_type:
                    content_type = "application/pdf" if ext == "pdf" else f"image/{'jpeg' if ext == 'jpg' else ext}"
        if not ext:
            continue

        file_id = str(uuid4())
        safe_name = filename or f"pasted-demand-{file_id[:8]}.{ext}"
        remote_path = f"demand_requisitions/{req_id}/{file_id}.{ext}"
        url = await upload_file(BUCKET_NAME, remote_path, data, content_type or "application/octet-stream")
        if url:
            saved.append({
                "id": file_id,
                "url": url,
                "filename": safe_name,
                "content_type": content_type or ("application/pdf" if ext == "pdf" else f"image/{ext}"),
                "size_bytes": len(data),
                "visibility": visibility,
                "source": "paste" if safe_name.startswith("pasted-") else "upload",
                "uploaded_at": datetime.now(UTC).isoformat(),
            })
    return saved


@router.get("", response_class=HTMLResponse)
async def list_requisitions(
    request: Request,
    view: str | None = None,
    page: int = 1,
    page_size: int = 50,
    sort: str = "created_desc",
    search: str = "",
    status_filter: str = "",
    user: UserProfile = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    from app.main import templates
    from app.decisions.models import Decision
    from sqlalchemy import func

    # Persist table/kanban view preference in session so navigating back returns to the exact view
    can_use_kanban = bool(user and (user.is_management or user.role == UserRole.ADMIN))
    if view in ("table", "kanban"):
        resolved_view = view if (view == "table" or can_use_kanban) else "table"
        if hasattr(request, "session"):
            request.session["requisitions_view"] = resolved_view
    else:
        saved_view = request.session.get("requisitions_view", "table") if hasattr(request, "session") else "table"
        resolved_view = saved_view if (saved_view == "kanban" and can_use_kanban) else "table"
    view = resolved_view

    stmt = select(Requisition)

    # ── Search ────────────────────────────────────────────────────────────────
    if search:
        import re
        from sqlalchemy import or_
        from app.requisitions.models import RequisitionVendor
        from app.work_orders.models import WorkOrder

        raw_search = search.strip()

        # Extract standard 36-char UUID pattern if present anywhere in the string
        uuid_match = re.search(r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})", raw_search)

        # Clean prefixes: "Requisition #", "REQ-", "WO-", "PO-", "RV-", "#", etc.
        clean_term = raw_search
        for prefix in (
            "Requisition #", "requisition #", "Requisition:", "requisition:", "Requisition ", "requisition ",
            "REQ-", "req-", "WO-", "wo-", "PO-", "po-", "RV-", "rv-", "#"
        ):
            if clean_term.startswith(prefix):
                clean_term = clean_term[len(prefix):].strip()

        search_conditions = [
            Requisition.title.ilike(f"%{raw_search}%"),
            Requisition.item_description.ilike(f"%{raw_search}%"),
        ]

        if clean_term:
            search_conditions.append(Requisition.id.ilike(f"%{clean_term}%"))
            # If at least 6 characters, also check if it matches a quotation link or work order id
            if len(clean_term) >= 6:
                search_conditions.append(
                    Requisition.id.in_(
                        select(RequisitionVendor.requisition_id).where(RequisitionVendor.id.ilike(f"%{clean_term}%"))
                    )
                )
                search_conditions.append(
                    Requisition.id.in_(
                        select(WorkOrder.requisition_id).where(WorkOrder.id.ilike(f"%{clean_term}%"))
                    )
                )

        if uuid_match:
            exact_uuid = uuid_match.group(1).lower()
            search_conditions.append(Requisition.id.ilike(f"%{exact_uuid}%"))
            search_conditions.append(
                Requisition.id.in_(
                    select(RequisitionVendor.requisition_id).where(RequisitionVendor.id.ilike(f"%{exact_uuid}%"))
                )
            )
            search_conditions.append(
                Requisition.id.in_(
                    select(WorkOrder.requisition_id).where(WorkOrder.id.ilike(f"%{exact_uuid}%"))
                )
            )

        stmt = stmt.where(or_(*search_conditions))

    # ── Status filter ─────────────────────────────────────────────────────────
    # Default for procurement officers: only show active in-progress procurements unless explicitly overridden
    raw_status_param = request.query_params.get("status_filter")
    if raw_status_param is None:
        if user.is_procurement and not user.is_management and user.role != UserRole.ADMIN:
            status_filter = "in_progress"
        else:
            status_filter = ""
    else:
        status_filter = raw_status_param.strip().lower()

    if status_filter and status_filter != "all":
        if status_filter == "active":
            stmt = stmt.where(Requisition.status.in_([
                RequisitionStatus.NEW.value,
                RequisitionStatus.IN_PROGRESS.value,
                RequisitionStatus.NEGOTIATING.value,
            ]))
        elif status_filter == "cancelled":
            stmt = stmt.where(Requisition.status.in_([RequisitionStatus.CANCELLED.value, RequisitionStatus.REJECTED.value]))
        else:
            try:
                stmt = stmt.where(Requisition.status == RequisitionStatus(status_filter).value)
            except ValueError:
                pass

    # ── Role-based visibility ──────────────────────────────────────────────────
    if user.role == UserRole.QC_RECEIVER and not user.can_view_all_requisitions:
        stmt = stmt.where(Requisition.status.in_([
            RequisitionStatus.SUBMITTED.value,
            RequisitionStatus.RECEIVED.value,
            RequisitionStatus.CLOSED.value,
        ]))
    elif not user.can_see_all_requisitions:
        stmt = stmt.where(Requisition.created_by == user.id)

    # ── Sort ──────────────────────────────────────────────────────────────────
    sort_map = {
        "created_asc": Requisition.created_at.asc(),
        "created_desc": Requisition.created_at.desc(),
        "updated_asc": Requisition.updated_at.asc(),
        "updated_desc": Requisition.updated_at.desc(),
    }
    stmt = stmt.order_by(sort_map.get(sort, Requisition.created_at.desc()))

    count_stmt = select(func.count()).select_from(stmt.subquery())
    total_count = await db.scalar(count_stmt) or 0
    total_pages = max(1, (total_count + page_size - 1) // page_size)

    stmt = stmt.limit(page_size).offset((page - 1) * page_size)
    result = await db.execute(stmt)
    requisitions = list(result.scalars().all())



    req_ids = [r.id for r in requisitions]
    decisions_map = {}
    if req_ids:
        dec_res = await db.execute(
            select(Decision).where(Decision.requisition_id.in_(req_ids))
        )
        for d in dec_res.scalars().all():
            decisions_map[d.requisition_id] = d

    items = []
    for req in requisitions:
        decision = decisions_map.get(req.id)
        
        # Determine stage:
        if req.qc_done or req.status == RequisitionStatus.CLOSED:
            stage = "closed"
        elif req.status in (RequisitionStatus.RECEIVING, RequisitionStatus.RECEIVED):
            stage = "receiving"
        elif req.status in (RequisitionStatus.CANCELLED, RequisitionStatus.REJECTED):
            stage = "cancelled"
        elif req.status == RequisitionStatus.WORK_ORDER_ISSUED:
            stage = "work_order_issued"
        elif req.status in (RequisitionStatus.AWARDED, RequisitionStatus.SUBMITTED) or decision:
            stage = "awarded"
        elif req.status == RequisitionStatus.NEGOTIATING:
            stage = "negotiating"
        elif req.status == RequisitionStatus.IN_PROGRESS:
            stage = "in_progress"
        elif req.status == RequisitionStatus.NEW or (req.vendor_links and len(req.vendor_links) > 0):
            stage = "new"
        else:
            stage = "draft"

        confirmed_at = decision.approved_at or decision.decided_at if decision else None
        lead_time_days = None
        if req.qc_done_at and confirmed_at:
            diff = (req.qc_done_at - confirmed_at).total_seconds() / 86400.0
            if diff >= 0:
                lead_time_days = round(diff, 1)

        active_links = req.active_vendor_links
        total_invited = len(active_links)
        submitted_count = len([l for l in active_links if l.is_submitted])
        pending_count = total_invited - submitted_count

        items.append({
            "req": req,
            "decision": decision,
            "stage": stage,
            "confirmed_at": confirmed_at,
            "qc_done_at": req.qc_done_at,
            "lead_time_days": lead_time_days,
            "total_invited": total_invited,
            "submitted_count": submitted_count,
            "pending_count": pending_count,
        })

    # UI status filter order (excludes legacy aliases and rejected)
    ui_status_list = [
        RequisitionStatus.DRAFT,
        RequisitionStatus.NEW,
        RequisitionStatus.IN_PROGRESS,
        RequisitionStatus.NEGOTIATING,
        RequisitionStatus.AWARDED,
        RequisitionStatus.WORK_ORDER_ISSUED,
        RequisitionStatus.RECEIVING,
        RequisitionStatus.CLOSED,
        RequisitionStatus.CANCELLED,
    ]

    return templates.TemplateResponse(

        request,
        "requisitions/list.html",
        {
            "user": user,
            "requisitions": requisitions,
            "items": items,
            "view": view,
            "page": page,
            "total_pages": total_pages,
            "sort": sort,
            "search": search,
            "status_filter": status_filter,
            "RequisitionStatus": RequisitionStatus,
            "ui_status_list": ui_status_list,
        },
    )

@router.get("/{req_id}/edit", response_class=HTMLResponse)
async def edit_requisition_page(
    request: Request,
    req_id: str,
    user: UserProfile = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    from app.main import templates
    
    result = await db.execute(select(Requisition).where(Requisition.id == req_id))
    req = result.scalar_one_or_none()
    if not req:
        return RedirectResponse(url="/requisitions", status_code=303)

    if not (user.has_management_authority or user.role == UserRole.ADMIN or req.created_by == user.id):
        await db.commit()
        return RedirectResponse(url=f"/requisitions/{req_id}?error=Permission+denied", status_code=303)

    # Requisition cannot be edited if suppliers have already submitted quotations
    has_submitted_quotes = any(vl.is_submitted for vl in (req.vendor_links or []))
    if has_submitted_quotes:
        await db.commit()
        return RedirectResponse(
            url=f"/requisitions/{req_id}?error=Requisition+is+locked+because+suppliers+have+already+submitted+quotations",
            status_code=303,
        )
        

    # UI status filter order (excludes legacy aliases)
    ui_status_list = [
        RequisitionStatus.DRAFT,
        RequisitionStatus.NEW,
        RequisitionStatus.IN_PROGRESS,
        RequisitionStatus.NEGOTIATING,
        RequisitionStatus.AWARDED,
        RequisitionStatus.WORK_ORDER_ISSUED,
        RequisitionStatus.RECEIVING,
        RequisitionStatus.CLOSED,
        RequisitionStatus.CANCELLED,
    ]

    from app.requisitions.catalog import get_requisition_dropdown_catalog
    dropdown_catalog = await get_requisition_dropdown_catalog(db)

    return templates.TemplateResponse(
        request,
        "requisitions/edit.html",
        {"user": user, "req": req, "dropdown_catalog": dropdown_catalog},
    )

@router.post("/{req_id}/edit")
async def update_requisition(
    request: Request,
    req_id: str,
    title: str = Form(...),
    notes: str = Form(""),
    user: UserProfile = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(Requisition).where(Requisition.id == req_id))
    req = result.scalar_one_or_none()
    if not req:
        return RedirectResponse(url="/requisitions", status_code=303)

    if not (user.has_management_authority or user.role == UserRole.ADMIN or req.created_by == user.id):
        await db.commit()
        return RedirectResponse(url=f"/requisitions/{req_id}?error=Permission+denied", status_code=303)

    # Requisition cannot be edited if suppliers have already submitted quotations
    has_submitted_quotes = any(vl.is_submitted for vl in (req.vendor_links or []))
    if has_submitted_quotes:
        await db.commit()
        return RedirectResponse(
            url=f"/requisitions/{req_id}?error=Requisition+is+locked+because+suppliers+have+already+submitted+quotations",
            status_code=303,
        )
        
    form_data = await request.form()
    item_names = form_data.getlist("item_name[]")
    item_descs = form_data.getlist("item_desc[]")
    item_qtys = form_data.getlist("item_qty[]")
    item_units = form_data.getlist("item_unit[]")
    
    items = []
    total_qty = 0.0
    for i in range(len(item_names)):
        n = item_names[i].strip() if item_names[i] else ""
        if not n:
            continue
        d = item_descs[i].strip() if i < len(item_descs) else ""
        q = item_qtys[i] if i < len(item_qtys) else 0.0
        u = item_units[i].strip() if i < len(item_units) else ""
        qty = float(q) if q else 0.0
        items.append({"name": n, "description": d, "qty": qty, "unit": u})
        total_qty += qty

    req.title = title
    req.items = items
    req.quantity = total_qty
    if items and items[0].get("unit"):
        req.unit = items[0]["unit"]
    req.item_description = "Multiple items" if items else ""
    req.notes = notes or None

    # Optional demand attachment update (remove or replace/add)
    remove_ids = set(form_data.getlist("remove_demand_attachment_id"))
    existing_atts = [
        att for att in (req.demand_attachments or [])
        if isinstance(att, dict) and att.get("id") not in remove_ids
    ]
    raw_demand_files = form_data.getlist("demand_attachments")
    if raw_demand_files:
        new_atts = await _save_demand_attachments(req.id, raw_demand_files)
        if new_atts:
            # In single-attachment mode, new upload replaces previous; when max > 1, merges cleanly
            if DEFAULT_MAX_DEMAND_ATTACHMENTS == 1:
                existing_atts = new_atts[:1]
            else:
                existing_atts = (existing_atts + new_atts)[:DEFAULT_MAX_DEMAND_ATTACHMENTS]
    if remove_ids or raw_demand_files:
        req.demand_attachments = existing_atts or None

    await db.flush()
    
    await log_action(
        db,
        actor=user,
        action="REQUISITION_UPDATED",
        entity_type="requisition",
        entity_id=req.id,
        entity_label=req.title,
        notes="Requisition details/quantity updated.",
    )
    
    await db.commit()
    return RedirectResponse(url=f"/requisitions/{req_id}", status_code=303)


@router.get("/new", response_class=HTMLResponse)
async def new_requisition_page(
    request: Request,
    user: UserProfile = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    from app.main import templates

    result = await db.execute(select(Category).order_by(Category.name))
    categories = result.scalars().all()

    # UI status filter order (excludes legacy aliases)
    ui_status_list = [
        RequisitionStatus.DRAFT,
        RequisitionStatus.NEW,
        RequisitionStatus.IN_PROGRESS,
        RequisitionStatus.NEGOTIATING,
        RequisitionStatus.AWARDED,
        RequisitionStatus.WORK_ORDER_ISSUED,
        RequisitionStatus.RECEIVING,
        RequisitionStatus.CLOSED,
        RequisitionStatus.CANCELLED,
    ]

    from app.requisitions.catalog import get_requisition_dropdown_catalog
    dropdown_catalog = await get_requisition_dropdown_catalog(db)

    return templates.TemplateResponse(
        request,
        "requisitions/create.html",
        {"user": user, "categories": categories, "dropdown_catalog": dropdown_catalog},
    )


@router.post("")
async def create_requisition(
    request: Request,
    title: str = Form(...),
    notes: str = Form(""),
    action: str = Form("continue"),
    user: UserProfile = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    form_data = await request.form()
    item_names = form_data.getlist("item_name[]")
    item_descs = form_data.getlist("item_desc[]")
    item_qtys = form_data.getlist("item_qty[]")
    item_units = form_data.getlist("item_unit[]")
    
    items = []
    total_qty = 0.0
    for i in range(len(item_names)):
        n = item_names[i].strip() if item_names[i] else ""
        if not n:
            continue
        d = item_descs[i].strip() if i < len(item_descs) else ""
        q = item_qtys[i] if i < len(item_qtys) else 0.0
        u = item_units[i].strip() if i < len(item_units) else ""
        qty = float(q) if q else 0.0
        items.append({"name": n, "description": d, "qty": qty, "unit": u})
        total_qty += qty

    req = Requisition(
        title=title,
        item_description="Multiple items" if items else "",
        quantity=total_qty,
        unit=items[0].get("unit") if (items and items[0].get("unit")) else None,
        items=items,
        notes=notes or None,
        status=RequisitionStatus.DRAFT,
        created_by=user.id,
    )
    db.add(req)
    await db.flush()

    raw_demand_files = form_data.getlist("demand_attachments")
    if raw_demand_files:
        saved_atts = await _save_demand_attachments(req.id, raw_demand_files)
        if saved_atts:
            req.demand_attachments = saved_atts
            await db.flush()

    # ── Audit log ──────────────────────────────────────────────────────────────
    await log_action(
        db,
        actor=user,
        action="REQUISITION_CREATED",
        entity_type="requisition",
        entity_id=req.id,
        entity_label=req.title,
        notes=f"Qty: {req.quantity} {req.unit or ''} (Draft)",
    )

    if action == "draft":
        await db.commit()
        return RedirectResponse(url=f"/requisitions/{req.id}?success=Draft+requisition+saved", status_code=303)

    await db.commit()
    return RedirectResponse(url=f"/requisitions/{req.id}/select-vendors", status_code=303)



@router.get("/{req_id}", response_class=HTMLResponse)
async def view_requisition(
    request: Request,
    req_id: str,
    from_view: str | None = None,
    user: UserProfile = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    from app.main import templates

    can_use_kanban = bool(user and (user.is_management or user.role == UserRole.ADMIN))
    if from_view in ("table", "kanban"):
        return_view = from_view if (from_view == "table" or can_use_kanban) else "table"
        if hasattr(request, "session"):
            request.session["requisitions_view"] = return_view
    else:
        saved = request.session.get("requisitions_view", "table") if hasattr(request, "session") else "table"
        return_view = saved if (saved == "kanban" and can_use_kanban) else "table"

    result = await db.execute(select(Requisition).where(Requisition.id == req_id))
    req = result.scalar_one_or_none()
    if not req:
        await db.commit()
        return RedirectResponse(url="/requisitions", status_code=303)

    if user.role == UserRole.QC_RECEIVER and not user.can_view_all_requisitions:
        if req.status not in (
            RequisitionStatus.WORK_ORDER_ISSUED.value,
            RequisitionStatus.RECEIVING.value,
            RequisitionStatus.SUBMITTED.value,
            RequisitionStatus.RECEIVED.value,
            RequisitionStatus.CLOSED.value,
        ):
            await db.commit()
            return RedirectResponse(url="/requisitions?error=Permission+denied", status_code=303)
    elif not user.can_see_all_requisitions and req.created_by != user.id:
        await db.commit()
        return RedirectResponse(url="/requisitions?error=Permission+denied", status_code=303)

    # Fetch built-in official company letterheads + custom uploaded slots (for Issue WO modal)
    from app.settings.letterheads import get_active_letterhead_key, get_all_letterheads
    all_letterheads = await get_all_letterheads(db)
    letterheads = {k: v["name"] for k, v in all_letterheads.items()}
    letterhead_urls = {k: v["url"] for k, v in all_letterheads.items()}
    active_letterhead_slot = await get_active_letterhead_key(db)

    from app.decisions.models import Decision
    decision_res = await db.execute(select(Decision).where(Decision.requisition_id == req_id))
    decision = decision_res.scalar_one_or_none()

    from app.work_orders.models import WorkOrder
    wo_res = await db.execute(select(WorkOrder).where(WorkOrder.requisition_id == req_id))
    work_orders = wo_res.scalars().all()
    work_order_by_link = {wo.requisition_vendor_id: wo for wo in work_orders if wo.requisition_vendor_id}
    work_order_by_vendor = {wo.vendor_id: wo for wo in work_orders if wo.vendor_id}
    active_link_ids = {lnk.id for lnk in req.active_vendor_links}

    from app.requisitions.routes_receiving import summarize_receiving_history
    _, receiving_batches, _, receiving_totals = await summarize_receiving_history(db, req)

    # UI status filter order (excludes legacy aliases)
    ui_status_list = [
        RequisitionStatus.DRAFT,
        RequisitionStatus.NEW,
        RequisitionStatus.IN_PROGRESS,
        RequisitionStatus.NEGOTIATING,
        RequisitionStatus.AWARDED,
        RequisitionStatus.WORK_ORDER_ISSUED,
        RequisitionStatus.RECEIVING,
        RequisitionStatus.CLOSED,
        RequisitionStatus.CANCELLED,
    ]

    return templates.TemplateResponse(
        request,
        "requisitions/detail.html",
        {
            "user": user,
            "req": req,
            "letterheads": letterheads,
            "letterhead_urls": letterhead_urls,
            "active_letterhead_slot": active_letterhead_slot,
            "decision": decision,
            "work_orders": work_orders,
            "work_order_by_link": work_order_by_link,
            "work_order_by_vendor": work_order_by_vendor,
            "active_link_ids": active_link_ids,
            "receiving_batches": receiving_batches,
            "receiving_totals": receiving_totals,
            "return_view": return_view,
        },
    )












def _cancel_email_context(req: Requisition, request: Request) -> tuple[str, str, str]:
    """Return (items_summary, total_qty, detail_url) with zero pricing for cancel-workflow emails."""
    from app.config import get_settings
    from app.utils.number_formatting import format_quantity

    items_summary = ""
    if req.items:
        names = [str(it.get("name", "")).strip() for it in req.items if isinstance(it, dict) and it.get("name")]
        if names:
            items_summary = ", ".join(names[:5])
            if len(names) > 5:
                items_summary += f" (+{len(names) - 5} more)"
    if not items_summary and req.item_description:
        items_summary = str(req.item_description).strip()[:160]

    total_qty = ""
    if req.quantity is not None:
        unit_part = f" {req.unit}" if req.unit else ""
        total_qty = f"{format_quantity(req.quantity)}{unit_part}".strip()

    configured_url = (get_settings().app_url or "").strip().rstrip("/")
    base_url = configured_url if configured_url else str(request.base_url).rstrip("/")
    detail_url = f"{base_url}/requisitions/{req.id}"
    return items_summary, total_qty, detail_url


@router.post("/{req_id}/cancel")
async def cancel_requisition(
    req_id: str,
    request: Request,
    reason: str = Form(""),
    user: UserProfile = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Cancel a requisition directly (management/admin) or submit a cancellation request (other authorized users)."""
    from app.audit.service import log_action
    from app.auth.models import UserRole
    from app.requisitions.service import transition_requisition_status

    result = await db.execute(select(Requisition).where(Requisition.id == req_id))
    req = result.scalar_one_or_none()
    if not req:
        return RedirectResponse(url="/requisitions", status_code=303)

    is_mgmt = bool(user.has_management_authority or user.role == UserRole.ADMIN)
    if not (is_mgmt or req.created_by == user.id):
        return RedirectResponse(url=f"/requisitions/{req_id}?error=Permission+denied", status_code=303)

    if req.status in (RequisitionStatus.CLOSED, RequisitionStatus.CANCELLED, RequisitionStatus.REJECTED):
        return RedirectResponse(
            url=f"/requisitions/{req_id}?error=Cannot+cancel+a+{req.status.value}+requisition",
            status_code=303,
        )

    clean_reason = (reason or "").strip()
    if not clean_reason:
        return RedirectResponse(
            url=f"/requisitions/{req_id}?error=Cancellation+reason+is+required",
            status_code=303,
        )

    if is_mgmt:
        # Management/Admin cancels directly with reason (suppliers are intentionally NOT notified)
        req.rejected_reason = clean_reason
        await transition_requisition_status(
            db,
            requisition=req,
            target_status=RequisitionStatus.CANCELLED,
            actor=user,
            action_name="REQUISITION_CANCELLED",
            notes=f"Cancelled directly by {user.full_name}. Reason: {clean_reason}",
        )
        if req.vendor_links:
            for link in req.vendor_links:
                if link.status == "pending" and not link.is_submitted:
                    link.status = "cancelled"
        await db.flush()
        await db.commit()
        return RedirectResponse(url=f"/requisitions/{req_id}?success=Requisition+cancelled", status_code=303)

    # Non-management users submit a cancellation request requiring management approval
    if req.has_pending_cancel_request:
        return RedirectResponse(
            url=f"/requisitions/{req_id}?error=A+cancellation+request+is+already+pending+management+approval",
            status_code=303,
        )

    req.cancel_requested_by = user.id
    req.cancel_requested_at = datetime.now(UTC)
    req.cancel_request_reason = clean_reason
    await log_action(
        db,
        actor=user,
        action="CANCELLATION_REQUESTED",
        entity_type="requisition",
        entity_id=req.id,
        entity_label=req.title,
        notes=f"Cancellation requested by {user.full_name}. Reason: {clean_reason}",
    )
    await db.flush()
    await db.commit()

    # Notify configured CC list (plus procurement_manager for execs) — never suppliers, zero pricing
    try:
        from app.email.resend import build_cancel_request_email, send_batch

        items_summary, total_qty, detail_url = _cancel_email_context(req, request)
        status_val = req.status.value if hasattr(req.status, "value") else str(req.status)
        payload = await build_cancel_request_email(
            req_ref=req.reference_code,
            req_title=req.title,
            req_status=status_val,
            requester_name=user.full_name,
            reason=clean_reason,
            items_summary=items_summary,
            total_qty=total_qty,
            detail_url=detail_url,
            for_user=user,
            db=db,
        )
        if payload:
            await send_batch([payload])
    except Exception:
        logger.exception("Failed to send cancel request email for req %s", req_id)

    return RedirectResponse(
        url=f"/requisitions/{req_id}?success=Cancellation+request+submitted+for+management+approval",
        status_code=303,
    )


@router.post("/{req_id}/cancel-request/approve")
async def approve_cancel_request(
    req_id: str,
    request: Request,
    note: str = Form(""),
    user: UserProfile = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Approve a pending cancellation request — management/admin only."""
    from app.auth.models import UserRole
    from app.requisitions.service import transition_requisition_status

    result = await db.execute(select(Requisition).where(Requisition.id == req_id))
    req = result.scalar_one_or_none()
    if not req:
        return RedirectResponse(url="/requisitions", status_code=303)

    if not (user.has_management_authority or user.role == UserRole.ADMIN):
        return RedirectResponse(url=f"/requisitions/{req_id}?error=Permission+denied", status_code=303)

    if not req.has_pending_cancel_request:
        return RedirectResponse(
            url=f"/requisitions/{req_id}?error=No+pending+cancellation+request",
            status_code=303,
        )

    clean_note = (note or "").strip()
    req_reason = (req.cancel_request_reason or "").strip()
    requester_id = req.cancel_requested_by
    requester = req.cancel_requester
    if requester is None and requester_id:
        requester = await db.get(UserProfile, requester_id)
    requester_name = requester.full_name if requester else "Requester"
    requester_email = requester.email if requester else ""
    final_reason = req_reason or "Approved cancellation request"
    if clean_note:
        final_reason = f"{final_reason} (Approval note: {clean_note})"
    req.rejected_reason = final_reason

    await transition_requisition_status(
        db,
        requisition=req,
        target_status=RequisitionStatus.CANCELLED,
        actor=user,
        action_name="CANCELLATION_REQUEST_APPROVED",
        notes=f"Approved cancellation request from {requester_name}. Reason: {final_reason}",
    )

    # Deactivate all pending unsubmitted links (suppliers are intentionally NOT notified on cancellation)
    if req.vendor_links:
        for link in req.vendor_links:
            if link.status == "pending" and not link.is_submitted:
                link.status = "cancelled"

    await db.flush()
    await db.commit()

    # Notify requesting officer (and procurement_manager if requester is an exec) — never suppliers
    if requester_email:
        try:
            from app.email.resend import build_cancel_decision_email, send_batch

            _, _, detail_url = _cancel_email_context(req, request)
            payload = await build_cancel_decision_email(
                to=requester_email,
                requester_name=requester_name,
                req_ref=req.reference_code,
                req_title=req.title,
                approved=True,
                decided_by_name=user.full_name,
                reason=req_reason,
                decision_note=clean_note,
                detail_url=detail_url,
                for_user=requester,
                db=db,
            )
            if payload:
                await send_batch([payload])
        except Exception:
            logger.exception("Failed to send cancel approval email for req %s", req_id)

    return RedirectResponse(
        url=f"/requisitions/{req_id}?success=Cancellation+request+approved+and+requisition+cancelled",
        status_code=303,
    )


@router.post("/{req_id}/cancel-request/decline")
async def decline_cancel_request(
    req_id: str,
    request: Request,
    note: str = Form(""),
    user: UserProfile = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Decline a pending cancellation request and keep the requisition active — management/admin only."""
    from app.audit.service import log_action
    from app.auth.models import UserRole

    result = await db.execute(select(Requisition).where(Requisition.id == req_id))
    req = result.scalar_one_or_none()
    if not req:
        return RedirectResponse(url="/requisitions", status_code=303)

    if not (user.has_management_authority or user.role == UserRole.ADMIN):
        return RedirectResponse(url=f"/requisitions/{req_id}?error=Permission+denied", status_code=303)

    if not req.has_pending_cancel_request:
        return RedirectResponse(
            url=f"/requisitions/{req_id}?error=No+pending+cancellation+request",
            status_code=303,
        )

    requester_id = req.cancel_requested_by
    requester = req.cancel_requester
    if requester is None and requester_id:
        requester = await db.get(UserProfile, requester_id)
    requester_name = requester.full_name if requester else "Requester"
    requester_email = requester.email if requester else ""
    prev_reason = (req.cancel_request_reason or "").strip()
    clean_note = (note or "").strip()

    req.cancel_requested_by = None
    req.cancel_requested_at = None
    req.cancel_request_reason = None

    audit_notes = f"Declined cancellation request from {requester_name} (original reason: {prev_reason or '—'})."
    if clean_note:
        audit_notes += f" Note: {clean_note}"
    await log_action(
        db,
        actor=user,
        action="CANCELLATION_REQUEST_DECLINED",
        entity_type="requisition",
        entity_id=req.id,
        entity_label=req.title,
        notes=audit_notes,
    )
    await db.flush()
    await db.commit()

    # Notify requesting officer (and procurement_manager if requester is an exec) — never suppliers
    if requester_email:
        try:
            from app.email.resend import build_cancel_decision_email, send_batch

            _, _, detail_url = _cancel_email_context(req, request)
            payload = await build_cancel_decision_email(
                to=requester_email,
                requester_name=requester_name,
                req_ref=req.reference_code,
                req_title=req.title,
                approved=False,
                decided_by_name=user.full_name,
                reason=prev_reason,
                decision_note=clean_note,
                detail_url=detail_url,
                for_user=requester,
                db=db,
            )
            if payload:
                await send_batch([payload])
        except Exception:
            logger.exception("Failed to send cancel decline email for req %s", req_id)

    return RedirectResponse(
        url=f"/requisitions/{req_id}?success=Cancellation+request+declined+—+order+remains+active",
        status_code=303,
    )


@router.post("/{req_id}/reject")
async def reject_requisition(
    req_id: str,
    reason: str = Form(""),
    user: UserProfile = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Reject a requisition — management/admin only."""
    from app.auth.models import UserRole
    result = await db.execute(select(Requisition).where(Requisition.id == req_id))
    req = result.scalar_one_or_none()
    if not req:
        return RedirectResponse(url="/requisitions", status_code=303)

    if not (user.has_management_authority or user.role == UserRole.ADMIN):
        return RedirectResponse(url=f"/requisitions/{req_id}?error=Permission+denied", status_code=303)

    req.rejected_reason = reason or None
    from app.requisitions.service import transition_requisition_status
    await transition_requisition_status(
        db,
        requisition=req,
        target_status=RequisitionStatus.REJECTED,
        actor=user,
        action_name="REQUISITION_REJECTED",
        notes=f"Rejected by {user.full_name}. Reason: {reason or 'No reason given'}",
    )
    
    # Deactivate all pending unsubmitted links (suppliers are intentionally NOT notified on cancellation/rejection)
    if req.vendor_links:
        for link in req.vendor_links:
            if link.status == 'pending' and not link.is_submitted:
                link.status = 'cancelled'
    await db.flush()
    await db.commit()
    return RedirectResponse(url=f"/requisitions/{req_id}?success=Requisition+rejected", status_code=303)






