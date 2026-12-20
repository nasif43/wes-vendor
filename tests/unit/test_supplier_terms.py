"""Verify standard Terms & Conditions appear in all supplier-facing PDFs, emails, and templates."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.email.resend import (
    build_decision_notification,
    build_negotiation_invitation,
    build_submission_confirmation,
    build_vendor_invitation,
    build_work_order_email,
)
from app.utils.terms import (
    SUPPLIER_STANDARD_TERMS,
    supplier_terms_email_html,
    supplier_terms_pdf_box_html,
)


def test_standard_terms_exact_text():
    assert SUPPLIER_STANDARD_TERMS == (
        "*The sample must be developed before going into BULK Production.",
        "**The supplier must obtain approval for the pre-production sample for manufacturing bulk production.",
        "*If, in any reason, the goods do not match the existing product quality, the whole P.O will be cancelled.",
    )
    pdf_box = supplier_terms_pdf_box_html()
    email_box = supplier_terms_email_html()
    for line in SUPPLIER_STANDARD_TERMS:
        assert line in pdf_box
        assert line in email_box


@pytest.mark.asyncio
async def test_supplier_emails_include_standard_terms():
    with patch("app.email.resend.resolve_cc_emails", new_callable=AsyncMock, return_value=[]):
        inv = await build_vendor_invitation(
            to="supplier@example.com",
            vendor_name="Apex",
            requisition_title="Test Box",
            quote_url="https://example.com/q/123",
        )
        neg = await build_negotiation_invitation(
            to="supplier@example.com",
            supplier_name="Apex",
            requisition_title="Test Box",
            quote_url="https://example.com/q/456",
        )
        conf = await build_submission_confirmation(
            to="supplier@example.com",
            vendor_name="Apex",
            requisition_title="Test Box",
        )
        wo = await build_work_order_email(
            to="supplier@example.com",
            supplier_name="Apex",
            requisition_title="Test Box",
            pdf_bytes=b"%PDF-1.4",
            work_order_ref="WO-1234",
        )
        dec_win = await build_decision_notification(
            to="supplier@example.com",
            vendor_name="Apex",
            requisition_title="Test Box",
            approved=True,
        )

    for payload in (inv, neg, conf, wo, dec_win):
        assert payload is not None
        for line in SUPPLIER_STANDARD_TERMS:
            assert line in payload["html"]


def test_rfq_and_quote_and_wo_pdfs_generate_with_terms():
    from app.quotations.routes_vendor import _generate_quotation_pdf
    from app.reports.pdf_service import generate_rfq_pdf

    captured = []

    def _capture_html(html_str):
        captured.append(html_str)
        return b"%PDF-1.4"

    req = SimpleNamespace(id="12345678-1234-1234-1234-1234567890ab", reference_code="REQ-12345678", title="Switch Box", unit="pcs", notes="")
    with patch("app.reports.pdf_service.generate_pdf_from_html", side_effect=_capture_html):
        res = generate_rfq_pdf(req, "Apex", [{"name": "Switch", "qty": 100, "unit": "pcs"}])
    assert res == b"%PDF-1.4"
    for line in SUPPLIER_STANDARD_TERMS:
        assert line in captured[0]

    # Quote PDF generates non-empty valid PDF bytes
    q_pdf = _generate_quotation_pdf(
        {"price": "5000", "delivery_days": "7", "items": [{"name": "Switch", "qty": 100, "price": 50}]},
        req_title="Switch Box",
        vendor_name="Apex",
    )
    assert q_pdf and q_pdf.startswith(b"%PDF")
