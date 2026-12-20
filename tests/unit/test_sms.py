"""Unit tests for RML Connect SMS gateway, CC routing, blind-pricing guardrails, and message formatting."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.auth.models import UserRole
from app.sms.rml import (
    build_cancellation_notification_sms,
    build_challan_sms,
    build_decision_notification_sms,
    build_negotiation_invitation_sms,
    build_submission_confirmation_sms,
    build_submission_notification_sms,
    build_vendor_invitation_sms,
    build_work_order_sms,
    normalize_bd_phone,
    resolve_cc_phones,
    send_sms,
    send_sms_batch,
)


def test_normalize_bd_phone():
    assert normalize_bd_phone("+8801724870996") == "8801724870996"
    assert normalize_bd_phone("01724870996") == "8801724870996"
    assert normalize_bd_phone("01724-870-996") == "8801724870996"
    assert normalize_bd_phone("00880 1724 870996") == "8801724870996"
    assert normalize_bd_phone("1724870996") == "8801724870996"
    assert normalize_bd_phone("8801724870996") == "8801724870996"
    assert normalize_bd_phone("") is None
    assert normalize_bd_phone(None) is None
    assert normalize_bd_phone("not-a-phone") is None


@pytest.mark.anyio
async def test_send_sms_respects_test_override_and_parses_1701():
    fake_settings = SimpleNamespace(
        sms_enabled=True,
        sms_api_url="https://apibd.rmlconnect.net:8443/bulksms/personalizedbulksms",
        sms_username="Wener",
        sms_password="secret",
        sms_source="WENER",
        sms_test_override_number="+8801724870996",
    )
    captured = {}

    class _FakeResp:
        status_code = 200
        text = "1701|8801724870996|abc-123"

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def get(self, url, params=None):
            captured["url"] = url
            captured["params"] = params
            return _FakeResp()

    with patch("app.sms.rml.get_settings", return_value=fake_settings), patch(
        "app.sms.rml.httpx.AsyncClient", _FakeClient
    ):
        res = await send_sms("01911112222", "Hello supplier")

    assert res["ok"] is True
    assert res["code"] == "1701"
    assert res["message_id"] == "abc-123"
    # Supplier's real phone must NOT be texted while override is active
    assert captured["params"]["destination"] == "8801724870996"
    assert "[TEST to 8801911112222]" in captured["params"]["message"]
    assert captured["params"]["source"] == "WENER"


@pytest.mark.anyio
async def test_send_sms_batch_deduplicates():
    sent = []

    async def _fake_send(dest, msg):
        sent.append((dest, msg))
        return {"ok": True, "code": "1701", "destination": dest, "message_id": "1", "raw": "1701"}

    with patch("app.sms.rml.send_sms", side_effect=_fake_send):
        ok = await send_sms_batch([
            {"to": "+8801724870996", "message": "Hello"},
            {"to": "01724870996", "message": "Hello"},
            {"to": "01724870996", "message": "Second"},
        ])

    assert ok is True
    assert len(sent) == 2


@pytest.mark.anyio
async def test_resolve_cc_phones_asymmetrical_hierarchy():
    exec_user = SimpleNamespace(role=UserRole.PROCUREMENT, is_procurement_executive=True)
    mgr_user = SimpleNamespace(role=UserRole.PROCUREMENT_MANAGER, is_procurement_executive=False)

    with patch("app.sms.rml.get_cc_phones", new=AsyncMock(return_value=["8801700000001"])), patch(
        "app.sms.rml.get_procurement_manager_phones", new=AsyncMock(return_value=["8801700000002"])
    ):
        # Executive activity CCs management + procurement manager
        exec_ccs = await resolve_cc_phones(for_user=exec_user, include_procurement_managers=True)
        assert exec_ccs == ["8801700000001", "8801700000002"]

        # Priced content excludes procurement managers
        priced_ccs = await resolve_cc_phones(for_user=exec_user, include_procurement_managers=False)
        assert priced_ccs == ["8801700000001"]

        # Manager activity NEVER CCs executives (only management CCs)
        mgr_ccs = await resolve_cc_phones(for_user=mgr_user, include_procurement_managers=True)
        assert mgr_ccs == ["8801700000001"]


@pytest.mark.anyio
async def test_vendor_invitation_sms_includes_form_and_pdf_links_plus_cc():
    with patch("app.sms.rml.resolve_cc_phones", new=AsyncMock(return_value=["8801724870996"])):
        msgs = await build_vendor_invitation_sms(
            to_phone="01812345678",
            vendor_name="Dynamic Dreams",
            requisition_title="Wener Switch Box",
            quote_url="https://procurement.wenerbd.cloud/q/tok123",
            rfq_pdf_url="https://procurement.wenerbd.cloud/vendor-quote/tok123/rfq.pdf",
            company_name="Dynamic Dreams",
            requisition_ref="REQ-ABCD1234",
        )

    assert len(msgs) == 2
    assert msgs[0]["to"] == "8801812345678"
    assert "https://procurement.wenerbd.cloud/q/tok123" in msgs[0]["message"]
    assert "https://procurement.wenerbd.cloud/vendor-quote/tok123/rfq.pdf" in msgs[0]["message"]
    assert "[REQ-ABCD1234]" in msgs[0]["message"]
    assert msgs[1]["to"] == "8801724870996"
    assert "[CC | Supplier:" in msgs[1]["message"]


@pytest.mark.anyio
async def test_submission_notification_sms_respects_blind_pricing():
    exec_user = SimpleNamespace(role=UserRole.PROCUREMENT, is_procurement_executive=True)
    with patch("app.sms.rml.get_procurement_manager_phones", new=AsyncMock(return_value=["8801711111111"])), patch(
        "app.sms.rml.get_cc_phones", new=AsyncMock(return_value=["8801724870996"])
    ):
        msgs = await build_submission_notification_sms(
            to_phone="01722222222",
            vendor_name="Dynamic Dreams",
            requisition_title="Switch Boxes",
            view_url="https://procurement.wenerbd.cloud/quotations/detail/1",
            quote_pdf_url="https://procurement.wenerbd.cloud/vendor-quote/tok/quote.pdf",
            is_blind=True,
            compare_url="https://procurement.wenerbd.cloud/quotations/compare/1",
            requisition_ref="REQ-11112222",
            officer_user=exec_user,
        )

    by_phone = {m["to"]: m["message"] for m in msgs}
    assert set(by_phone.keys()) == {"8801722222222", "8801711111111", "8801724870996"}
    # Procurement executive & manager MUST NOT receive quote PDF or compare link
    for blind_phone in ("8801722222222", "8801711111111"):
        assert "quote.pdf" not in by_phone[blind_phone]
        assert "/compare/" not in by_phone[blind_phone]
    # Management CC receives compare URL + quote PDF URL
    assert "quote.pdf" in by_phone["8801724870996"]
    assert "/compare/" in by_phone["8801724870996"]


@pytest.mark.anyio
async def test_submission_confirmation_sms_never_ccs_blind_procurement():
    with patch("app.sms.rml.get_cc_phones", new=AsyncMock(return_value=["8801724870996"])):
        msgs = await build_submission_confirmation_sms(
            to_phone="01812345678",
            vendor_name="Supplier A",
            requisition_title="PP Virgin",
            quote_pdf_url="https://procurement.wenerbd.cloud/vendor-quote/tok/quote.pdf",
            requisition_ref="REQ-99990000",
        )
    assert [m["to"] for m in msgs] == ["8801812345678", "8801724870996"]
    assert "quote.pdf" in msgs[0]["message"]


@pytest.mark.anyio
async def test_work_order_decision_cancellation_and_challan_sms_builders():
    with patch("app.sms.rml.resolve_cc_phones", new=AsyncMock(return_value=["8801724870996"])), patch(
        "app.sms.rml.get_cc_phones", new=AsyncMock(return_value=["8801724870996"])
    ):
        wo_msgs = await build_work_order_sms(
            to_phone="01900001111",
            supplier_name="Texograph",
            requisition_title="LED Boxes",
            work_order_ref="WO123456",
            pdf_url="https://procurement.wenerbd.cloud/vendor-quote/tok/work-order.pdf",
            requisition_ref="REQ-12345678",
        )
        assert any("work-order.pdf" in m["message"] for m in wo_msgs)

        dec_msgs = await build_decision_notification_sms(
            to_phone="01900001111",
            vendor_name="Texograph",
            requisition_title="LED Boxes",
            approved=True,
            requisition_ref="REQ-12345678",
        )
        assert any("Congratulations" in m["message"] for m in dec_msgs)

        cancel_msgs = await build_cancellation_notification_sms(
            to_phone="01900001111",
            supplier_name="Texograph",
            requisition_title="LED Boxes",
            requisition_ref="REQ-12345678",
        )
        assert any("cancelled" in m["message"].lower() for m in cancel_msgs)

        challan_msgs = await build_challan_sms(
            supplier_name="Texograph",
            requisition_title="LED Boxes",
            challan_number="CH-2026-01",
            grand_total=125000.0,
            pdf_url="https://procurement.wenerbd.cloud/uploads/challans/1.pdf",
            requisition_ref="REQ-12345678",
        )
        assert len(challan_msgs) == 1
        assert "125,000.00" in challan_msgs[0]["message"]
        assert "challans/1.pdf" in challan_msgs[0]["message"]

        neg_msgs = await build_negotiation_invitation_sms(
            to_phone="01900001111",
            supplier_name="Texograph",
            requisition_title="LED Boxes",
            quote_url="https://procurement.wenerbd.cloud/q/v2tok",
            rfq_pdf_url="https://procurement.wenerbd.cloud/vendor-quote/v2tok/rfq.pdf",
            requisition_ref="REQ-12345678",
        )
        assert any("Round 2" in m["message"] and "rfq.pdf" in m["message"] for m in neg_msgs)
