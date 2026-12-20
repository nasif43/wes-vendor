"""Unit tests for dynamic customizable Reports & Analytics filtering, calendar dates, and blind pricing."""
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from app.auth.models import UserProfile, UserRole
from app.decisions.models import Decision
from app.quotations.models import Quotation
from app.reports.routes import _build_report_context, _canonical_status
from app.requisitions.models import Requisition, RequisitionStatus, RequisitionVendor
from app.vendors.models import Vendor


def test_canonical_status_collapses_legacy_aliases_to_9_states():
    assert _canonical_status(RequisitionStatus.SUBMITTED) == "awarded"
    assert _canonical_status(RequisitionStatus.RECEIVED) == "receiving"
    assert _canonical_status(RequisitionStatus.REJECTED) == "cancelled"
    assert _canonical_status(RequisitionStatus.WORK_ORDER_ISSUED) == "work_order_issued"


@pytest.mark.asyncio
async def test_reports_calendar_range_single_date_and_blind_pricing(async_db):
    mgmt = UserProfile(
        id=str(uuid4()),
        email="mgmt_rep@wenerbd.com",
        full_name="Mgmt Rep",
        role=UserRole.MANAGEMENT,
        is_management=True,
        can_view_all_requisitions=True,
        can_view_quotations=True,
    )
    proc = UserProfile(
        id=str(uuid4()),
        email="proc_rep@wenerbd.com",
        full_name="Blind Officer",
        role=UserRole.PROCUREMENT,
        can_view_all_requisitions=True,
        can_view_quotations=False,
    )
    vendor = Vendor(
        id=str(uuid4()),
        company_name="Jewel Graphics",
        contact_email="jewel@example.com",
        phone="01711112222",
    )
    async_db.add_all([mgmt, proc, vendor])
    await async_db.flush()

    r_oct = Requisition(
        id=str(uuid4()),
        title="October Carton Order",
        status=RequisitionStatus.CLOSED,
        payment_status="paid",
        qc_done=True,
        created_by=proc.id,
        created_at=datetime(2026, 10, 10, 6, 0, tzinfo=UTC),
        qc_done_at=datetime(2026, 10, 15, 6, 0, tzinfo=UTC),
    )
    r_dec = Requisition(
        id=str(uuid4()),
        title="December Polymer Order",
        status=RequisitionStatus.IN_PROGRESS,
        payment_status="pending",
        qc_done=False,
        created_by=proc.id,
        created_at=datetime(2026, 12, 18, 6, 0, tzinfo=UTC),
    )
    async_db.add_all([r_oct, r_dec])
    await async_db.flush()

    rv = RequisitionVendor(
        id=str(uuid4()),
        requisition_id=r_oct.id,
        vendor_id=vendor.id,
        status="submitted",
    )
    async_db.add(rv)
    await async_db.flush()

    q = Quotation(
        id=str(uuid4()),
        requisition_vendor_id=rv.id,
        submission_type="form",
        form_data={"price": 45000.0},
        quote_version=1,
    )
    dec = Decision(
        id=str(uuid4()),
        requisition_id=r_oct.id,
        winning_vendor_id=vendor.id,
        decided_by=mgmt.id,
        management_approved=True,
        approved_at=datetime(2026, 10, 11, 6, 0, tzinfo=UTC),
    )
    async_db.add_all([q, dec])
    await async_db.commit()

    # 1. Range filter matches October only
    ctx_oct = await _build_report_context(
        async_db,
        mgmt,
        date_mode="range",
        date_from="2026-10-01",
        date_to="2026-10-31",
    )
    assert ctx_oct["kpis"]["total_count"] == 1
    assert ctx_oct["report_data"][0]["requisition"].title == "October Carton Order"
    assert ctx_oct["kpis"]["total_value"] == 45000.0
    assert ctx_oct["kpis"]["avg_lead_days"] == 4.0

    # 2. Single-date calendar filter matches December 18 only
    ctx_single = await _build_report_context(
        async_db,
        mgmt,
        date_mode="single",
        date_on="2026-12-18",
    )
    assert ctx_single["kpis"]["total_count"] == 1
    assert ctx_single["report_data"][0]["requisition"].title == "December Polymer Order"

    # 3. Blind procurement user MUST NOT receive awarded_value or total_value
    ctx_blind = await _build_report_context(async_db, proc)
    assert ctx_blind["can_see_prices"] is False
    assert ctx_blind["kpis"]["total_value"] is None
    assert all(row["awarded_value"] is None for row in ctx_blind["report_data"])
