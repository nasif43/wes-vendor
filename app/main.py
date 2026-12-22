import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

from app.config import get_settings
from app.database import init_db
from app.utils.number_formatting import (
    amount_to_words_bangla,
    format_indian_number,
    format_quantity,
)
from app.utils.date_formatting import (
    to_bst,
    format_datetime_bst,
    format_date_bst,
    format_time_bst,
)
from app.utils.terms import SUPPLIER_STANDARD_TERMS

logger = logging.getLogger(__name__)
settings = get_settings()

templates = Jinja2Templates(directory="app/templates")
templates.env.globals["supplier_terms"] = SUPPLIER_STANDARD_TERMS
templates.env.filters["qty_format"] = format_quantity
templates.env.filters["format_quantity"] = format_quantity
templates.env.filters["money_inr"] = format_indian_number
templates.env.filters["format_money_inr"] = format_indian_number
templates.env.filters["in_words"] = amount_to_words_bangla
templates.env.filters["amount_words"] = amount_to_words_bangla
templates.env.filters["to_bst"] = to_bst
templates.env.filters["format_datetime_bst"] = format_datetime_bst
templates.env.filters["format_date_bst"] = format_date_bst
templates.env.filters["format_time_bst"] = format_time_bst
templates.env.filters["bst"] = format_datetime_bst
templates.env.filters["bst_date"] = format_date_bst
templates.env.filters["bst_time"] = format_time_bst


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    logger.info("Starting up — DEBUG=%s", settings.debug)
    try:
        await init_db()
        logger.info("Database schema initialized and verified")
    except Exception as e:
        logger.exception("Database init_db failed: %s", e)

    yield


    try:
        from app.storage import close_storage_client
        await close_storage_client()
    except Exception as e:
        logger.warning("Error closing storage client: %s", e)



app = FastAPI(
    title="Vendor Management Portal",
    lifespan=lifespan,
    docs_url="/api/docs" if settings.debug else None,
    redoc_url=None,
)

app.add_middleware(
    SessionMiddleware,
    secret_key=settings.secret_key,
    session_cookie="session",
    max_age=86400 * 7,
)

# Mount static files only if the directory exists (dev); on Vercel this is skipped
if os.path.isdir("static"):
    app.mount("/static", StaticFiles(directory="static"), name="static")

# Ensure upload directory exists and mount it for serving generated PDFs and images
import os
os.makedirs(settings.upload_dir, exist_ok=True)
app.mount("/uploads", StaticFiles(directory=settings.upload_dir), name="uploads")


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logger.exception("Unhandled error on %s: %s", request.url.path, exc)
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error", "error": str(exc), "type": type(exc).__name__},
    )



from app.auth.routes import router as auth_router
from app.audit.routes import router as audit_router
from app.categories.routes import router as categories_router
from app.decisions.routes import router as decisions_router
from app.quotations.routes_internal import router as quotations_internal_router
from app.quotations.routes_vendor import router as quotations_vendor_router
from app.requisitions.routes import router as requisitions_router
from app.requisitions.routes_selection import router as requisitions_selection_router
from app.requisitions.routes_receiving import router as requisitions_receiving_router
from app.settings.routes import router as settings_router
from app.vendors.routes import router as vendors_router
from app.reports.routes import router as reports_router
from app.users.routes import router as users_router
from app.work_orders.routes import router as work_orders_router
from app.cash_purchases.routes import router as cash_purchases_router

app.include_router(auth_router, prefix="/auth", tags=["auth"])
app.include_router(audit_router, prefix="/audit", tags=["audit"])
app.include_router(vendors_router, prefix="/vendors", tags=["vendors"])
app.include_router(categories_router, prefix="/categories", tags=["categories"])
app.include_router(requisitions_router, prefix="/requisitions", tags=["requisitions"])
app.include_router(cash_purchases_router, prefix="/cash-purchases", tags=["cash-purchases"])
app.include_router(requisitions_selection_router, prefix="/requisitions", tags=["requisitions"])
app.include_router(requisitions_receiving_router, prefix="/requisitions", tags=["requisitions"])
app.include_router(quotations_vendor_router, prefix="/vendor-quote", tags=["vendor-quote"])
app.include_router(quotations_internal_router, prefix="/quotations", tags=["quotations"])
app.include_router(decisions_router, prefix="/decisions", tags=["decisions"])
app.include_router(reports_router, prefix="/reports", tags=["reports"])
app.include_router(users_router, prefix="/users", tags=["users"])
app.include_router(work_orders_router, prefix="/work-orders", tags=["work-orders"])
app.include_router(settings_router, prefix="/settings", tags=["settings"])


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/q/{token}", include_in_schema=False)
async def short_quote_redirect(token: str):
    """Short URL redirect for supplier quotation submission links."""
    return RedirectResponse(url=f"/vendor-quote/{token}", status_code=307)


@app.get("/resend-health")
async def resend_health(request: Request):
    from app.email.resend import get_resend_health_data
    health_data = await get_resend_health_data()
    return templates.TemplateResponse(request, "resend_health.html", {"data": health_data})



from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession
from app.dependencies import get_current_user
from app.auth.models import UserProfile
from app.database import get_db

@app.get("/past-orders")
async def past_orders(
    request: Request,
    user: UserProfile = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    from sqlalchemy import select
    from app.requisitions.models import Requisition, RequisitionStatus

    stmt = select(Requisition).where(Requisition.status == RequisitionStatus.CLOSED).order_by(Requisition.created_at.desc())
    if not user.can_see_all_requisitions:
        stmt = stmt.where(Requisition.created_by == user.id)

    result = await db.execute(stmt)
    requisitions = result.scalars().all()

    return templates.TemplateResponse(request, "requisitions/past_orders.html", {
        "user": user,
        "requisitions": requisitions
    })


@app.get("/")
async def index(
    request: Request,
    user: UserProfile = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    import asyncio
    from sqlalchemy import select as sa_select, func, case
    from app.vendors.models import Vendor
    from app.requisitions.models import Requisition, RequisitionStatus
    from app.decisions.models import Decision
    from app.audit.models import AuditLog

    try:
        # 1. Aggregate requisition counts in a single query compatible with both SQLite and Postgres
        from sqlalchemy import text
        combined_stmt = text("""
        SELECT 
            (SELECT SUM(CASE WHEN qc_done = false AND status NOT IN ('closed', 'cancelled', 'rejected') THEN 1 ELSE 0 END) FROM requisitions) as open_req,
            (SELECT SUM(CASE WHEN qc_done = true OR status = 'closed' THEN 1 ELSE 0 END) FROM requisitions) as delivered_req,
            (SELECT SUM(CASE WHEN (qc_done = true OR status = 'closed') AND payment_status != 'paid' THEN 1 ELSE 0 END) FROM requisitions) as pending_pay,
            (SELECT COUNT(*) FROM vendors WHERE is_active = true AND is_temporary = false) as total_vendors,
            (SELECT COUNT(*) FROM decisions WHERE management_approved IS NULL) as pending_decisions,
            (SELECT COUNT(*) FROM decisions d JOIN requisitions r ON d.requisition_id = r.id WHERE d.management_approved = true AND r.qc_done = false AND r.status NOT IN ('closed', 'cancelled', 'rejected')) as confirmed_orders
        """)
        combined_r = await db.execute(combined_stmt)
        row = combined_r.fetchone()
        
        open_requisitions = row[0] or 0
        delivered_requisitions = row[1] or 0
        pending_payments = row[2] or 0
        total_vendors = row[3] or 0
        pending_decisions = row[4] or 0
        confirmed_orders = row[5] or 0

        from app.auth.models import UserProfile, UserRole

        recent_req_stmt = sa_select(Requisition).order_by(Requisition.created_at.desc()).limit(5)
        if user.role == UserRole.QC_RECEIVER and not user.can_view_all_requisitions:
            recent_req_stmt = recent_req_stmt.where(Requisition.status.in_([
                RequisitionStatus.WORK_ORDER_ISSUED.value,
                RequisitionStatus.RECEIVING.value,
                RequisitionStatus.SUBMITTED.value,
                RequisitionStatus.RECEIVED.value,
                RequisitionStatus.CLOSED.value,
            ]))
        elif not user.can_see_all_requisitions:
            recent_req_stmt = recent_req_stmt.where(Requisition.created_by == user.id)

        audit_stmt = sa_select(AuditLog).order_by(AuditLog.created_at.desc()).limit(5)
        if not user.has_management_authority:
            audit_stmt = audit_stmt.where(AuditLog.actor_id == user.id)

        completed_reqs_r, recent_req_r, audit_r = await asyncio.gather(
            db.execute(
                sa_select(Requisition, Decision)
                .join(Decision, Requisition.id == Decision.requisition_id)
                .where(
                    Requisition.qc_done == True,
                    Requisition.qc_done_at.isnot(None),
                    Decision.approved_at.isnot(None)
                )
            ),
            db.execute(recent_req_stmt),
            db.execute(audit_stmt),
        )
        lead_times = []
        for req, dec in completed_reqs_r.all():
            if req.qc_done_at and dec.approved_at:
                dur_days = (req.qc_done_at - dec.approved_at).total_seconds() / 86400.0
                if dur_days >= 0:
                    lead_times.append(dur_days)

        avg_lead_time_days = round(sum(lead_times) / len(lead_times), 1) if lead_times else None
        total_reqs = open_requisitions + delivered_requisitions
        qc_rate = round((delivered_requisitions / total_reqs * 100.0), 1) if total_reqs > 0 else 0.0

        stats = {
            "open_requisitions": open_requisitions,
            "delivered_requisitions": delivered_requisitions,
            "pending_payments": pending_payments,
            "total_vendors": total_vendors,
            "pending_decisions": pending_decisions,
            "confirmed_orders": confirmed_orders,
            "avg_lead_time_days": avg_lead_time_days,
            "total_requisitions": total_reqs,
            "qc_completion_rate": qc_rate,
        }

        recent_requisitions = [] if isinstance(recent_req_r, Exception) else list(recent_req_r.scalars().all())
        recent_audits = [] if isinstance(audit_r, Exception) else list(audit_r.scalars().all())

        pending_cancel_requests = []
        if user.has_management_authority or user.role == UserRole.ADMIN:
            pcr_r = await db.execute(
                sa_select(Requisition)
                .where(
                    Requisition.cancel_requested_at.isnot(None),
                    Requisition.status.notin_([
                        RequisitionStatus.CLOSED.value,
                        RequisitionStatus.CANCELLED.value,
                        RequisitionStatus.REJECTED.value,
                    ]),
                )
                .order_by(Requisition.cancel_requested_at.desc())
                .limit(10)
            )
            pending_cancel_requests = list(pcr_r.scalars().all())

    except Exception as err:
        logger.exception("Failed to load dashboard stats: %s", err)
        stats = {
            "open_requisitions": 0,
            "delivered_requisitions": 0,
            "pending_payments": 0,
            "total_vendors": 0,
            "pending_decisions": 0,
            "confirmed_orders": 0,
            "avg_lead_time_days": None,
            "total_requisitions": 0,
            "qc_completion_rate": 0.0,
        }
        recent_requisitions = []
        recent_audits = []
        pending_cancel_requests = []

    return templates.TemplateResponse(request, "index.html", {
        "user": user,
        "stats": stats,
        "recent_requisitions": recent_requisitions,
        "recent_audits": recent_audits,
        "pending_cancel_requests": pending_cancel_requests,
    })

