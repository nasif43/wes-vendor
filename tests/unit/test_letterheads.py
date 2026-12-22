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

    # Explicit 'none' renders plain A4 for printing onto physical pre-printed pads
    key4, url4, _, _ = await resolve_letterhead(async_db, "none")
    assert key4 == "none"
    assert url4 is None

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
async def test_ephemeral_preview_modal_blind_guard_and_storage_relative_url(async_db):
    from app.storage import upload_file
    import tempfile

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
    proc_exec = UserProfile(
        id=str(uuid.uuid4()),
        email="exec-lh@wenerbd.com",
        username="exec_lh",
        full_name="Exec LH",
        role=UserRole.PROCUREMENT,
        can_view_quotations=False,
        can_view_all_requisitions=True,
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
        created_by=proc_exec.id,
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
    async_db.add_all([admin, proc_exec, vendor, req, rv, q, dec])
    await async_db.commit()

    # Storage helper must return root-relative /uploads/... (never hardcoded localhost:8000)
    with tempfile.TemporaryDirectory() as tmp:
        with patch("app.storage.get_settings") as mock_cfg:
            mock_cfg.return_value = SimpleNamespace(upload_dir=tmp, app_url="http://localhost:8000")
            saved_url = await upload_file("", "letterheads/test.png", b"png-bytes", "image/png")
            assert saved_url == "/uploads/letterheads/test.png"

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

                # 2. Ephemeral preview with pad + notes writes ZERO DB rows and sends ZERO email
                r_prev = await client.get(
                    f"/work-orders/preview/{req.id}/{rv.id}",
                    params={"letterhead_slot": "temco", "notes": "Deliver before noon"},
                )
                assert r_prev.status_code == 200
                assert r_prev.content.startswith(b"%PDF")
                assert (await async_db.execute(select(WorkOrder))).scalars().all() == []
                mock_email.assert_not_called()

                # 3. Plain A4 (none) preview works cleanly too
                r_plain = await client.get(f"/work-orders/preview/{req.id}/{rv.id}?letterhead_slot=none")
                assert r_plain.status_code == 200
                assert r_plain.content.startswith(b"%PDF")

                # 4. Detail page shows native <dialog> Issue WO modal trigger (no persistent draft button)
                r_det = await client.get(f"/requisitions/{req.id}")
                assert r_det.status_code == 200
                assert 'id="issue-wo-modal"' in r_det.text
                assert "openIssueWoModal(this)" in r_det.text
                assert "Save Draft" not in r_det.text

                # 5. Persistent draft route removed cleanly
                r_draft = await client.post(f"/work-orders/draft/{req.id}/{rv.id}")
                assert r_draft.status_code in (404, 405)

                # 6. Pre-award blind pricing strictly blocks procurement role from previewing priced PO
                req.status = RequisitionStatus.IN_PROGRESS
                await async_db.commit()
                app.dependency_overrides[get_current_user] = lambda: proc_exec
                r_blind = await client.get(f"/work-orders/preview/{req.id}/{rv.id}?letterhead_slot=temco")
                assert r_blind.status_code == 403
    finally:
        app.dependency_overrides.clear()
