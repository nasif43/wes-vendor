"""Regression tests for:
1. Suppressing supplier email & SMS notifications on requisition cancel/reject
2. Chronological partial shipment receiving (received / pending / rejected batches)
   and cumulative SupplierRating defect calculation without inflating ordered_qty
"""

import io
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.auth.models import UserProfile, UserRole
from app.database import get_db
from app.decisions.models import Decision
from app.dependencies import get_current_user
from app.main import app
from app.quotations.models import Quotation
from app.requisitions.models import (
    ReceivedItem,
    Requisition,
    RequisitionStatus,
    RequisitionVendor,
)
from app.vendors.models import Vendor
from app.work_orders.models import SupplierRating, WorkOrder

pytestmark = pytest.mark.asyncio


async def _make_user(db, role: UserRole = UserRole.OPERATIONS_MANAGER, **kwargs) -> UserProfile:
    uid = str(uuid4())
    user = UserProfile(
        id=uid,
        email=f"u_{uid[:8]}@wenerbd.com",
        username=f"u_{uid[:8]}",
        full_name=kwargs.pop("full_name", "Test Manager"),
        role=role,
        is_active=True,
        **kwargs,
    )
    user.set_password("TestPass123!")
    db.add(user)
    await db.flush()
    await db.commit()
    return user


async def _make_vendor(db, name: str = "Alpha Packaging Ltd.") -> Vendor:
    vid = str(uuid4())
    v = Vendor(
        id=vid,
        company_name=name,
        contact_email=f"v_{vid[:8]}@example.com",
        contact_person="Rafiq",
        phone="+8801711000001",
    )
    db.add(v)
    await db.flush()
    await db.commit()
    return v


async def _make_req(
    db,
    creator: UserProfile,
    status: RequisitionStatus = RequisitionStatus.IN_PROGRESS,
    items: list[dict] | None = None,
    title: str = "Carton Boxes Batch",
) -> Requisition:
    req = Requisition(
        id=str(uuid4()),
        title=title,
        item_description="Corrugated export cartons",
        quantity=50,
        unit="pcs",
        items=items
        or [{"name": "Export Carton 5-Ply", "description": "60x40x40cm", "qty": 50, "unit": "pcs"}],
        status=status,
        created_by=creator.id,
    )
    db.add(req)
    await db.flush()
    await db.commit()
    return req


# ---------------------------------------------------------------------------
# 1. Cancel / Reject suppress supplier notifications
# ---------------------------------------------------------------------------


async def test_cancel_requisition_suppresses_supplier_email_and_sms(async_db):
    manager = await _make_user(async_db, role=UserRole.OPERATIONS_MANAGER, is_management=True)
    req = await _make_req(async_db, manager, status=RequisitionStatus.IN_PROGRESS)

    v_pending = await _make_vendor(async_db, "Pending Supplier Co.")
    v_submitted = await _make_vendor(async_db, "Submitted Supplier Co.")

    rv_pending = RequisitionVendor(
        id=str(uuid4()),
        requisition_id=req.id,
        vendor_id=v_pending.id,
        status="pending",
        unique_link_token=str(uuid4()),
    )
    rv_submitted = RequisitionVendor(
        id=str(uuid4()),
        requisition_id=req.id,
        vendor_id=v_submitted.id,
        status="submitted",
        unique_link_token=str(uuid4()),
    )
    async_db.add_all([rv_pending, rv_submitted])
    await async_db.flush()
    async_db.add(
        Quotation(
            id=str(uuid4()),
            requisition_vendor_id=rv_submitted.id,
            submission_type="form",
            form_data={"price": "1000.00"},
        )
    )
    await async_db.commit()

    app.dependency_overrides[get_current_user] = lambda: manager
    app.dependency_overrides[get_db] = lambda: async_db
    transport = ASGITransport(app=app)
    try:
        with (
            patch("app.email.resend.send_batch", new_callable=AsyncMock) as mock_email,
            patch("app.sms.rml.send_sms_batch", new_callable=AsyncMock) as mock_sms,
        ):
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                # Confirm detail page clearly states suppliers won't be notified
                detail_res = await client.get(f"/requisitions/{req.id}")
                assert detail_res.status_code == 200
                assert "notifies pending suppliers" not in detail_res.text.lower()
                assert "will <strong>not</strong> be sent email or SMS notifications" in detail_res.text

                res = await client.post(
                    f"/requisitions/{req.id}/cancel",
                    data={"reason": "Budget deferred"},
                    follow_redirects=False,
                )
            assert res.status_code == 303
            mock_email.assert_not_called()
            mock_sms.assert_not_called()

        await async_db.refresh(req)
        await async_db.refresh(rv_pending)
        await async_db.refresh(rv_submitted)
        assert req.status == RequisitionStatus.CANCELLED
        assert req.rejected_reason == "Budget deferred"
        assert rv_pending.status == "cancelled"
        assert rv_submitted.status == "submitted"
    finally:
        app.dependency_overrides.clear()


async def test_reject_requisition_suppresses_supplier_email_and_sms(async_db):
    manager = await _make_user(async_db, role=UserRole.OPERATIONS_MANAGER, is_management=True)
    req = await _make_req(async_db, manager, status=RequisitionStatus.IN_PROGRESS)

    v_pending = await _make_vendor(async_db, "Pending Reject Supplier")
    rv_pending = RequisitionVendor(
        id=str(uuid4()),
        requisition_id=req.id,
        vendor_id=v_pending.id,
        status="pending",
        unique_link_token=str(uuid4()),
    )
    async_db.add(rv_pending)
    await async_db.commit()

    app.dependency_overrides[get_current_user] = lambda: manager
    app.dependency_overrides[get_db] = lambda: async_db
    transport = ASGITransport(app=app)
    try:
        with (
            patch("app.email.resend.send_batch", new_callable=AsyncMock) as mock_email,
            patch("app.sms.rml.send_sms_batch", new_callable=AsyncMock) as mock_sms,
        ):
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                res = await client.post(
                    f"/requisitions/{req.id}/reject",
                    data={"reason": "Specification withdrawn"},
                    follow_redirects=False,
                )
            assert res.status_code == 303
            mock_email.assert_not_called()
            mock_sms.assert_not_called()

        await async_db.refresh(req)
        await async_db.refresh(rv_pending)
        assert req.status == RequisitionStatus.REJECTED
        assert rv_pending.status == "cancelled"
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 2. Multi-batch partial shipment receiving (received / pending / rejected)
# ---------------------------------------------------------------------------


async def test_chronological_partial_receiving_three_batches_and_rating(async_db, monkeypatch):
    from app import storage

    async def _mock_upload(*args, **kwargs):
        return f"/uploads/{args[1]}"

    monkeypatch.setattr(storage, "upload_file", _mock_upload)

    qc_user = await _make_user(
        async_db,
        role=UserRole.QC_RECEIVER,
        full_name="Warehouse QC",
        can_do_qc=True,
    )
    vendor = await _make_vendor(async_db, "Prime Board Mills")
    req = await _make_req(
        async_db,
        qc_user,
        status=RequisitionStatus.WORK_ORDER_ISSUED,
        items=[{"name": "Export Carton 5-Ply", "description": "60x40x40cm", "qty": 50}],
    )
    rv = RequisitionVendor(
        id=str(uuid4()),
        requisition_id=req.id,
        vendor_id=vendor.id,
        status="submitted",
        unique_link_token=str(uuid4()),
    )
    async_db.add(rv)
    await async_db.flush()

    q = Quotation(
        id=str(uuid4()),
        requisition_vendor_id=rv.id,
        submission_type="form",
        form_data={
            "price": "5000.00",
            "items": [{"name": "Export Carton 5-Ply", "description": "60x40x40cm", "qty": 50, "price": 100.0}],
        },
    )
    async_db.add(q)
    dec = Decision(
        id=str(uuid4()),
        requisition_id=req.id,
        winning_vendor_id=vendor.id,
        decided_by=qc_user.id,
    )
    async_db.add(dec)
    wo = WorkOrder(
        id=str(uuid4()),
        requisition_id=req.id,
        requisition_vendor_id=rv.id,
        vendor_id=vendor.id,
        issued_by=qc_user.id,
        status="issued",
        issued_at=datetime.now(UTC),
        delivery_started_at=datetime.now(UTC),
    )
    async_db.add(wo)
    await async_db.commit()

    app.dependency_overrides[get_current_user] = lambda: qc_user
    app.dependency_overrides[get_db] = lambda: async_db
    transport = ASGITransport(app=app)
    try:
        with (
            patch("app.email.resend.send_batch", new_callable=AsyncMock, return_value=True),
            patch("app.sms.rml.send_sms_batch", new_callable=AsyncMock, return_value=True),
        ):
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                # ── Batch 1: Receive 10 of 50, reject 0 -> 40 pending (NOT rejected!)
                photo1 = {"delivery_photo": ("b1.jpg", io.BytesIO(b"\xff\xd8\xff\xe0batch1"), "image/jpeg")}
                res1 = await client.post(
                    f"/requisitions/{req.id}/receive",
                    data={
                        "challan_number": "CH-B1",
                        "item_index[]": ["0"],
                        "item_name[]": ["Export Carton 5-Ply"],
                        "ordered_qty[]": ["50"],
                        "received_qty[]": ["10"],
                        "rejected_qty[]": ["0"],
                        "unit_price[]": ["100.0"],
                        "rejection_reason[]": [""],
                    },
                    files=photo1,
                    follow_redirects=False,
                )
                assert res1.status_code == 303
                assert "error=" not in res1.headers["location"]

                await async_db.refresh(req)
                assert req.status == RequisitionStatus.RECEIVING
                assert req.received_pieces == 10
                assert req.qc_done is False

                b1_row = (
                    await async_db.execute(select(ReceivedItem).where(ReceivedItem.requisition_id == req.id))
                ).scalar_one()
                assert b1_row.batch_number == 1
                assert float(b1_row.received_qty) == 10.0
                assert float(b1_row.rejected_qty) == 0.0
                assert float(b1_row.pending_qty) == 40.0

                # Receive form & detail page should reflect Batch #2 and 40 remaining open
                form_b2 = await client.get(f"/requisitions/{req.id}/receive")
                assert form_b2.status_code == 200
                assert "Shipment Batch #2" in form_b2.text
                assert "40 open" in form_b2.text
                assert "CH-B1" in form_b2.text

                detail_b1 = await client.get(f"/requisitions/{req.id}")
                assert detail_b1.status_code == 200
                assert "Record Next Shipment (40 pending)" in detail_b1.text
                assert "Shipment Batches" in detail_b1.text

                # Printable HTML /challan matches cumulative batch numbers (payable = 10 * 100 = 1,000)
                challan_b1 = await client.get(f"/requisitions/{req.id}/challan")
                assert challan_b1.status_code == 200
                assert "Cumulative Accepted Payable (BDT):" in challan_b1.text
                assert "BDT 1,000" in challan_b1.text
                assert "PARTIAL RECEIPT (40 pending)" in challan_b1.text
                assert "CH-B1" in challan_b1.text

                # ── Batch 2: Receive 25, reject 2 (crushed corners) -> 13 pending
                res2 = await client.post(
                    f"/requisitions/{req.id}/receive",
                    data={
                        "challan_number": "CH-B2",
                        "item_index[]": ["0"],
                        "item_name[]": ["Export Carton 5-Ply"],
                        "ordered_qty[]": ["50"],
                        "received_qty[]": ["25"],
                        "rejected_qty[]": ["2"],
                        "unit_price[]": ["100.0"],
                        "rejection_reason[]": ["Crushed corners"],
                    },
                    follow_redirects=False,
                )
                assert res2.status_code == 303
                assert "error=" not in res2.headers["location"]

                await async_db.refresh(req)
                assert req.status == RequisitionStatus.RECEIVING
                assert req.received_pieces == 35

                rows_after_b2 = (
                    await async_db.execute(
                        select(ReceivedItem)
                        .where(ReceivedItem.requisition_id == req.id)
                        .order_by(ReceivedItem.batch_number.asc())
                    )
                ).scalars().all()
                assert len(rows_after_b2) == 2
                assert rows_after_b2[1].batch_number == 2
                assert float(rows_after_b2[1].received_qty) == 25.0
                assert float(rows_after_b2[1].rejected_qty) == 2.0
                assert float(rows_after_b2[1].pending_qty) == 13.0

                # ── Validation Guard: Over-receipt (10 + 5 = 15 > 13 remaining) must fail
                res_over = await client.post(
                    f"/requisitions/{req.id}/receive",
                    data={
                        "challan_number": "CH-OVER",
                        "item_index[]": ["0"],
                        "item_name[]": ["Export Carton 5-Ply"],
                        "ordered_qty[]": ["50"],
                        "received_qty[]": ["10"],
                        "rejected_qty[]": ["5"],
                        "unit_price[]": ["100.0"],
                        "rejection_reason[]": ["Too many"],
                    },
                    follow_redirects=False,
                )
                assert res_over.status_code == 303
                assert "error=" in res_over.headers["location"]
                assert "exceeds+remaining+pending+qty" in res_over.headers["location"]

                # ── Validation Guard: Negative qty must fail
                res_neg = await client.post(
                    f"/requisitions/{req.id}/receive",
                    data={
                        "challan_number": "CH-NEG",
                        "item_index[]": ["0"],
                        "item_name[]": ["Export Carton 5-Ply"],
                        "ordered_qty[]": ["50"],
                        "received_qty[]": ["-1"],
                        "rejected_qty[]": ["0"],
                        "unit_price[]": ["100.0"],
                        "rejection_reason[]": [""],
                    },
                    follow_redirects=False,
                )
                assert res_neg.status_code == 303
                assert "Negative+quantity" in res_neg.headers["location"]

                # Confirm neither invalid post added a row
                rows_still_2 = (
                    await async_db.execute(select(ReceivedItem).where(ReceivedItem.requisition_id == req.id))
                ).scalars().all()
                assert len(rows_still_2) == 2

                # ── Batch 3: Final 13 received, 0 rejected, qc_done=True -> 0 pending, CLOSED
                res3 = await client.post(
                    f"/requisitions/{req.id}/receive",
                    data={
                        "challan_number": "CH-B3",
                        "qc_done": "true",
                        "item_index[]": ["0"],
                        "item_name[]": ["Export Carton 5-Ply"],
                        "ordered_qty[]": ["50"],
                        "received_qty[]": ["13"],
                        "rejected_qty[]": ["0"],
                        "unit_price[]": ["100.0"],
                        "rejection_reason[]": [""],
                    },
                    follow_redirects=False,
                )
                assert res3.status_code == 303
                assert "error=" not in res3.headers["location"]

                await async_db.refresh(req)
                await async_db.refresh(wo)
                assert req.status == RequisitionStatus.CLOSED
                assert req.qc_done is True
                assert req.received_pieces == 48
                assert wo.status == "closed"

                rows_all = (
                    await async_db.execute(
                        select(ReceivedItem)
                        .where(ReceivedItem.requisition_id == req.id)
                        .order_by(ReceivedItem.batch_number.asc())
                    )
                ).scalars().all()
                assert len(rows_all) == 3
                assert float(rows_all[2].pending_qty) == 0.0

                # Verify cumulative SupplierRating deduplicated ordered_qty (= 50, NOT 150!)
                rating = (
                    await async_db.execute(select(SupplierRating).where(SupplierRating.work_order_id == wo.id))
                ).scalar_one()
                assert float(rating.ordered_qty) == 50.0
                assert float(rating.received_qty) == 48.0
                assert float(rating.rejected_qty) == 2.0
                assert float(rating.defect_rate_pct) == pytest.approx(4.0, abs=0.01)

                # Final printable /challan reflects all 3 batches & accepted payable = 48 * 100 = 4,800
                challan_final = await client.get(f"/requisitions/{req.id}/challan")
                assert challan_final.status_code == 200
                assert "BDT 4,800" in challan_final.text
                assert "Quality Control: PASSED" in challan_final.text
                for ref in ("CH-B1", "CH-B2", "CH-B3"):
                    assert ref in challan_final.text
    finally:
        app.dependency_overrides.clear()


async def test_partial_receive_defaults_rejected_to_zero_when_omitted(async_db, monkeypatch):
    """Submitting received=10 of 50 with rejected_qty[] omitted must keep 40 pending and 0 rejected."""
    from app import storage

    async def _mock_upload(*args, **kwargs):
        return f"/uploads/{args[1]}"

    monkeypatch.setattr(storage, "upload_file", _mock_upload)

    qc_user = await _make_user(async_db, role=UserRole.QC_RECEIVER, can_do_qc=True)
    req = await _make_req(
        async_db,
        qc_user,
        status=RequisitionStatus.WORK_ORDER_ISSUED,
        items=[{"name": "Bolt M8", "description": "SS304", "qty": 50}],
    )

    app.dependency_overrides[get_current_user] = lambda: qc_user
    app.dependency_overrides[get_db] = lambda: async_db
    transport = ASGITransport(app=app)
    try:
        with (
            patch("app.email.resend.send_batch", new_callable=AsyncMock, return_value=True),
            patch("app.sms.rml.send_sms_batch", new_callable=AsyncMock, return_value=True),
        ):
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                photo = {"delivery_photo": ("p.jpg", io.BytesIO(b"\xff\xd8\xff\xe0img"), "image/jpeg")}
                res = await client.post(
                    f"/requisitions/{req.id}/receive",
                    data={
                        "challan_number": "CH-OMIT",
                        "item_index[]": ["0"],
                        "item_name[]": ["Bolt M8"],
                        "ordered_qty[]": ["50"],
                        "received_qty[]": ["10"],
                        "unit_price[]": ["5.0"],
                    },
                    files=photo,
                    follow_redirects=False,
                )
                assert res.status_code == 303

        row = (
            await async_db.execute(select(ReceivedItem).where(ReceivedItem.requisition_id == req.id))
        ).scalar_one()
        assert float(row.received_qty) == 10.0
        assert float(row.rejected_qty) == 0.0
        assert float(row.pending_qty) == 40.0
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 3. Cancel approval workflow (direct for management, request for others)
# ---------------------------------------------------------------------------


async def test_management_cancel_requires_reason(async_db):
    manager = await _make_user(async_db, role=UserRole.OPERATIONS_MANAGER, is_management=True)
    req = await _make_req(async_db, manager, status=RequisitionStatus.IN_PROGRESS)

    app.dependency_overrides[get_current_user] = lambda: manager
    app.dependency_overrides[get_db] = lambda: async_db
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            res = await client.post(
                f"/requisitions/{req.id}/cancel",
                data={"reason": "   "},
                follow_redirects=False,
            )
            assert res.status_code == 303
            assert "Cancellation+reason+is+required" in res.headers["location"]
        await async_db.refresh(req)
        assert req.status == RequisitionStatus.IN_PROGRESS
    finally:
        app.dependency_overrides.clear()


async def test_non_management_cancel_creates_request_then_management_approves(async_db):
    from app.audit.models import AuditLog

    creator = await _make_user(
        async_db,
        role=UserRole.PROCUREMENT,
        full_name="Omar Buyer",
        is_management=False,
        can_view_quotations=False,
    )
    proc_mgr = await _make_user(
        async_db,
        role=UserRole.PROCUREMENT_MANAGER,
        full_name="Mizanur Manager",
        is_management=False,
        can_view_quotations=False,
    )
    manager = await _make_user(
        async_db,
        role=UserRole.OPERATIONS_MANAGER,
        full_name="Lead Manager",
        is_management=True,
    )
    req = await _make_req(async_db, creator, status=RequisitionStatus.IN_PROGRESS)
    v_pending = await _make_vendor(async_db, "Open Quote Vendor")
    v_submitted = await _make_vendor(async_db, "Quoted Vendor")

    rv_pending = RequisitionVendor(
        id=str(uuid4()),
        requisition_id=req.id,
        vendor_id=v_pending.id,
        status="pending",
        unique_link_token=str(uuid4()),
    )
    rv_submitted = RequisitionVendor(
        id=str(uuid4()),
        requisition_id=req.id,
        vendor_id=v_submitted.id,
        status="submitted",
        unique_link_token=str(uuid4()),
    )
    async_db.add_all([rv_pending, rv_submitted])
    await async_db.flush()
    async_db.add(
        Quotation(
            id=str(uuid4()),
            requisition_vendor_id=rv_submitted.id,
            submission_type="form",
            form_data={"price": "2500.00"},
        )
    )
    await async_db.commit()

    transport = ASGITransport(app=app)
    try:
        with (
            patch("app.email.resend.get_cc_emails", new_callable=AsyncMock, return_value=["cc1@wenerbd.cloud", "md@wenerbd.cloud"]),
            patch("app.email.resend.send_batch", new_callable=AsyncMock, return_value=True) as mock_email,
            patch("app.sms.rml.send_sms_batch", new_callable=AsyncMock) as mock_sms,
        ):
            # 1) Non-management creator sees "Request Cancel" and submits a request
            app.dependency_overrides[get_current_user] = lambda: creator
            app.dependency_overrides[get_db] = lambda: async_db
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                d_before = await client.get(f"/requisitions/{req.id}")
                assert d_before.status_code == 200
                assert "Request Cancel" in d_before.text
                assert "Submit Cancel Request" in d_before.text

                res_req = await client.post(
                    f"/requisitions/{req.id}/cancel",
                    data={"reason": "Duplicate requisition"},
                    follow_redirects=False,
                )
                assert res_req.status_code == 303
                assert "management+approval" in res_req.headers["location"]

                # CC list + procurement_manager must receive request email (blind-safe, no suppliers)
                assert mock_email.call_count == 1
                req_payload = mock_email.call_args.args[0][0]
                assert req_payload["to"] == ["cc1@wenerbd.cloud"]
                assert set(req_payload["cc"]) == {"md@wenerbd.cloud", proc_mgr.email}
                assert req.reference_code in req_payload["subject"]
                assert "Cancellation Requested" in req_payload["subject"]
                assert req.title in req_payload["html"]
                assert "Duplicate requisition" in req_payload["html"]
                assert "Export Carton 5-Ply" in req_payload["html"]
                assert "50 pcs" in req_payload["html"]
                assert "2500" not in req_payload["html"]
                assert v_pending.contact_email not in str(req_payload)
                assert v_submitted.contact_email not in str(req_payload)

                await async_db.refresh(req)
                await async_db.refresh(rv_pending)
                assert req.status == RequisitionStatus.IN_PROGRESS
                assert req.has_pending_cancel_request is True
                assert req.cancel_requested_by == creator.id
                assert req.cancel_request_reason == "Duplicate requisition"
                assert rv_pending.status == "pending"

                # Duplicate pending request blocked (no extra email)
                res_dup = await client.post(
                    f"/requisitions/{req.id}/cancel",
                    data={"reason": "Second try"},
                    follow_redirects=False,
                )
                assert res_dup.status_code == 303
                assert "already+pending" in res_dup.headers["location"]
                assert mock_email.call_count == 1

                # Non-management CANNOT approve or decline their own request
                res_self_app = await client.post(
                    f"/requisitions/{req.id}/cancel-request/approve",
                    follow_redirects=False,
                )
                assert res_self_app.status_code == 303
                assert "Permission+denied" in res_self_app.headers["location"]

                res_self_dec = await client.post(
                    f"/requisitions/{req.id}/cancel-request/decline",
                    follow_redirects=False,
                )
                assert res_self_dec.status_code == 303
                assert "Permission+denied" in res_self_dec.headers["location"]

                # Non-management dashboard does NOT show management approval banner
                dash_user = await client.get("/")
                assert dash_user.status_code == 200
                assert "Cancellation Requests Awaiting Approval" not in dash_user.text

                # Creator sees pending banner without approve/decline buttons
                d_after = await client.get(f"/requisitions/{req.id}")
                assert d_after.status_code == 200
                assert "Cancellation Request Pending Approval" in d_after.text
                assert "Approve &amp; Cancel Order" not in d_after.text

            # 2) Management sees banner on dashboard, badge on list, and approves
            app.dependency_overrides[get_current_user] = lambda: manager
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                dash_mgmt = await client.get("/")
                assert dash_mgmt.status_code == 200
                assert "Cancellation Requests Awaiting Approval" in dash_mgmt.text
                assert req.reference_code in dash_mgmt.text

                list_res = await client.get("/requisitions?status_filter=all")
                assert list_res.status_code == 200
                assert "Cancel Req Pending" in list_res.text

                d_mgmt = await client.get(f"/requisitions/{req.id}")
                assert d_mgmt.status_code == 200
                assert "Approve &amp; Cancel Order" in d_mgmt.text
                assert "Decline Request" in d_mgmt.text

                app_res = await client.post(
                    f"/requisitions/{req.id}/cancel-request/approve",
                    data={"note": "Confirmed duplicate"},
                    follow_redirects=False,
                )
                assert app_res.status_code == 303
                assert "approved" in app_res.headers["location"]

            # Approval emails requesting officer (+ procurement_manager CC for exec) — never suppliers
            assert mock_email.call_count == 2
            dec_payload = mock_email.call_args.args[0][0]
            assert dec_payload["to"] == [creator.email]
            assert dec_payload["cc"] == [proc_mgr.email]
            assert "Approved" in dec_payload["subject"]
            assert req.reference_code in dec_payload["subject"]
            assert "Duplicate requisition" in dec_payload["html"]
            assert "Confirmed duplicate" in dec_payload["html"]
            assert v_pending.contact_email not in str(dec_payload)
            assert v_submitted.contact_email not in str(dec_payload)
            mock_sms.assert_not_called()

        await async_db.refresh(req)
        await async_db.refresh(rv_pending)
        await async_db.refresh(rv_submitted)
        assert req.status == RequisitionStatus.CANCELLED
        assert req.has_pending_cancel_request is False
        assert "Duplicate requisition" in (req.rejected_reason or "")
        assert "Confirmed duplicate" in (req.rejected_reason or "")
        assert rv_pending.status == "cancelled"
        assert rv_submitted.status == "submitted"

        actions = (
            await async_db.execute(select(AuditLog.action).where(AuditLog.entity_id == req.id))
        ).scalars().all()
        assert "CANCELLATION_REQUESTED" in actions
        assert "CANCELLATION_REQUEST_APPROVED" in actions
    finally:
        app.dependency_overrides.clear()


async def test_management_decline_cancel_request_keeps_order_active(async_db):
    from app.audit.models import AuditLog

    creator = await _make_user(
        async_db,
        role=UserRole.PROCUREMENT,
        full_name="Omar Buyer",
        is_management=False,
        can_view_quotations=False,
    )
    manager = await _make_user(
        async_db,
        role=UserRole.OPERATIONS_MANAGER,
        full_name="Lead Manager",
        is_management=True,
    )
    req = await _make_req(async_db, creator, status=RequisitionStatus.AWARDED)
    v_pending = await _make_vendor(async_db, "Awarded Pending Vendor")
    rv_pending = RequisitionVendor(
        id=str(uuid4()),
        requisition_id=req.id,
        vendor_id=v_pending.id,
        status="pending",
        unique_link_token=str(uuid4()),
    )
    async_db.add(rv_pending)
    await async_db.commit()

    transport = ASGITransport(app=app)
    try:
        with (
            patch("app.email.resend.get_cc_emails", new_callable=AsyncMock, return_value=["cc@wenerbd.cloud"]),
            patch("app.email.resend.send_batch", new_callable=AsyncMock, return_value=True) as mock_email,
            patch("app.sms.rml.send_sms_batch", new_callable=AsyncMock) as mock_sms,
        ):
            # Creator submits request
            app.dependency_overrides[get_current_user] = lambda: creator
            app.dependency_overrides[get_db] = lambda: async_db
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                res_req = await client.post(
                    f"/requisitions/{req.id}/cancel",
                    data={"reason": "Thought stock arrived"},
                    follow_redirects=False,
                )
                assert res_req.status_code == 303

            # Management declines
            app.dependency_overrides[get_current_user] = lambda: manager
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                res_dec = await client.post(
                    f"/requisitions/{req.id}/cancel-request/decline",
                    data={"note": "Still needed for Line 2"},
                    follow_redirects=False,
                )
                assert res_dec.status_code == 303
                assert "declined" in res_dec.headers["location"]

            assert mock_email.call_count == 2
            dec_payload = mock_email.call_args.args[0][0]
            assert dec_payload["to"] == [creator.email]
            assert "Declined" in dec_payload["subject"]
            assert req.reference_code in dec_payload["subject"]
            assert "Thought stock arrived" in dec_payload["html"]
            assert "Still needed for Line 2" in dec_payload["html"]
            assert v_pending.contact_email not in str(dec_payload)
            mock_sms.assert_not_called()

        await async_db.refresh(req)
        await async_db.refresh(rv_pending)
        assert req.status == RequisitionStatus.AWARDED
        assert req.has_pending_cancel_request is False
        assert req.cancel_requested_by is None
        assert req.cancel_requested_at is None
        assert req.cancel_request_reason is None
        assert rv_pending.status == "pending"

        actions = (
            await async_db.execute(select(AuditLog.action).where(AuditLog.entity_id == req.id))
        ).scalars().all()
        assert "CANCELLATION_REQUEST_DECLINED" in actions
    finally:
        app.dependency_overrides.clear()


async def test_procurement_manager_cancel_request_does_not_cc_executive(async_db):
    """Asymmetrical CC rule: manager cancel request & decision emails must NEVER CC executives."""
    exec_user = await _make_user(
        async_db,
        role=UserRole.PROCUREMENT,
        full_name="Omar Exec",
        is_management=False,
        can_view_quotations=False,
    )
    proc_mgr = await _make_user(
        async_db,
        role=UserRole.PROCUREMENT_MANAGER,
        full_name="Mizanur Mgr",
        is_management=False,
        can_view_quotations=False,
    )
    mgmt = await _make_user(
        async_db,
        role=UserRole.OPERATIONS_MANAGER,
        full_name="Ops Mgmt",
        is_management=True,
    )
    req = await _make_req(async_db, proc_mgr, status=RequisitionStatus.IN_PROGRESS)

    transport = ASGITransport(app=app)
    try:
        with (
            patch("app.email.resend.get_cc_emails", new_callable=AsyncMock, return_value=["md@wenerbd.cloud"]),
            patch("app.email.resend.send_batch", new_callable=AsyncMock, return_value=True) as mock_email,
        ):
            app.dependency_overrides[get_current_user] = lambda: proc_mgr
            app.dependency_overrides[get_db] = lambda: async_db
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                await client.post(
                    f"/requisitions/{req.id}/cancel",
                    data={"reason": "Vendor out of stock"},
                    follow_redirects=False,
                )
            req_payload = mock_email.call_args.args[0][0]
            assert req_payload["to"] == ["md@wenerbd.cloud"]
            assert exec_user.email not in str(req_payload)

            app.dependency_overrides[get_current_user] = lambda: mgmt
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                await client.post(
                    f"/requisitions/{req.id}/cancel-request/approve",
                    data={"note": "Noted"},
                    follow_redirects=False,
                )
            dec_payload = mock_email.call_args.args[0][0]
            assert dec_payload["to"] == [proc_mgr.email]
            assert "cc" not in dec_payload
            assert exec_user.email not in str(dec_payload)
    finally:
        app.dependency_overrides.clear()
