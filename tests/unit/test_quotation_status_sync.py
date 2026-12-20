"""Regression tests for RequisitionVendor submitted-status sync (REQ-FF58DB0F root cause)."""

import uuid
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text

from app.auth.models import UserProfile, UserRole
from app.database import get_db
from app.dependencies import get_current_user
from app.main import app
from app.quotations.models import Quotation
from app.requisitions.models import Requisition, RequisitionStatus, RequisitionVendor
from app.vendors.models import Vendor


async def _seed_desynced_requisition(db):
    """Create a requisition with 2 invited vendors: 1 quoted (but desynced status='pending') and 1 truly pending."""
    admin = UserProfile(
        id=str(uuid.uuid4()),
        email="admin-sync@wenerbd.com",
        username="admin_sync",
        full_name="Admin Sync",
        role=UserRole.ADMIN,
        can_view_quotations=True,
        can_view_all_requisitions=True,
        is_management=True,
        can_access_audit=True,
        can_access_users=True,
        can_access_settings=True,
    )
    v_quoted = Vendor(
        id=str(uuid.uuid4()),
        company_name="Dynamic Dreams",
        contact_email="dynamic@example.com",
        contact_person="Rafiq",
        phone="01711000001",
    )
    v_pending = Vendor(
        id=str(uuid.uuid4()),
        company_name="Pending Printers",
        contact_email="pending@example.com",
        contact_person="Karim",
        phone="01711000002",
    )
    req = Requisition(
        id=str(uuid.uuid4()),
        title="Wener Product Price List",
        quantity=30000,
        unit="pcs",
        status=RequisitionStatus.IN_PROGRESS,
        created_by=admin.id,
    )
    rv_quoted = RequisitionVendor(
        id=str(uuid.uuid4()),
        requisition_id=req.id,
        vendor_id=v_quoted.id,
        status="pending",  # Simulates the historical corruption from flagged -> pending
        negotiation_version=1,
    )
    rv_pending = RequisitionVendor(
        id=str(uuid.uuid4()),
        requisition_id=req.id,
        vendor_id=v_pending.id,
        status="pending",
        negotiation_version=1,
    )
    quote = Quotation(
        id=str(uuid.uuid4()),
        requisition_vendor_id=rv_quoted.id,
        submission_type="form",
        form_data={"price": "86380.00", "currency": "BDT", "delivery_days": "7"},
        quote_version=1,
    )
    db.add_all([admin, v_quoted, v_pending, req, rv_quoted, rv_pending, quote])
    await db.commit()
    return admin, req, rv_quoted, rv_pending, quote


@pytest.mark.asyncio
async def test_is_submitted_property_handles_desynced_link(async_db):
    _, _, rv_quoted, rv_pending, _ = await _seed_desynced_requisition(async_db)

    res_q = await async_db.execute(select(RequisitionVendor).where(RequisitionVendor.id == rv_quoted.id))
    res_p = await async_db.execute(select(RequisitionVendor).where(RequisitionVendor.id == rv_pending.id))
    loaded_quoted = res_q.scalar_one()
    loaded_pending = res_p.scalar_one()

    assert loaded_quoted.status == "pending"
    assert loaded_quoted.is_submitted is True
    assert loaded_pending.is_submitted is False


@pytest.mark.asyncio
async def test_update_quotation_status_blocks_reset_to_pending(async_db):
    admin, _, rv_quoted, rv_pending, _ = await _seed_desynced_requisition(async_db)
    # Set rv_quoted to submitted first
    rv_quoted.status = "submitted"
    await async_db.commit()

    async def override_db():
        yield async_db

    async def override_user():
        return admin

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = override_user
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1. Attempting to downgrade a quoted link back to 'pending' must be rejected
            resp = await client.post(
                f"/quotations/detail/{rv_quoted.id}/status",
                data={"status": "pending"},
                follow_redirects=False,
            )
            assert resp.status_code == 303
            assert "Cannot+reset+a+submitted+quotation+back+to+pending" in resp.headers["location"]

            await async_db.refresh(rv_quoted)
            assert rv_quoted.status == "submitted"

            # 2. Attempting to mark an unquoted link as 'submitted' must also be rejected
            resp2 = await client.post(
                f"/quotations/detail/{rv_pending.id}/status",
                data={"status": "submitted"},
                follow_redirects=False,
            )
            assert resp2.status_code == 303
            assert "Cannot+update+status+before+supplier+submits" in resp2.headers["location"]

            await async_db.refresh(rv_pending)
            assert rv_pending.status == "pending"
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_quotation_inbox_counts_desynced_submitted_quote_accurately(async_db):
    admin, _, _, _, _ = await _seed_desynced_requisition(async_db)

    async def override_db():
        yield async_db

    async def override_user():
        return admin

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = override_user
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.get("/quotations/inbox")
            assert resp.status_code == 200
            html = resp.text
            assert "1/2 Submitted" in html
            assert "1 Awaiting Response" in html
            assert "0/2 Submitted" not in html
            assert "⏳" not in html
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_resend_supplier_link_blocks_desynced_quoted_supplier(async_db):
    admin, req, rv_quoted, _, _ = await _seed_desynced_requisition(async_db)

    async def override_db():
        yield async_db

    async def override_user():
        return admin

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = override_user
    try:
        with patch("app.email.resend.send_batch", new_callable=AsyncMock) as mock_send:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                resp = await client.post(
                    f"/requisitions/{req.id}/resend-link/{rv_quoted.id}",
                    follow_redirects=False,
                )
                assert resp.status_code == 303
                assert "Supplier+already+submitted" in resp.headers["location"]
                mock_send.assert_not_called()
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_self_heal_sql_repairs_desynced_pending_only(async_db):
    _, _, rv_quoted, rv_pending, _ = await _seed_desynced_requisition(async_db)

    await async_db.execute(text("""
        UPDATE requisition_vendors
        SET status = 'submitted'
        WHERE status = 'pending'
          AND id IN (SELECT DISTINCT requisition_vendor_id FROM quotations)
    """))
    await async_db.commit()

    await async_db.refresh(rv_quoted)
    await async_db.refresh(rv_pending)
    assert rv_quoted.status == "submitted"
    assert rv_pending.status == "pending"


@pytest.mark.asyncio
async def test_active_vendor_links_deduplicates_v1_and_v2(async_db):
    admin, req, rv_quoted, rv_pending, _ = await _seed_desynced_requisition(async_db)
    # Add a v2 negotiation link for the already-quoted supplier (Dynamic Dreams)
    rv_v2 = RequisitionVendor(
        id=str(uuid.uuid4()),
        requisition_id=req.id,
        vendor_id=rv_quoted.vendor_id,
        status="pending",
        is_shortlisted=True,
        negotiation_version=2,
    )
    req.status = RequisitionStatus.NEGOTIATING
    async_db.add(rv_v2)
    await async_db.commit()

    res = await async_db.execute(select(Requisition).where(Requisition.id == req.id))
    loaded = res.scalar_one()

    # Raw table has 3 links (2 v1 + 1 v2) for 2 unique suppliers
    assert len(loaded.vendor_links) == 3
    # During NEGOTIATING: active_vendor_links returns 2 unique suppliers, preferring v2 (pending)
    active = loaded.active_vendor_links
    assert len(active) == 2
    by_vendor = {l.vendor_id: l for l in active}
    assert by_vendor[rv_quoted.vendor_id].negotiation_version == 2
    assert by_vendor[rv_quoted.vendor_id].is_submitted is False

    # After moving to AWARDED (e.g. awarded on v1 without v2 response): keeps submitted v1 link
    loaded.status = RequisitionStatus.AWARDED
    await async_db.commit()
    active_post = loaded.active_vendor_links
    assert len(active_post) == 2
    by_vendor_post = {l.vendor_id: l for l in active_post}
    assert by_vendor_post[rv_quoted.vendor_id].id == rv_quoted.id
    assert by_vendor_post[rv_quoted.vendor_id].is_submitted is True


@pytest.mark.asyncio
async def test_issue_work_order_blocks_duplicate_across_v1_and_v2_links(async_db):
    from app.decisions.models import Decision
    from app.work_orders.models import WorkOrder

    admin, req, rv_v1, _, _ = await _seed_desynced_requisition(async_db)
    rv_v1.status = "submitted"
    rv_v2 = RequisitionVendor(
        id=str(uuid.uuid4()),
        requisition_id=req.id,
        vendor_id=rv_v1.vendor_id,
        status="submitted",
        is_shortlisted=True,
        negotiation_version=2,
    )
    req.status = RequisitionStatus.AWARDED
    dec = Decision(
        requisition_id=req.id,
        winning_vendor_id=rv_v1.vendor_id,
        decided_by=admin.id,
        management_approved=True,
    )
    existing_wo = WorkOrder(
        requisition_id=req.id,
        vendor_id=rv_v1.vendor_id,
        requisition_vendor_id=rv_v2.id,
        issued_by=admin.id,
        status="issued",
    )
    async_db.add_all([rv_v2, dec, existing_wo])
    await async_db.commit()

    async def override_db():
        yield async_db

    async def override_user():
        return admin

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = override_user
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # Trying to issue a second WO on the v1 link for the same supplier must be rejected
            resp = await client.post(
                f"/work-orders/issue/{req.id}/{rv_v1.id}",
                follow_redirects=False,
            )
            assert resp.status_code == 303
            assert "Work+order+already+issued" in resp.headers["location"]

            wos = (await async_db.execute(select(WorkOrder).where(WorkOrder.requisition_id == req.id))).scalars().all()
            assert len(wos) == 1
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_create_decision_rejects_cancelled_or_invalid_without_orphan(async_db):
    from app.decisions.models import Decision

    admin, req, rv_quoted, _, _ = await _seed_desynced_requisition(async_db)
    req.status = RequisitionStatus.CANCELLED
    await async_db.commit()

    async def override_db():
        yield async_db

    async def override_user():
        return admin

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = override_user
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.post(
                f"/decisions/new/{req.id}/{rv_quoted.vendor_id}",
                follow_redirects=False,
            )
            assert resp.status_code == 303
            assert "Cannot+award" in resp.headers["location"]

            decs = (await async_db.execute(select(Decision).where(Decision.requisition_id == req.id))).scalars().all()
            assert len(decs) == 0
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_vendor_quote_blocks_late_unsubmitted_after_award_but_allows_thanks(async_db):
    _, req, rv_quoted, rv_pending, _ = await _seed_desynced_requisition(async_db)
    req.status = RequisitionStatus.WORK_ORDER_ISSUED
    await async_db.commit()

    async def override_db():
        yield async_db

    app.dependency_overrides[get_db] = override_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # Unsubmitted vendor link is blocked once requisition is awarded/WO issued
            resp_pending = await client.get(f"/vendor-quote/{rv_pending.unique_link_token}")
            assert resp_pending.status_code == 403

            # Already-submitted vendor still sees their confirmation page cleanly
            resp_quoted = await client.get(f"/vendor-quote/{rv_quoted.unique_link_token}")
            assert resp_quoted.status_code == 200
    finally:
        app.dependency_overrides.clear()
