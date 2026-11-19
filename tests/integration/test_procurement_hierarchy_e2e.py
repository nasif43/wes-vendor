import io
from datetime import UTC, datetime
from uuid import uuid4
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.auth.models import UserProfile, UserRole
from app.database import get_db
from app.dependencies import get_current_user
from app.main import app
from app.requisitions.models import (
    Requisition,
    RequisitionStatus,
    RequisitionVendor,
)
from app.vendors.models import Vendor
from app.work_orders.models import WorkOrder
from app.work_orders.service import send_work_order_email

@pytest.fixture
def client_with_db(async_db):
    app.dependency_overrides[get_db] = lambda: async_db
    transport = ASGITransport(app=app)
    client = AsyncClient(transport=transport, base_url="http://test")
    yield client, async_db
    app.dependency_overrides.clear()


async def _create_user(db, role: UserRole, email: str, username: str, full_name: str, **kwargs):
    user = UserProfile(
        id=str(uuid4()),
        email=email,
        username=username,
        full_name=full_name,
        role=role,
        is_active=True,
        **kwargs,
    )
    user.set_password("SecurePass123!")
    db.add(user)
    await db.flush()
    await db.commit()
    return user


async def _create_vendor(db, name: str, email: str):
    vendor = Vendor(
        id=str(uuid4()),
        company_name=name,
        contact_email=email,
        contact_person=f"Manager at {name}",
        phone="+8801700000000",
        is_active=True,
        is_temporary=False,
    )
    db.add(vendor)
    await db.flush()
    await db.commit()
    return vendor


async def _create_requisition(db, creator: UserProfile, title: str):
    req = Requisition(
        id=str(uuid4()),
        title=title,
        item_description="Test items for procurement flow",
        quantity=5,
        unit="units",
        items=[{"name": "Item A", "description": "Spec A", "qty": 5, "unit": "units"}],
        status=RequisitionStatus.DRAFT,
        created_by=creator.id,
    )
    db.add(req)
    await db.flush()
    await db.commit()
    return req


async def test_admin_creates_and_updates_procurement_manager_and_executive(client_with_db):
    """Functionally test user creation and permission editing routes for both roles."""
    client, db = client_with_db

    admin = await _create_user(
        db,
        role=UserRole.ADMIN,
        email="admin_hier@wenerbd.cloud",
        username="admin_hier",
        full_name="Admin Hierarchy",
        can_access_users=True,
    )
    app.dependency_overrides[get_current_user] = lambda: admin

    # 1. Create a Procurement Manager via form POST
    resp_mgr = await client.post(
        "/users/new",
        data={
            "email": "farhana.mgr@wenerbd.cloud",
            "username": "farhana_mgr",
            "full_name": "Farhana Manager",
            "password": "Password123!",
            "role": "procurement_manager",
            "can_view_quotations": "true",
            "can_view_all_requisitions": "true",
        },
        follow_redirects=False,
    )
    assert resp_mgr.status_code == 303

    # Verify Manager in DB
    res = await db.execute(select(UserProfile).where(UserProfile.email == "farhana.mgr@wenerbd.cloud"))
    mgr_in_db = res.scalar_one_or_none()
    assert mgr_in_db is not None
    assert mgr_in_db.role == UserRole.PROCUREMENT_MANAGER
    assert mgr_in_db.is_procurement is True
    assert mgr_in_db.is_procurement_manager is True
    assert mgr_in_db.is_procurement_executive is False

    # 2. Create a Procurement Executive via form POST
    resp_exec = await client.post(
        "/users/new",
        data={
            "email": "kamal.exec@wenerbd.cloud",
            "username": "kamal_exec",
            "full_name": "Kamal Executive",
            "password": "Password123!",
            "role": "procurement",
        },
        follow_redirects=False,
    )
    assert resp_exec.status_code == 303

    res_exec = await db.execute(select(UserProfile).where(UserProfile.email == "kamal.exec@wenerbd.cloud"))
    exec_in_db = res_exec.scalar_one_or_none()
    assert exec_in_db is not None
    assert exec_in_db.role == UserRole.PROCUREMENT
    assert exec_in_db.is_procurement is True
    assert exec_in_db.is_procurement_manager is False
    assert exec_in_db.is_procurement_executive is True

    # 3. Promote Executive to Manager via permissions update route
    resp_update = await client.post(
        f"/users/{exec_in_db.id}/permissions",
        data={
            "role": "procurement_manager",
            "full_name": "Kamal Executive (Promoted)",
            "can_view_quotations": "true",
            "can_view_all_requisitions": "true",
        },
        follow_redirects=False,
    )
    assert resp_update.status_code == 303
    await db.refresh(exec_in_db)
    assert exec_in_db.role == UserRole.PROCUREMENT_MANAGER
    assert exec_in_db.is_procurement_manager is True

    app.dependency_overrides.clear()


async def test_executive_rfq_dispatch_automatically_ccs_procurement_manager(client_with_db):
    """When a Procurement Executive invites vendors, the Procurement Manager is CC'd."""
    client, db = client_with_db

    # Create Manager and Executive in DB
    manager = await _create_user(
        db,
        role=UserRole.PROCUREMENT_MANAGER,
        email="proc_mgr_rfq@wenerbd.cloud",
        username="proc_mgr_rfq",
        full_name="Procurement Manager RFQ",
    )
    executive = await _create_user(
        db,
        role=UserRole.PROCUREMENT,
        email="proc_exec_rfq@wenerbd.cloud",
        username="proc_exec_rfq",
        full_name="Procurement Executive RFQ",
    )
    vendor = await _create_vendor(db, "Apex Supplies Ltd", "sales@apexsupplies.com")

    # Executive creates requisition
    req = await _create_requisition(db, creator=executive, title="Office Network Switches")

    # Log in as Executive
    app.dependency_overrides[get_current_user] = lambda: executive

    captured_emails = []

    async def fake_send_batch(params):
        captured_emails.extend(params)
        return True

    with patch("app.requisitions.routes_selection.send_batch", side_effect=fake_send_batch), \
         patch("app.email.resend.send_batch", side_effect=fake_send_batch):

        resp = await client.post(
            f"/requisitions/{req.id}/select-vendors",
            data={"vendor_ids": [vendor.id]},
            follow_redirects=False,
        )
        assert resp.status_code == 303

    # Verify that the outgoing RFQ email to the vendor contains the Procurement Manager in CC!
    assert len(captured_emails) == 1
    rfq_email = captured_emails[0]
    assert rfq_email["to"] == ["sales@apexsupplies.com"]
    assert "cc" in rfq_email
    assert "proc_mgr_rfq@wenerbd.cloud" in rfq_email["cc"]

    app.dependency_overrides.clear()


async def test_manager_rfq_dispatch_does_not_cc_executive(client_with_db):
    """When a Procurement Manager invites vendors, Executives are NOT CC'd."""
    client, db = client_with_db

    manager = await _create_user(
        db,
        role=UserRole.PROCUREMENT_MANAGER,
        email="proc_mgr_solo@wenerbd.cloud",
        username="proc_mgr_solo",
        full_name="Solo Manager",
    )
    executive = await _create_user(
        db,
        role=UserRole.PROCUREMENT,
        email="proc_exec_excluded@wenerbd.cloud",
        username="proc_exec_excluded",
        full_name="Excluded Executive",
    )
    vendor = await _create_vendor(db, "Bengal Heavy Machinery", "info@bengalheavy.com")

    req = await _create_requisition(db, creator=manager, title="Forklift Maintenance Kit")

    app.dependency_overrides[get_current_user] = lambda: manager

    captured_emails = []

    async def fake_send_batch(params):
        captured_emails.extend(params)
        return True

    with patch("app.requisitions.routes_selection.send_batch", side_effect=fake_send_batch), \
         patch("app.email.resend.send_batch", side_effect=fake_send_batch):

        resp = await client.post(
            f"/requisitions/{req.id}/select-vendors",
            data={"vendor_ids": [vendor.id]},
            follow_redirects=False,
        )
        assert resp.status_code == 303

    assert len(captured_emails) == 1
    rfq_email = captured_emails[0]
    # Executive must NOT be in CC
    if "cc" in rfq_email:
        assert "proc_exec_excluded@wenerbd.cloud" not in rfq_email["cc"]

    app.dependency_overrides.clear()


async def test_supplier_quote_submission_notifies_executive_and_ccs_manager(client_with_db):
    """When a supplier submits a quotation, the executive gets notified and the manager is CC'd."""
    client, db = client_with_db

    manager = await _create_user(
        db,
        role=UserRole.PROCUREMENT_MANAGER,
        email="mgr_quote_sub@wenerbd.cloud",
        username="mgr_quote_sub",
        full_name="Manager Quote Sub",
    )
    executive = await _create_user(
        db,
        role=UserRole.PROCUREMENT,
        email="exec_quote_sub@wenerbd.cloud",
        username="exec_quote_sub",
        full_name="Executive Quote Sub",
        can_view_quotations=False,  # Blind procurement mode
    )
    vendor = await _create_vendor(db, "National Paper Mills", "orders@nationalpaper.com")

    req = await _create_requisition(db, creator=executive, title="A4 Printing Paper 500 Reams")
    token = str(uuid4())
    link = RequisitionVendor(
        id=str(uuid4()),
        requisition_id=req.id,
        vendor_id=vendor.id,
        unique_link_token=token,
        status="pending",
    )
    db.add(link)
    await db.flush()
    await db.commit()

    captured_emails = []

    async def fake_send_batch(params):
        captured_emails.extend(params)
        return True

    with patch("app.email.resend.send_batch", side_effect=fake_send_batch), \
         patch("app.quotations.routes_vendor.upload_file", new=AsyncMock(return_value="/uploads/mock_quote.pdf")):

        # Vendor submits quote via public submission route with mandatory document upload
        form_data = {
            "submission_type": "online",
            "price": "250000",
            "payment_terms": "30 days net",
            "warranty": "Standard manufacturer warranty",
            "delivery_days": "7",
        }
        files = {
            "quote_image": ("quote.pdf", io.BytesIO(b"%PDF-1.4 test document"), "application/pdf")
        }
        resp = await client.post(
            f"/vendor-quote/{token}",
            data=form_data,
            files=files,
            follow_redirects=False,
        )
        assert resp.status_code == 303

    # Inspect captured emails
    # 1 email to Executive (notifying them) + 1 email to Vendor (confirming submission)
    assert len(captured_emails) >= 1
    exec_notifications = [p for p in captured_emails if "exec_quote_sub@wenerbd.cloud" in p.get("to", [])]
    assert len(exec_notifications) == 1
    notif = exec_notifications[0]
    assert "cc" in notif
    assert "mgr_quote_sub@wenerbd.cloud" in notif["cc"]
    assert "attachments" not in notif  # Price details and quote PDF masked for blind procurement

    app.dependency_overrides.clear()


async def test_negotiation_start_on_executive_req_ccs_manager(client_with_db):
    """When management starts negotiation on an executive's requisition, manager is CC'd on the alert."""
    client, db = client_with_db

    manager = await _create_user(
        db,
        role=UserRole.PROCUREMENT_MANAGER,
        email="mgr_nego@wenerbd.cloud",
        username="mgr_nego",
        full_name="Manager Nego",
    )
    executive = await _create_user(
        db,
        role=UserRole.PROCUREMENT,
        email="exec_nego@wenerbd.cloud",
        username="exec_nego",
        full_name="Executive Nego",
    )
    operations_manager = await _create_user(
        db,
        role=UserRole.OPERATIONS_MANAGER,
        email="ops_mgr@wenerbd.cloud",
        username="ops_mgr",
        full_name="Operations Manager",
        is_management=True,
    )
    vendor = await _create_vendor(db, "Steel Authority", "sales@steelauthority.com")

    req = await _create_requisition(db, creator=executive, title="Reinforcement Steel Bars")
    req.status = RequisitionStatus.IN_PROGRESS
    v1_link = RequisitionVendor(
        id=str(uuid4()),
        requisition_id=req.id,
        vendor_id=vendor.id,
        unique_link_token=str(uuid4()),
        status="submitted",
        is_shortlisted=True,
    )
    db.add(v1_link)
    await db.flush()
    await db.commit()

    # Operations Manager triggers negotiation
    app.dependency_overrides[get_current_user] = lambda: operations_manager

    captured_emails = []

    async def fake_send_batch(params):
        captured_emails.extend(params)
        return True

    with patch("app.requisitions.routes_selection.send_batch", side_effect=fake_send_batch), \
         patch("app.email.resend.send_batch", side_effect=fake_send_batch):

        resp = await client.post(
            f"/requisitions/{req.id}/negotiate",
            follow_redirects=False,
        )
        assert resp.status_code == 303

    # Find the notification sent to the procurement executive
    proc_alerts = [p for p in captured_emails if "exec_nego@wenerbd.cloud" in p.get("to", [])]
    assert len(proc_alerts) == 1
    alert = proc_alerts[0]
    assert "cc" in alert
    assert "mgr_nego@wenerbd.cloud" in alert["cc"]

    app.dependency_overrides.clear()


async def test_work_order_email_on_executive_req_ccs_manager(client_with_db):
    """When a work order is emailed to a winning supplier, the manager is in CC."""
    client, db = client_with_db

    manager = await _create_user(
        db,
        role=UserRole.PROCUREMENT_MANAGER,
        email="mgr_wo@wenerbd.cloud",
        username="mgr_wo",
        full_name="Manager Work Order",
    )
    executive = await _create_user(
        db,
        role=UserRole.PROCUREMENT,
        email="exec_wo@wenerbd.cloud",
        username="exec_wo",
        full_name="Executive Work Order",
    )
    vendor = await _create_vendor(db, "Delta Electronics", "supply@delta.com")

    req = await _create_requisition(db, creator=executive, title="Power Inverters 5KW")
    req.creator = executive
    rv = RequisitionVendor(
        id=str(uuid4()),
        requisition_id=req.id,
        vendor_id=vendor.id,
        unique_link_token=str(uuid4()),
        status="awarded",
    )
    db.add(rv)
    await db.flush()
    await db.commit()

    wo = WorkOrder(
        id=str(uuid4()),
        requisition_id=req.id,
        vendor_id=vendor.id,
        requisition_vendor_id=rv.id,
        issued_by=executive.id,
        status="issued",
    )
    wo.requisition = req
    wo.vendor = vendor

    captured_emails = []

    async def fake_send_batch(params):
        captured_emails.extend(params)
        return True

    with patch("app.email.resend.send_batch", side_effect=fake_send_batch):
        sent = await send_work_order_email(wo, pdf_bytes=b"%PDF-1.4 mock work order")
        assert sent is True

    assert len(captured_emails) == 1
    wo_email = captured_emails[0]
    assert wo_email["to"] == ["supply@delta.com"]
    assert "cc" in wo_email
    assert "mgr_wo@wenerbd.cloud" in wo_email["cc"]


async def test_procurement_default_in_progress_filter_and_status_options(client_with_db):
    """Procurement officers default to in_progress requisitions and can filter by all/specific statuses."""
    client, db = client_with_db

    shohan = await _create_user(
        db,
        role=UserRole.PROCUREMENT,
        email="shohan.filter@wenerbd.cloud",
        username="shohan_filter",
        full_name="Shohan Filter",
        can_view_quotations=False,
    )
    app.dependency_overrides[get_current_user] = lambda: shohan

    # 1. Active requisition (in_progress)
    req_active = await _create_requisition(db, creator=shohan, title="Active Switchboard Procurement")
    req_active.status = RequisitionStatus.IN_PROGRESS

    # 2. Resolved requisition (closed)
    req_closed = await _create_requisition(db, creator=shohan, title="Old Resolved Cable Requisition")
    req_closed.status = RequisitionStatus.CLOSED

    # 3. Draft requisition
    req_draft = await _create_requisition(db, creator=shohan, title="Draft Unsent Requisition")
    req_draft.status = RequisitionStatus.DRAFT

    await db.flush()
    await db.commit()

    # Case A: Default visit without status_filter query param -> Defaults to in_progress
    resp_default = await client.get("/requisitions")
    assert resp_default.status_code == 200
    assert "Active Switchboard Procurement" in resp_default.text
    assert "Old Resolved Cable Requisition" not in resp_default.text

    # Case B: Explicit status_filter=all -> Shows all (including resolved)
    resp_all = await client.get("/requisitions?status_filter=all")
    assert resp_all.status_code == 200
    assert "Active Switchboard Procurement" in resp_all.text
    assert "Old Resolved Cable Requisition" in resp_all.text
    assert "Draft Unsent Requisition" in resp_all.text

    # Case C: Explicit status_filter=closed -> Only shows closed
    resp_closed = await client.get("/requisitions?status_filter=closed")
    assert resp_closed.status_code == 200
    assert "Old Resolved Cable Requisition" in resp_closed.text
    assert "Active Switchboard Procurement" not in resp_closed.text

    app.dependency_overrides.clear()


async def test_procurement_quotation_inbox_access_and_blind_status_view(client_with_db):
    """Procurement officers can access quotation inbox to track response statuses without seeing prices."""
    client, db = client_with_db

    shohan = await _create_user(
        db,
        role=UserRole.PROCUREMENT,
        email="shohan.inbox@wenerbd.cloud",
        username="shohan_inbox",
        full_name="Shohan Inbox",
        can_view_quotations=False,  # Blind procurement
    )
    app.dependency_overrides[get_current_user] = lambda: shohan

    vendor_a = await _create_vendor(db, "National Electronics", "sales@nationalelec.com")
    vendor_b = await _create_vendor(db, "Delta Cables", "orders@deltacables.com")

    req = await _create_requisition(db, creator=shohan, title="Heavy Duty Generator 100KVA")
    req.status = RequisitionStatus.IN_PROGRESS

    # Vendor A submitted quote
    rv_a = RequisitionVendor(
        id=str(uuid4()),
        requisition_id=req.id,
        vendor_id=vendor_a.id,
        unique_link_token=str(uuid4()),
        status="submitted",
    )
    # Vendor B pending response
    rv_b = RequisitionVendor(
        id=str(uuid4()),
        requisition_id=req.id,
        vendor_id=vendor_b.id,
        unique_link_token=str(uuid4()),
        status="pending",
    )
    db.add_all([rv_a, rv_b])
    await db.flush()
    await db.commit()

    # GET /quotations/inbox as blind procurement officer
    resp = await client.get("/quotations/inbox")
    assert resp.status_code == 200

    # Status tracking is visible
    assert "Heavy Duty Generator 100KVA" in resp.text
    assert "National Electronics" in resp.text
    assert "Delta Cables" in resp.text
    assert "Submitted" in resp.text
    assert "Pending Response" in resp.text
    assert "Follow Up" in resp.text

    # Price and detailed comparison links are masked/hidden for blind procurement
    assert "Compare All Quotations" not in resp.text
    assert "View Details &rarr;" not in resp.text

    app.dependency_overrides.clear()
