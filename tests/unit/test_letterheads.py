"""Tests for official company letterheads, full-bleed PO PDF rendering, and draft Work Orders."""
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from PIL import Image
from sqlalchemy import select

from app.auth.models import UserProfile, UserRole
from app.database import get_db
from app.decisions.models import Decision
from app.dependencies import get_current_user
from app.main import app
from app.quotations.models import Quotation
from app.requisitions.models import Requisition, RequisitionStatus, RequisitionVendor
from app.settings.letterheads import (
    A4_H,
    A4_W,
    BUILTIN_LETTERHEADS,
    DEFAULT_LETTERHEAD_KEY,
    convert_uploaded_letterhead,
    get_letterhead_choices,
    resolve_letterhead,
    resolve_letterhead_local_uri,
)
from app.settings.models import SystemSettings
from app.vendors.models import Vendor
from app.work_orders.models import WorkOrder
from app.work_orders.service import generate_work_order_pdf


def test_builtin_letterheads_exist_and_are_exact_a4():
    root = Path(__file__).resolve().parents[2]
    assert len(BUILTIN_LETTERHEADS) == 10
    for item in BUILTIN_LETTERHEADS:
        p = root / item["url"].lstrip("/")
        assert p.is_file(), f"Missing letterhead asset: {p}"
        with Image.open(p) as im:
            assert im.size == (A4_W, A4_H), f"{item['key']} expected {(A4_W, A4_H)}, got {im.size}"
        assert item["top_mm"] >= 25
        assert item["bottom_mm"] >= 14


def test_resolve_letterhead_local_uri_and_path_traversal_guard():
    uri = resolve_letterhead_local_uri("/static/letterheads/wener_trading.png")
    assert uri is not None and uri.startswith("file://") and uri.endswith("wener_trading.png")
    assert resolve_letterhead_local_uri("/uploads/../../etc/passwd") is None
    assert resolve_letterhead_local_uri("/static/../app/config.py") is None
    assert resolve_letterhead_local_uri(None) is None


def test_convert_uploaded_letterhead_normalizes_image_and_rejects_garbage():
    buf = BytesIO()
    img = Image.new("RGBA", (850, 1100), (255, 255, 255, 255))
    img.save(buf, format="PNG")
    out_bytes, ext, ctype = convert_uploaded_letterhead(buf.getvalue(), "test.png", "image/png")
    assert ext == "png"
    assert ctype == "image/png"
    with Image.open(BytesIO(out_bytes)) as out_im:
        assert out_im.size == (A4_W, A4_H)

    with pytest.raises(ValueError):
        convert_uploaded_letterhead(b"not-an-image", "bad.png", "image/png")


@pytest.mark.asyncio
async def test_resolve_letterhead_fallback_to_active_setting(async_db):
    # Default fallback with empty system_settings -> wener_trading
    key, url, top_mm, bottom_mm = await resolve_letterhead(async_db, None)
    assert key == DEFAULT_LETTERHEAD_KEY
    assert url == "/static/letterheads/wener_trading.png"
    assert top_mm > 30 and bottom_mm > 20

    # Set active_letterhead to gemco
    async_db.add(SystemSettings(key="active_letterhead", value="gemco"))
    await async_db.commit()
    key2, url2, _, _ = await resolve_letterhead(async_db, "")
    assert key2 == "gemco"
    assert url2 == "/static/letterheads/gemco.png"

    # Explicit override beats active default
    key3, url3, _, _ = await resolve_letterhead(async_db, "temco")
    assert key3 == "temco"
    assert url3 == "/static/letterheads/temco.png"

    choices = await get_letterhead_choices(async_db)
    assert "wener_trading" in choices and "gemco" in choices and "temco" in choices


@pytest.mark.asyncio
async def test_generate_work_order_pdf_with_builtin_letterheads_and_draft_banner():
    req = SimpleNamespace(id="abc12345-0000-0000-0000-000000000000", title="Test PO", unit="Pcs")
    vendor = SimpleNamespace(company_name="Apex & Co <Ltd>", contact_person="Rahman", phone="01711000000", contact_email="a@b.com")
    wo = SimpleNamespace(
        id="wo123456",
        reference_code="WO-ABC12345",
        issued_at=datetime.now(UTC),
        status="draft",
        notes="Urgent & fragile",
        requisition=req,
        vendor=vendor,
        requisition_vendor=None,
        _quotation_data={
            "items": [{"name": "Switch & Socket", "description": "Grade A <ISO>", "qty": 100, "unit": "Pcs", "price": 50}],
            "delivery_days": "7",
            "payment_terms": "Cash",
        },
    )
    for key in ("wener_trading", "temco", "megavision"):
        item = next(x for x in BUILTIN_LETTERHEADS if x["key"] == key)
        pdf = await generate_work_order_pdf(wo, item["url"], top_mm=item["top_mm"], bottom_mm=item["bottom_mm"])
        assert pdf and pdf.startswith(b"%PDF") and len(pdf) > 50_000


@pytest.mark.asyncio
async def test_draft_work_order_flow_preview_and_vendor_block(async_db):
    admin = UserProfile(
        id=str(uuid.uuid4()),
        email="admin-lh@wenerbd.com",
        username="admin_lh",
        full_name="Admin LH",
        role=UserRole.ADMIN,
        can_view_quotations=True,
        can_view_all_requisitions=True,
        is_management=True,
        can_access_settings=True,
    )
    vendor = Vendor(
        id=str(uuid.uuid4()),
        company_name="Test Pad Supplier",
        contact_email="pad@example.com",
        contact_person="Karim",
        phone="01711000999",
    )
    req = Requisition(
        id=str(uuid.uuid4()),
        title="Box Printing Order",
        quantity=500,
        unit="Pcs",
        status=RequisitionStatus.AWARDED,
        created_by=admin.id,
    )
    rv = RequisitionVendor(
        id=str(uuid.uuid4()),
        requisition_id=req.id,
        vendor_id=vendor.id,
        status="submitted",
        is_shortlisted=True,
        negotiation_version=1,
    )
    q = Quotation(
        id=str(uuid.uuid4()),
        requisition_vendor_id=rv.id,
        submission_type="form",
        form_data={"price": "25000", "items": [{"name": "Box", "description": "Printed", "qty": 500, "price": 50}], "delivery_days": "10"},
        quote_version=1,
    )
    dec = Decision(
        requisition_id=req.id,
        winning_vendor_id=vendor.id,
        decided_by=admin.id,
        management_approved=True,
    )
    async_db.add_all([admin, vendor, req, rv, q, dec])
    await async_db.commit()

    async def override_db():
        yield async_db

    async def override_user():
        return admin

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = override_user
    try:
        with patch("app.email.resend.send_batch", new_callable=AsyncMock) as mock_email:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                # 1. Sample preview works for any built-in pad
                r_sample = await client.get("/work-orders/preview-sample?letterhead_slot=gemco")
                assert r_sample.status_code == 200
                assert r_sample.headers["content-type"] == "application/pdf"
                assert r_sample.content.startswith(b"%PDF")

                # 2. Real PO preview works without writing DB rows
                r_prev = await client.get(f"/work-orders/preview/{req.id}/{rv.id}?letterhead_slot=temco")
                assert r_prev.status_code == 200
                assert r_prev.content.startswith(b"%PDF")
                assert (await async_db.execute(select(WorkOrder))).scalars().all() == []

                # 3. Save draft WO creates status='draft', keeps req AWARDED, sends ZERO email
                r_draft = await client.post(
                    f"/work-orders/draft/{req.id}/{rv.id}",
                    data={"letterhead_slot": "wener_electric_mart"},
                    follow_redirects=False,
                )
                assert r_draft.status_code == 303
                mock_email.assert_not_called()

                wo = (await async_db.execute(select(WorkOrder).where(WorkOrder.requisition_id == req.id))).scalar_one()
                assert wo.status == "draft"
                assert wo.letterhead_slot == "wener_electric_mart"

                await async_db.refresh(req)
                assert req.status == RequisitionStatus.AWARDED

                # 4. Vendor token endpoint MUST NOT expose unissued draft WO (and no created_at AttributeError!)
                r_vendor = await client.get(f"/vendor-quote/{rv.unique_link_token}/work-order.pdf")
                assert r_vendor.status_code == 404

                # 5. Switching letterhead on draft works cleanly
                r_upd = await client.post(
                    f"/work-orders/{wo.id}/letterhead",
                    data={"letterhead_slot": "wener_trading"},
                    follow_redirects=False,
                )
                assert r_upd.status_code == 303
                await async_db.refresh(wo)
                assert wo.letterhead_slot == "wener_trading"
                mock_email.assert_not_called()

                # 6. Deleting draft cleans it up
                r_del = await client.post(f"/work-orders/{wo.id}/delete", follow_redirects=False)
                assert r_del.status_code == 303
                assert (await async_db.execute(select(WorkOrder))).scalars().all() == []
    finally:
        app.dependency_overrides.clear()
