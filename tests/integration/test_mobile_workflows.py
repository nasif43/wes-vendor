"""Integration Tests for Mobile Workflows & Realistic Scenarios (Tiers 3 & 4).

Derived from ORIGINAL_REQUEST.md, PROJECT.md, and TEST_INFRA.md contracts:
- Tier 3: Cross-Feature Combinations (Role-based Navigation, Blind Pricing, Route Integrity, Modals)
- Tier 4: Real-World Application Scenarios (QC Receiving, Manager Award, Cash Purchases, Requisition Creation, Permission Editing)
"""

import io
from datetime import UTC, date, datetime
from decimal import Decimal
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from bs4 import BeautifulSoup
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.auth.models import UserProfile, UserRole
from app.audit.models import AuditLog
from app.cash_purchases.models import CashPurchase
from app.database import get_db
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

pytestmark = pytest.mark.asyncio


# --- Helpers ---

async def _create_test_user(
    db,
    role: UserRole = UserRole.ADMIN,
    username: str | None = None,
    full_name: str = "Test User",
    **kwargs,
) -> UserProfile:
    uid = str(uuid4())
    user = UserProfile(
        id=uid,
        email=f"{username or uid[:8]}@wenerbd.com",
        username=username or f"user_{uid[:6]}",
        full_name=full_name,
        role=role,
        is_active=True,
        **kwargs,
    )
    user.set_password("TestPassword123!")
    db.add(user)
    await db.flush()
    await db.commit()
    return user


async def _create_test_vendor(db, name: str = "Dhaka Industrial Supplies") -> Vendor:
    vid = str(uuid4())
    vendor = Vendor(
        id=vid,
        company_name=name,
        contact_email=f"vendor_{vid[:6]}@example.com",
        contact_person="Kabir Ahmed",
        phone="+8801711000000",
    )
    db.add(vendor)
    await db.flush()
    await db.commit()
    return vendor


async def _create_test_requisition(
    db,
    creator: UserProfile,
    title: str = "Factory Tooling Parts",
    status: RequisitionStatus = RequisitionStatus.NEW,
    items: list[dict] | None = None,
) -> Requisition:
    rid = str(uuid4())
    req = Requisition(
        id=rid,
        title=title,
        item_description="High-precision die and tooling spares",
        quantity=10,
        unit="sets",
        items=items or [
            {"name": "Die Plate A", "description": "High carbon steel", "qty": 10, "unit": "sets"}
        ],
        status=status,
        created_by=creator.id,
    )
    db.add(req)
    await db.flush()
    await db.commit()
    return req


# ==============================================================================
# TIER 3: CROSS-FEATURE COMBINATIONS (PAIRWISE COVERAGE)
# ==============================================================================

async def test_tier3_admin_role_drawer_all_modules(async_db):
    """Verify that an Administrator user sees all 12 modules in the mobile slide-over drawer."""
    admin = await _create_test_user(async_db, role=UserRole.ADMIN, full_name="Admin Master")

    app.dependency_overrides[get_current_user] = lambda: admin
    app.dependency_overrides[get_db] = lambda: async_db

    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            res = await client.get("/")
            assert res.status_code == 200

            soup = BeautifulSoup(res.text, "html.parser")
            drawer = soup.find(id="mobile-drawer-panel")
            assert drawer is not None, "Mobile drawer panel must render"

            drawer_hrefs = [a.get("href") for a in drawer.find_all("a") if a.get("href")]

            expected_12 = [
                "/", "/requisitions", "/work-orders", "/cash-purchases",
                "/vendors", "/categories", "/quotations/inbox", "/past-orders",
                "/reports", "/audit", "/users", "/settings"
            ]
            for route in expected_12:
                assert route in drawer_hrefs, f"Admin must see route {route} in mobile drawer"
    finally:
        app.dependency_overrides.clear()


async def test_tier3_manager_role_drawer_selective_modules(async_db):
    """Verify Operations Manager sees operational links but restricted admin tabs are omitted without permission."""
    manager = await _create_test_user(
        async_db,
        role=UserRole.OPERATIONS_MANAGER,
        full_name="Operations Lead",
        can_access_audit=False,
        can_access_users=False,
        can_access_settings=False,
    )

    app.dependency_overrides[get_current_user] = lambda: manager
    app.dependency_overrides[get_db] = lambda: async_db

    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            res = await client.get("/")
            assert res.status_code == 200

            soup = BeautifulSoup(res.text, "html.parser")
            drawer = soup.find(id="mobile-drawer-panel")
            assert drawer is not None

            drawer_hrefs = [a.get("href") for a in drawer.find_all("a") if a.get("href")]

            # Operational modules must be visible
            assert "/requisitions" in drawer_hrefs
            assert "/work-orders" in drawer_hrefs
            assert "/cash-purchases" in drawer_hrefs
            assert "/quotations/inbox" in drawer_hrefs

            # Restricted administration links must be omitted
            assert "/users" not in drawer_hrefs, "Unprivileged manager must not see /users in drawer"
            assert "/settings" not in drawer_hrefs, "Unprivileged manager must not see /settings in drawer"
            assert "/audit" not in drawer_hrefs, "Unprivileged manager must not see /audit in drawer"
    finally:
        app.dependency_overrides.clear()


async def test_tier3_procurement_blind_pricing_on_mobile_cards(async_db):
    """Verify procurement officer with is_procurement_blind=True has pricing masked and routes protected."""
    procurement_officer = await _create_test_user(
        async_db,
        role=UserRole.PROCUREMENT,
        full_name="Blind Buyer",
        can_view_quotations=False,  # is_procurement_blind becomes True
    )
    req = await _create_test_requisition(
        async_db,
        creator=procurement_officer,
        status=RequisitionStatus.IN_PROGRESS,
    )

    vendor = await _create_test_vendor(async_db, "Bengal Engineering Ltd.")
    rv = RequisitionVendor(
        id=str(uuid4()),
        requisition_id=req.id,
        vendor_id=vendor.id,
        status="submitted",
        unique_link_token=str(uuid4()),
    )
    async_db.add(rv)
    await async_db.flush()

    quote = Quotation(
        id=str(uuid4()),
        requisition_vendor_id=rv.id,
        submission_type="form",
        form_data={"price": "75000.00", "delivery_days": 7},
    )
    async_db.add(quote)
    await async_db.flush()

    from sqlalchemy.orm import selectinload

    rv_stmt = (
        select(RequisitionVendor)
        .options(
            selectinload(RequisitionVendor.vendor),
            selectinload(RequisitionVendor.quotations),
            selectinload(RequisitionVendor.shortlisted_items),
        )
        .where(RequisitionVendor.id == rv.id)
    )
    rv_loaded = (await async_db.execute(rv_stmt)).scalar_one()

    app.dependency_overrides[get_current_user] = lambda: procurement_officer
    app.dependency_overrides[get_db] = lambda: async_db

    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Route security: Blind procurement officer without quotation permission cannot view comparison pricing
            res = await client.get(f"/quotations/compare/{req.id}", follow_redirects=False)
            assert res.status_code == 303
            assert "Permission+denied" in res.headers["location"]

            # 2. Template rendering verification: when rendered with blind user, pricing details are masked
            from app.main import templates
            from starlette.requests import Request

            fake_scope = {
                "type": "http",
                "method": "GET",
                "path": f"/quotations/compare/{req.id}",
                "headers": [],
                "query_string": b"",
            }
            template = templates.get_template("quotations/compare.html")
            rendered = template.render(
                request=Request(fake_scope),
                user=procurement_officer,
                req=req,
                links=[rv_loaded],
                active_links=[rv_loaded],
                vendor_entries=[
                    {
                        "active": rv_loaded,
                        "history": [rv_loaded],
                        "total_price": 75000.0,
                        "delivery_days": 7,
                        "submission_timestamp": 12345678,
                        "is_lowest": True,
                        "item_map": {},
                    }
                ],
                decision=None,
                letterheads={},
                item_lowest_rates={},
            )
            assert "Quotation price details are masked for your role" in rendered
            assert "৳ —" in rendered
    finally:
        app.dependency_overrides.clear()


async def test_tier3_qc_receiver_mobile_routes(async_db):
    """Verify QC Receiver has access to mobile goods receiving routes."""
    qc_receiver = await _create_test_user(
        async_db,
        role=UserRole.QC_RECEIVER,
        full_name="Factory Inspector",
        can_do_qc=True,
    )
    req = await _create_test_requisition(
        async_db,
        creator=qc_receiver,
        status=RequisitionStatus.WORK_ORDER_ISSUED,
    )

    app.dependency_overrides[get_current_user] = lambda: qc_receiver
    app.dependency_overrides[get_db] = lambda: async_db

    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            res = await client.get(f"/requisitions/{req.id}/receive")
            assert res.status_code == 200

            soup = BeautifulSoup(res.text, "html.parser")
            form = soup.find(id="receiveForm")
            assert form is not None, "QC Receiver must be able to load receiving form"
            assert soup.find("input", attrs={"name": "challan_number"}) is not None
    finally:
        app.dependency_overrides.clear()


async def test_tier3_mobile_drawer_to_quotation_comparison_route(async_db):
    """Verify multi-step mobile navigation from drawer to requisitions list and quotation comparison."""
    manager = await _create_test_user(
        async_db,
        role=UserRole.OPERATIONS_MANAGER,
        full_name="Navigating Manager",
        is_management=True,
    )
    req = await _create_test_requisition(
        async_db,
        creator=manager,
        status=RequisitionStatus.IN_PROGRESS,
    )

    app.dependency_overrides[get_current_user] = lambda: manager
    app.dependency_overrides[get_db] = lambda: async_db

    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # Step 1: Request Home / Dashboard
            r1 = await client.get("/")
            assert r1.status_code == 200
            assert "mobile-drawer" in r1.text

            # Step 2: Request Requisitions List
            r2 = await client.get("/requisitions")
            assert r2.status_code == 200

            # Step 3: Request Quotation Comparison View
            r3 = await client.get(f"/quotations/compare/{req.id}")
            assert r3.status_code == 200
            assert req.title in r3.text
    finally:
        app.dependency_overrides.clear()


async def test_tier3_mobile_modal_submission_with_active_drawer(async_db):
    """Verify modal password reset submission executes cleanly and handles redirect."""
    admin = await _create_test_user(async_db, role=UserRole.ADMIN, full_name="Admin Chief")
    target = await _create_test_user(async_db, role=UserRole.PROCUREMENT, full_name="Subordinate User")

    app.dependency_overrides[get_current_user] = lambda: admin
    app.dependency_overrides[get_db] = lambda: async_db

    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            res = await client.post(
                f"/users/{target.id}/password",
                data={"new_password": "NewUpdatedPassword2026!"},
                follow_redirects=False,
            )
            assert res.status_code == 303
            assert "/users" in res.headers["location"]

            # Verify password was updated in DB
            stmt = select(UserProfile).where(UserProfile.id == target.id)
            updated_user = (await async_db.execute(stmt)).scalar_one()
            assert updated_user.check_password("NewUpdatedPassword2026!") is True
    finally:
        app.dependency_overrides.clear()


# ==============================================================================
# TIER 4: REAL-WORLD APPLICATION SCENARIOS (REALISTIC WORKLOADS)
# ==============================================================================

async def test_tier4_factory_qc_receiving_workflow(async_db, monkeypatch):
    """Scenario 1: Factory QC receiving workflow on mobile device with photo upload & live defect logging."""
    # Mock cloud storage upload with async function
    from app import storage
    async def _mock_upload(*args, **kwargs):
        return "https://storage.wenerbd.cloud/deliveries/qc_slip_001.jpg"
    monkeypatch.setattr(storage, "upload_file", _mock_upload)

    qc_officer = await _create_test_user(
        async_db,
        role=UserRole.QC_RECEIVER,
        full_name="Tariqul Islam (QC)",
        can_do_qc=True,
    )

    req = await _create_test_requisition(
        async_db,
        creator=qc_officer,
        title="Industrial Armature Bearings Batch #4",
        status=RequisitionStatus.WORK_ORDER_ISSUED,
        items=[{"name": "Armature Bearing 6204-2RS", "description": "High RPM Chrome Steel", "qty": 50}],
    )

    app.dependency_overrides[get_current_user] = lambda: qc_officer
    app.dependency_overrides[get_db] = lambda: async_db

    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. QC loads receive page on mobile
            get_res = await client.get(f"/requisitions/{req.id}/receive")
            assert get_res.status_code == 200

            # 2. QC submits Challan inspection: 45 accepted, 5 rejected due to micro-fissures
            fake_photo = io.BytesIO(b"\xff\xd8\xff\xe0\x00\x10JFIF dummy delivery photo bytes")
            files = {
                "delivery_photo": ("gate_delivery_photo.jpg", fake_photo, "image/jpeg"),
            }
            form_data = {
                "challan_number": "CH-FACTORY-2026-8812",
                "qc_number": "QC-INSP-449",
                "receiver_number": "GATE-RCV-01",
                "item_name[]": ["Armature Bearing 6204-2RS"],
                "ordered_qty[]": ["50"],
                "received_qty[]": ["45"],
                "rejected_qty[]": ["5"],
                "unit_price[]": ["320.00"],
                "rejection_reason[]": ["Micro-fissures found on outer raceway during QC test"],
                "item_index[]": ["0"],
            }

            with patch("app.email.resend.send_batch", new_callable=AsyncMock, return_value=True):
                post_res = await client.post(
                    f"/requisitions/{req.id}/receive",
                    data=form_data,
                    files=files,
                    follow_redirects=False,
                )
            assert post_res.status_code == 303, f"Expected 303 redirect, got {post_res.status_code}"

            # 3. Verify DB state transition and received items
            stmt = select(Requisition).where(Requisition.id == req.id)
            updated_req = (await async_db.execute(stmt)).scalar_one()
            assert updated_req.status in (RequisitionStatus.RECEIVING, RequisitionStatus.CLOSED), (
                f"Requisition status should transition to receiving or closed, got: {updated_req.status}"
            )

            # Verify ReceivedItem record
            rcv_stmt = select(ReceivedItem).where(ReceivedItem.requisition_id == req.id)
            rcv_items = (await async_db.execute(rcv_stmt)).scalars().all()
            assert len(rcv_items) == 1
            assert rcv_items[0].received_qty == 45
            assert rcv_items[0].rejected_qty == 5
            assert "Micro-fissures" in (rcv_items[0].rejection_reason or "")
    finally:
        app.dependency_overrides.clear()


async def test_tier4_operations_manager_quotation_award(async_db):
    """Scenario 2: Operations Manager reviews quotation bids on mobile, shortlists supplier, and awards winner."""
    manager = await _create_test_user(
        async_db,
        role=UserRole.OPERATIONS_MANAGER,
        full_name="Farhan Chowdhury (Ops Mgr)",
        is_management=True,
    )

    req = await _create_test_requisition(
        async_db,
        creator=manager,
        title="Pneumatic Actuator Valves",
        status=RequisitionStatus.IN_PROGRESS,
    )

    v1 = await _create_test_vendor(async_db, "Apex Automation Ltd")
    v2 = await _create_test_vendor(async_db, "National Pneumatics Corp")

    rv1 = RequisitionVendor(
        id=str(uuid4()),
        requisition_id=req.id,
        vendor_id=v1.id,
        status="submitted",
        unique_link_token=str(uuid4()),
    )
    rv2 = RequisitionVendor(
        id=str(uuid4()),
        requisition_id=req.id,
        vendor_id=v2.id,
        status="submitted",
        unique_link_token=str(uuid4()),
    )
    async_db.add_all([rv1, rv2])
    await async_db.flush()

    q1 = Quotation(
        id=str(uuid4()),
        requisition_vendor_id=rv1.id,
        submission_type="form",
        form_data={"price": "42000.00", "delivery_days": 5},
    )
    q2 = Quotation(
        id=str(uuid4()),
        requisition_vendor_id=rv2.id,
        submission_type="form",
        form_data={"price": "48000.00", "delivery_days": 10},
    )
    async_db.add_all([q1, q2])
    await async_db.commit()

    app.dependency_overrides[get_current_user] = lambda: manager
    app.dependency_overrides[get_db] = lambda: async_db

    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Review compare page on mobile
            comp_res = await client.get(f"/quotations/compare/{req.id}")
            assert comp_res.status_code == 200
            assert "Apex Automation Ltd" in comp_res.text

            # 2. Shortlist winning supplier
            sl_res = await client.post(
                f"/requisitions/{req.id}/shortlist",
                data={
                    "shortlisted_ids": [rv1.id],
                    f"alloc_qty_{rv1.id}": "10",
                },
                follow_redirects=False,
            )
            assert sl_res.status_code == 303

            # 3. Award winner
            award_res = await client.post(
                f"/decisions/new/{req.id}/{v1.id}",
                follow_redirects=False,
            )
            assert award_res.status_code == 303

            # Verify Requisition status transitioned to AWARDED
            req_stmt = select(Requisition).where(Requisition.id == req.id)
            awarded_req = (await async_db.execute(req_stmt)).scalar_one()
            assert awarded_req.status == RequisitionStatus.AWARDED
    finally:
        app.dependency_overrides.clear()


async def test_tier4_mobile_cash_purchase_entry_with_slip(async_db, monkeypatch):
    """Scenario 3: Field officer logs cash purchase on mobile with attached store receipt slip."""
    from app import storage
    async def _mock_upload(*args, **kwargs):
        return "https://storage.wenerbd.cloud/cash_purchases/receipt_099.jpg"
    monkeypatch.setattr(storage, "upload_file", _mock_upload)

    buyer = await _create_test_user(
        async_db,
        role=UserRole.PROCUREMENT,
        full_name="Rezaul Karim (Procurement)",
    )

    app.dependency_overrides[get_current_user] = lambda: buyer
    app.dependency_overrides[get_db] = lambda: async_db

    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Open new cash purchase form
            get_res = await client.get("/cash-purchases/new")
            assert get_res.status_code == 200

            # 2. Submit cash expense entry
            slip_bytes = io.BytesIO(b"%PDF-1.4 mock cash store receipt slip")
            files = {
                "receipt_image": ("hardware_store_memo.pdf", slip_bytes, "application/pdf")
            }
            form_data = {
                "title": "Emergency Machine Drive Belts",
                "amount": "3450.50",
                "purchase_date": date.today().isoformat(),
                "receipt_number": "MEMO-TEJGAON-8891",
                "vendor_id": "",
                "supplier_name": "Local Hardware Store",
                "category_id": "",
                "notes": "Direct cash purchase from local hardware supplier",
            }

            post_res = await client.post(
                "/cash-purchases/new",
                data=form_data,
                files=files,
                follow_redirects=False,
            )
            assert post_res.status_code == 303

            # 3. Query DB to verify reference code and audit trail
            cp_stmt = select(CashPurchase).where(CashPurchase.title == "Emergency Machine Drive Belts")
            purchase = (await async_db.execute(cp_stmt)).scalar_one()
            assert purchase.reference_number.startswith("CP-")
            assert purchase.amount == Decimal("3450.50")
            assert purchase.receipt_number == "MEMO-TEJGAON-8891"

            # Verify audit trail
            audit_stmt = select(AuditLog).where(
                AuditLog.entity_type == "cash_purchase",
                AuditLog.entity_id == purchase.id,
            )
            audit_entry = (await async_db.execute(audit_stmt)).scalar_one_or_none()
            assert audit_entry is not None
            assert audit_entry.action == "CASH_PURCHASE_CREATED"
            assert audit_entry.actor_id == buyer.id
    finally:
        app.dependency_overrides.clear()


async def test_tier4_mobile_requisition_creation_multi_item(async_db):
    """Scenario 4: Plant supervisor creates multi-item requisition on mobile worksheet with zero array desync."""
    supervisor = await _create_test_user(
        async_db,
        role=UserRole.PROCUREMENT,
        full_name="Selim Reza (Plant Sup)",
    )

    app.dependency_overrides[get_current_user] = lambda: supervisor
    app.dependency_overrides[get_db] = lambda: async_db

    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            form_payload = {
                "title": "Factory Preventive Maintenance Tools 2026",
                "notes": "Urgent procurement for Line 3 overhaul",
                "action": "continue",
                "item_name[]": ["Torque Wrench 10-60Nm", "Digital Micrometer 0-25mm", "Feeler Gauge Metric"],
                "item_desc[]": ["ISO 6789 calibrated", "Carbide tipped anvil", "28 blade precision set"],
                "item_qty[]": ["3", "5", "8"],
                "item_unit[]": ["pcs", "pcs", "sets"],
            }

            post_res = await client.post(
                "/requisitions",
                data=form_payload,
                follow_redirects=False,
            )
            assert post_res.status_code == 303
            assert "/requisitions/" in post_res.headers["location"]

            # Query created requisition and verify items array structure
            req_stmt = select(Requisition).where(
                Requisition.title == "Factory Preventive Maintenance Tools 2026"
            )
            created_req = (await async_db.execute(req_stmt)).scalar_one()
            assert len(created_req.items) == 3

            # Verify exact parallel array zip alignment
            assert created_req.items[0]["name"] == "Torque Wrench 10-60Nm"
            assert created_req.items[0]["qty"] == 3.0
            assert created_req.items[0]["unit"] == "pcs"

            assert created_req.items[1]["name"] == "Digital Micrometer 0-25mm"
            assert created_req.items[1]["qty"] == 5.0

            assert created_req.items[2]["name"] == "Feeler Gauge Metric"
            assert created_req.items[2]["qty"] == 8.0
            assert created_req.items[2]["unit"] == "sets"
    finally:
        app.dependency_overrides.clear()


async def test_tier4_mobile_user_role_permission_modification(async_db):
    """Scenario 5: Admin updates staff member organizational role and menu permissions on mobile admin screen."""
    admin = await _create_test_user(async_db, role=UserRole.ADMIN, full_name="Super Admin")
    officer = await _create_test_user(
        async_db,
        role=UserRole.PROCUREMENT,
        full_name="Tanvir Hasan",
    )

    app.dependency_overrides[get_current_user] = lambda: admin
    app.dependency_overrides[get_db] = lambda: async_db

    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            perm_payload = {
                "role": "operations_manager",
                "full_name": "Tanvir Hasan (Promoted)",
                "can_view_all_requisitions": "true",
                "can_view_quotations": "true",
                "can_do_qc": "false",
                "is_management": "true",
                "can_access_audit": "true",
                "can_access_users": "false",
                "can_access_settings": "false",
            }

            post_res = await client.post(
                f"/users/{officer.id}/permissions",
                data=perm_payload,
                follow_redirects=False,
            )
            assert post_res.status_code == 303
            assert "/users" in post_res.headers["location"]

            # Query updated profile
            user_stmt = select(UserProfile).where(UserProfile.id == officer.id)
            updated_officer = (await async_db.execute(user_stmt)).scalar_one()

            assert updated_officer.role == UserRole.OPERATIONS_MANAGER
            assert updated_officer.full_name == "Tanvir Hasan (Promoted)"
            assert updated_officer.can_view_all_requisitions is True
            assert updated_officer.can_view_quotations is True
            assert updated_officer.is_management is True
            assert updated_officer.can_access_audit is True
            assert updated_officer.can_access_users is False
    finally:
        app.dependency_overrides.clear()
