"""Regression tests for uploaded supplier quotation document visibility & blind-pricing masking."""

from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from app.auth.models import UserProfile, UserRole
from app.database import get_db
from app.dependencies import get_current_user
from app.main import app
from app.quotations.models import Quotation
from app.requisitions.models import Requisition, RequisitionStatus, RequisitionVendor
from app.vendors.models import Vendor

pytestmark = pytest.mark.asyncio


async def _seed_quote_fixture(db, doc_url: str, status: RequisitionStatus = RequisitionStatus.IN_PROGRESS):
    mgmt = UserProfile(
        id=str(uuid4()),
        email=f"md_{uuid4().hex[:6]}@wenerbd.com",
        username=f"md_{uuid4().hex[:6]}",
        full_name="Managing Director",
        role=UserRole.MANAGEMENT,
        is_management=True,
        is_active=True,
    )
    blind_proc = UserProfile(
        id=str(uuid4()),
        email=f"proc_{uuid4().hex[:6]}@wenerbd.com",
        username=f"proc_{uuid4().hex[:6]}",
        full_name="Blind Procurement",
        role=UserRole.PROCUREMENT_MANAGER,
        can_view_quotations=False,
        can_view_all_requisitions=True,
        is_management=False,
        is_active=True,
    )
    vendor = Vendor(
        id=str(uuid4()),
        company_name="Color Aid",
        contact_email=f"color_{uuid4().hex[:6]}@example.com",
        contact_person="Sales",
    )
    req = Requisition(
        id=str(uuid4()),
        title="White Masterbatch",
        item_description="Venus Super White",
        quantity=2,
        unit="Bags",
        items=[{"name": "White Masterbatch", "description": "Venus Super White", "qty": 2, "unit": "Bags"}],
        status=status,
        created_by=blind_proc.id,
    )
    db.add_all([mgmt, blind_proc, vendor, req])
    await db.flush()

    rv = RequisitionVendor(
        id=str(uuid4()),
        requisition_id=req.id,
        vendor_id=vendor.id,
        status="submitted",
        unique_link_token=str(uuid4()),
    )
    db.add(rv)
    await db.flush()

    q = Quotation(
        id=str(uuid4()),
        requisition_vendor_id=rv.id,
        submission_type="form",
        image_url=doc_url,
        form_data={
            "price": "27600.00",
            "items": [{"name": "White Masterbatch", "description": "Venus Super White", "qty": 2, "price": 13800}],
            "currency": "BDT",
            "delivery_days": "1",
        },
    )
    db.add(q)
    await db.commit()
    return mgmt, blind_proc, req, rv


async def test_management_sees_form_submitted_jpeg_quote_doc_across_views(async_db):
    doc_url = "/uploads/quotations/test-rv/sample-quote.jpeg"
    mgmt, _, req, rv = await _seed_quote_fixture(async_db, doc_url, RequisitionStatus.AWARDED)

    app.dependency_overrides[get_current_user] = lambda: mgmt
    app.dependency_overrides[get_db] = lambda: async_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r_detail = await client.get(f"/quotations/detail/{rv.id}")
            assert r_detail.status_code == 200
            assert doc_url in r_detail.text
            assert "Open Full Size" in r_detail.text
            assert "<img src=\"/uploads/quotations/test-rv/sample-quote.jpeg\"" in r_detail.text

            r_req = await client.get(f"/requisitions/{req.id}")
            assert r_req.status_code == 200
            assert f"/quotations/detail/{rv.id}" in r_req.text
            assert "View Quote" in r_req.text
            assert "Quote Doc" in r_req.text
            assert doc_url in r_req.text

            r_cmp = await client.get(f"/quotations/compare/{req.id}")
            assert r_cmp.status_code == 200
            assert doc_url in r_cmp.text
            assert "Open Uploaded Quote Doc" in r_cmp.text
    finally:
        app.dependency_overrides.clear()


async def test_management_sees_form_submitted_pdf_quote_doc_in_iframe(async_db):
    doc_url = "/uploads/quotations/test-rv/sample-quote.pdf"
    mgmt, _, _, rv = await _seed_quote_fixture(async_db, doc_url, RequisitionStatus.IN_PROGRESS)

    app.dependency_overrides[get_current_user] = lambda: mgmt
    app.dependency_overrides[get_db] = lambda: async_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r_detail = await client.get(f"/quotations/detail/{rv.id}")
            assert r_detail.status_code == 200
            assert "<iframe src=\"/uploads/quotations/test-rv/sample-quote.pdf\"" in r_detail.text
            assert "Open PDF" in r_detail.text
            assert "<img src=\"/uploads/quotations/test-rv/sample-quote.pdf\"" not in r_detail.text
    finally:
        app.dependency_overrides.clear()


async def test_blind_procurement_cannot_see_quote_doc_pre_award(async_db):
    doc_url = "/uploads/quotations/test-rv/secret-price.jpeg"
    _, blind_proc, req, rv = await _seed_quote_fixture(async_db, doc_url, RequisitionStatus.IN_PROGRESS)

    app.dependency_overrides[get_current_user] = lambda: blind_proc
    app.dependency_overrides[get_db] = lambda: async_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r_detail = await client.get(f"/quotations/detail/{rv.id}")
            assert r_detail.status_code == 200
            assert doc_url not in r_detail.text
            assert "masked for your role until management approves the award" in r_detail.text

            r_req = await client.get(f"/requisitions/{req.id}")
            assert r_req.status_code == 200
            assert doc_url not in r_req.text
            assert "Quote Doc" not in r_req.text
            assert "View Quote" not in r_req.text
    finally:
        app.dependency_overrides.clear()
