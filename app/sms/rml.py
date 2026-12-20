"""
SMS notification helpers using the RML Connect (Route Mobile BD) BulkSMS HTTP API.

Endpoint format:
  GET https://apibd.rmlconnect.net:8443/bulksms/personalizedbulksms
      ?username=<SMS_USERNAME>
      &password=<SMS_PASSWORD>
      &source=<SMS_SOURCE>
      &destination=8801XXXXXXXXX
      &message=<url-encoded plain text>

Success response format:
  1701|<destination>|<message_id>

CC phone numbers are stored in `system_settings` (key='cc_phones') so management
can configure them at runtime via /settings without redeploying.
The SMS_DEFAULT_CC env var is used only as a seed fallback if no DB row exists yet.

Safety guardrails:
  - SMS is additive alongside email; SMS failures never raise or block email/workflows.
  - When `SMS_TEST_OVERRIDE_NUMBER` is set, ALL outbound SMS route exclusively to
    that number (so suppliers are never accidentally texted during testing/staging).
  - Strict blind-pricing invariant: Procurement Executives and Procurement Managers
    NEVER receive quoted prices or priced quote PDF links via SMS or SMS CC.
"""
import asyncio
import logging
import os
import re
import uuid

import httpx

from app.config import get_settings

logger = logging.getLogger(__name__)

_cc_phones_cache: list[str] | None = None


def invalidate_cc_phones_cache() -> None:
    global _cc_phones_cache
    _cc_phones_cache = None


def normalize_bd_phone(raw: str | None) -> str | None:
    """Normalize Bangladesh (or international) phone numbers to RML destination format.

    Examples:
      '+8801724870996'   -> '8801724870996'
      '01724-870996'     -> '8801724870996'
      '00880 1724870996' -> '8801724870996'
      '1724870996'       -> '8801724870996'
      '8801724870996'    -> '8801724870996'
    Returns None if empty or invalid.
    """
    if not raw:
        return None
    cleaned = re.sub(r"[\s\-\(\)\.]+", "", str(raw).strip())
    if cleaned.startswith("+"):
        cleaned = cleaned[1:]
    if cleaned.startswith("00"):
        cleaned = cleaned[2:]

    if not cleaned.isdigit():
        return None

    # Local Bangladesh 11-digit mobile: 01XXXXXXXXX -> 8801XXXXXXXXX
    if len(cleaned) == 11 and cleaned.startswith("01"):
        return f"88{cleaned}"
    # 10-digit BD mobile without leading 0: 1XXXXXXXXX -> 8801XXXXXXXXX
    if len(cleaned) == 10 and cleaned.startswith("1"):
        return f"880{cleaned}"
    # Already 8801XXXXXXXXX or valid international number (11-15 digits)
    if 11 <= len(cleaned) <= 15:
        return cleaned
    return None


def _seed_cc_phones_from_env() -> list[str]:
    cfg = get_settings()
    raw = (cfg.sms_default_cc or "").strip()
    if not raw:
        return []
    phones: list[str] = []
    seen: set[str] = set()
    for part in raw.split(","):
        norm = normalize_bd_phone(part)
        if norm and norm not in seen:
            phones.append(norm)
            seen.add(norm)
    return phones


# ──────────────────────────────────────────────────────────────────────────────
# CC Phone Resolution (mirrors app/email/resend.py)
# ──────────────────────────────────────────────────────────────────────────────

async def get_cc_phones() -> list[str]:
    """Return management CC phone numbers directly from system_settings ('cc_phones')."""
    global _cc_phones_cache
    try:
        from app.database import AsyncSessionLocal
        from app.settings.models import SystemSettings

        async with AsyncSessionLocal() as db:
            row = await db.get(SystemSettings, SystemSettings.cc_phones_key())
            if row is not None:
                normalized = [p for p in (normalize_bd_phone(x) for x in row.get_list()) if p]
                _cc_phones_cache = normalized
                return _cc_phones_cache

            seeded = _seed_cc_phones_from_env()
            if seeded:
                new_row = SystemSettings(
                    key=SystemSettings.cc_phones_key(),
                    value=SystemSettings.encode_list(seeded),
                )
                db.add(new_row)
                await db.commit()
                logger.info("Seeded SMS CC phones from env: %s", seeded)
            _cc_phones_cache = seeded
            return _cc_phones_cache
    except Exception as exc:
        logger.warning("Could not load SMS CC phones from DB: %s", exc)
        if _cc_phones_cache is not None:
            return _cc_phones_cache
        return _seed_cc_phones_from_env()


async def get_procurement_manager_phones(db=None, for_user=None) -> list[str]:
    """Return normalized phone numbers of active UserRole.PROCUREMENT_MANAGER users."""
    try:
        from sqlalchemy import select
        from sqlalchemy.ext.asyncio import AsyncSession
        from sqlalchemy.orm import object_session
        from sqlalchemy.util import greenlet_spawn

        from app.auth.models import UserProfile, UserRole

        stmt = select(UserProfile.phone).where(
            UserProfile.role == UserRole.PROCUREMENT_MANAGER,
            UserProfile.is_active == True,  # noqa: E712
        )

        if db is not None:
            if isinstance(db, AsyncSession):
                result = await db.execute(stmt)
            else:
                result = await greenlet_spawn(db.execute, stmt)
            return [p for (raw,) in result.all() if (p := normalize_bd_phone(raw))]

        if for_user is not None:
            sync_s = object_session(for_user)
            if sync_s is not None:
                result = await greenlet_spawn(sync_s.execute, stmt)
                return [p for (raw,) in result.all() if (p := normalize_bd_phone(raw))]

        from app.database import AsyncSessionLocal
        async with AsyncSessionLocal() as session:
            result = await session.execute(stmt)
            return [p for (raw,) in result.all() if (p := normalize_bd_phone(raw))]
    except Exception as exc:
        logger.warning("Could not load procurement manager phones: %s", exc)
        return []


async def resolve_cc_phones(
    for_user=None,
    base_ccs: list[str] | None = None,
    db=None,
    include_procurement_managers: bool = True,
) -> list[str]:
    """Resolve final SMS CC phone list with asymmetrical chain-of-command routing.

    - Starts with system-wide management SMS CCs (`cc_phones`).
    - If `for_user` is a Procurement Executive and `include_procurement_managers` is True,
      appends active Procurement Manager phone numbers.
    - If `for_user` is a Procurement Manager, Executives are NEVER appended.
    - Pass `include_procurement_managers=False` for any priced content so blind
      procurement managers NEVER receive pricing via SMS CC.
    """
    if base_ccs is None:
        base_ccs = await get_cc_phones()

    combined: list[str] = []
    seen: set[str] = set()
    for raw in base_ccs:
        norm = normalize_bd_phone(raw)
        if norm and norm not in seen:
            combined.append(norm)
            seen.add(norm)

    if include_procurement_managers and for_user is not None:
        role_str = str(
            for_user.role.value if hasattr(for_user.role, "value") else (for_user.role or "")
        ).lower()
        is_exec = (role_str == "procurement") or getattr(for_user, "is_procurement_executive", False)
        if is_exec:
            mgr_phones = await get_procurement_manager_phones(db=db, for_user=for_user)
            for mp in mgr_phones:
                if mp not in seen:
                    combined.append(mp)
                    seen.add(mp)

    return combined


# ──────────────────────────────────────────────────────────────────────────────
# Transport (RML Connect HTTP API)
# ──────────────────────────────────────────────────────────────────────────────

async def send_sms(destination: str, message: str) -> dict:
    """Send a single SMS via RML Connect BulkSMS API.

    Never raises — returns a structured dict:
      {"ok": bool, "code": str, "destination": str, "message_id": str | None, "raw": str}
    """
    cfg = get_settings()
    norm_dest = normalize_bd_phone(destination)
    if not norm_dest:
        logger.warning("Skipping SMS: invalid phone number %r", destination)
        return {"ok": False, "code": "invalid_phone", "destination": str(destination), "message_id": None, "raw": ""}

    actual_dest = norm_dest
    actual_message = message

    override = normalize_bd_phone(cfg.sms_test_override_number)
    if override:
        actual_dest = override
        if override != norm_dest:
            actual_message = f"[TEST to {norm_dest}]\n{message}"

    if not cfg.sms_enabled or not cfg.sms_username or not cfg.sms_password:
        logger.info("SMS disabled/unconfigured — saving mock SMS for %s", actual_dest)
        try:
            os.makedirs("local_sms", exist_ok=True)
            sms_id = str(uuid.uuid4())[:8]
            with open(f"local_sms/{sms_id}_{actual_dest}.txt", "w", encoding="utf-8") as f_out:
                f_out.write(f"TO: {actual_dest}\nSOURCE: {cfg.sms_source}\n---\n{actual_message}\n")
        except Exception:
            pass
        return {"ok": False, "code": "disabled", "destination": actual_dest, "message_id": None, "raw": "mock_saved"}

    params = {
        "username": cfg.sms_username,
        "password": cfg.sms_password,
        "source": cfg.sms_source or "WENER",
        "destination": actual_dest,
        "message": actual_message,
    }
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(cfg.sms_api_url, params=params)
        body = (resp.text or "").strip()
        parts = body.split("|")
        code = parts[0].strip() if parts else ""
        msg_id = parts[2].strip() if len(parts) >= 3 else None
        ok = resp.status_code == 200 and code == "1701"
        if ok:
            logger.info("SMS sent to %s (msg_id=%s)", actual_dest, msg_id)
        else:
            logger.error("RML SMS error for %s: HTTP %s body=%r", actual_dest, resp.status_code, body)
        return {"ok": ok, "code": code or str(resp.status_code), "destination": actual_dest, "message_id": msg_id, "raw": body}
    except Exception as exc:
        logger.error("Failed to send SMS to %s: %s", actual_dest, exc)
        return {"ok": False, "code": "exception", "destination": actual_dest, "message_id": None, "raw": str(exc)}


async def send_sms_batch(messages: list[dict]) -> bool:
    """Send a batch of SMS dicts: [{'to': '8801...', 'message': '...'}].

    Deduplicates identical (destination, message) pairs and dispatches concurrently.
    Returns True if all messages succeeded, False otherwise.
    """
    if not messages:
        return False

    deduped: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for item in messages:
        dest = normalize_bd_phone(item.get("to"))
        text = (item.get("message") or "").strip()
        if not dest or not text:
            continue
        key = (dest, text)
        if key not in seen:
            seen.add(key)
            deduped.append(key)

    if not deduped:
        return False

    results = await asyncio.gather(*[send_sms(dest, text) for dest, text in deduped])
    return all(r.get("ok") for r in results)


# ──────────────────────────────────────────────────────────────────────────────
# Helpers for Formatting Clean Plain-Text SMS + CC Fan-out
# ──────────────────────────────────────────────────────────────────────────────

def _prefix(requisition_ref: str) -> str:
    return f"[{requisition_ref}] " if requisition_ref else ""


def _supplier_label(vendor_name: str, company_name: str | None = None, contact_person: str | None = None) -> str:
    comp = (company_name or vendor_name or "").strip()
    contact = (contact_person or "").strip()
    if contact and comp and contact.lower() != comp.lower():
        return f"{contact} ({comp})"
    return comp or contact or "Valued Supplier"


def _expand_with_cc(
    to_phone: str | None,
    primary_message: str,
    cc_phones: list[str],
    cc_header: str | None = None,
) -> list[dict]:
    """Build outbound SMS list for primary recipient + CC recipients (deduplicated)."""
    payloads: list[dict] = []
    primary_norm = normalize_bd_phone(to_phone)
    sent_to: set[str] = set()

    if primary_norm:
        payloads.append({"to": primary_norm, "message": primary_message})
        sent_to.add(primary_norm)

    for cc_raw in cc_phones:
        cc_norm = normalize_bd_phone(cc_raw)
        if not cc_norm or cc_norm in sent_to:
            continue
        cc_msg = f"{cc_header}\n{primary_message}" if cc_header else primary_message
        payloads.append({"to": cc_norm, "message": cc_msg})
        sent_to.add(cc_norm)

    return payloads


# ──────────────────────────────────────────────────────────────────────────────
# SMS Message Builders (1-to-1 parity with app/email/resend.py)
# ──────────────────────────────────────────────────────────────────────────────

async def build_vendor_invitation_sms(
    to_phone: str | None,
    vendor_name: str,
    requisition_title: str,
    quote_url: str,
    rfq_pdf_url: str | None = None,
    company_name: str | None = None,
    contact_person: str | None = None,
    requisition_ref: str = "",
    for_user=None,
) -> list[dict]:
    cc = await resolve_cc_phones(for_user=for_user, include_procurement_managers=True)
    label = _supplier_label(vendor_name, company_name, contact_person)
    lines = [
        f"Wener Trading Co. {_prefix(requisition_ref)}Quotation Request",
        f"To: {label}",
        f"Requisition: {requisition_title}",
        f"Submit Quote: {quote_url}",
    ]
    if rfq_pdf_url:
        lines.append(f"RFQ PDF: {rfq_pdf_url}")
    lines.append("Link is unique to you. - Wener Supplier Portal")
    msg = "\n".join(lines)
    cc_hdr = f"[CC | Supplier: {label} ({normalize_bd_phone(to_phone) or 'No phone'})]"
    return _expand_with_cc(to_phone, msg, cc, cc_header=cc_hdr)


async def build_negotiation_invitation_sms(
    to_phone: str | None,
    supplier_name: str,
    requisition_title: str,
    quote_url: str,
    rfq_pdf_url: str | None = None,
    company_name: str | None = None,
    contact_person: str | None = None,
    requisition_ref: str = "",
    for_user=None,
) -> list[dict]:
    cc = await resolve_cc_phones(for_user=for_user, include_procurement_managers=True)
    label = _supplier_label(supplier_name, company_name, contact_person)
    lines = [
        f"Wener Trading Co. {_prefix(requisition_ref)}Revised Quotation Request (Round 2)",
        f"To: {label}",
        f"Shortlisted for: {requisition_title}",
        f"Submit Revised Quote: {quote_url}",
    ]
    if rfq_pdf_url:
        lines.append(f"Revised RFQ PDF: {rfq_pdf_url}")
    lines.append("Link is unique to you. - Wener Supplier Portal")
    msg = "\n".join(lines)
    cc_hdr = f"[CC | Supplier: {label} ({normalize_bd_phone(to_phone) or 'No phone'})]"
    return _expand_with_cc(to_phone, msg, cc, cc_header=cc_hdr)


async def build_negotiation_procurement_sms(
    to_phone: str | None,
    procurement_officer_name: str,
    requisition_title: str,
    requisition_ref: str,
    contacted_suppliers: list[str],
    requisition_url: str,
    officer_user=None,
) -> list[dict]:
    cc = await resolve_cc_phones(for_user=officer_user, include_procurement_managers=True)
    suppliers_text = ", ".join(contacted_suppliers) if contacted_suppliers else "Shortlisted suppliers"
    msg = "\n".join([
        f"Wener Trading Co. {_prefix(requisition_ref)}Negotiation Started",
        f"Hi {procurement_officer_name}, Round 2 sent for: {requisition_title}",
        f"Suppliers: {suppliers_text}",
        f"Portal: {requisition_url}",
    ])
    return _expand_with_cc(to_phone, msg, cc)


async def build_submission_notification_sms(
    to_phone: str | None,
    vendor_name: str,
    requisition_title: str,
    view_url: str,
    quote_pdf_url: str | None = None,
    is_blind: bool = False,
    compare_url: str | None = None,
    requisition_ref: str = "",
    officer_user=None,
) -> list[dict]:
    """Notify procurement officer & management CCs on quotation submission.

    Enforces strict blind-pricing invariant:
      - Blind procurement roles receive status + portal link ONLY (no prices, no priced PDF link).
      - Management CC phones receive compare URL + quote PDF link.
    """
    payloads: list[dict] = []

    if not is_blind:
        cc = await resolve_cc_phones(for_user=officer_user, include_procurement_managers=False)
        lines = [
            f"Wener Trading Co. {_prefix(requisition_ref)}Quotation Submitted",
            f"Supplier: {vendor_name}",
            f"Requisition: {requisition_title}",
        ]
        if compare_url:
            lines.append(f"Compare: {compare_url}")
        lines.append(f"Details: {view_url}")
        if quote_pdf_url:
            lines.append(f"Quote PDF: {quote_pdf_url}")
        payloads.extend(_expand_with_cc(to_phone, "\n".join(lines), cc))
    else:
        # 1. Blind procurement notification (officer + manager CC if executive) — ZERO pricing/PDF
        blind_lines = [
            f"Wener Trading Co. {_prefix(requisition_ref)}Quotation Submitted",
            f"Supplier {vendor_name} submitted a quote for: {requisition_title}.",
            f"Portal: {view_url}",
        ]
        mgr_phones = (
            await get_procurement_manager_phones(for_user=officer_user)
            if (officer_user and getattr(officer_user, "is_procurement_executive", False))
            else []
        )
        payloads.extend(_expand_with_cc(to_phone, "\n".join(blind_lines), mgr_phones))

        # 2. Management CC copy (with compare link & quote PDF link)
        mgmt_ccs = await get_cc_phones()
        if mgmt_ccs:
            mgmt_lines = [
                f"[Management Copy] Wener {_prefix(requisition_ref)}Quotation Submitted",
                f"Supplier: {vendor_name}",
                f"Requisition: {requisition_title}",
            ]
            if compare_url:
                mgmt_lines.append(f"Compare: {compare_url}")
            mgmt_lines.append(f"Details: {view_url}")
            if quote_pdf_url:
                mgmt_lines.append(f"Quote PDF: {quote_pdf_url}")
            mgmt_msg = "\n".join(mgmt_lines)
            for p in mgmt_ccs:
                payloads.append({"to": p, "message": mgmt_msg})

    return payloads


async def build_submission_confirmation_sms(
    to_phone: str | None,
    vendor_name: str,
    requisition_title: str,
    quote_pdf_url: str | None = None,
    company_name: str | None = None,
    contact_person: str | None = None,
    requisition_ref: str = "",
) -> list[dict]:
    """Confirmation SMS sent to supplier upon submitting their quotation.

    NOTE: Never CCs blind procurement roles (quote PDF contains pricing).
    Only management `cc_phones` receive CC if configured.
    """
    mgmt_ccs = await get_cc_phones()
    label = _supplier_label(vendor_name, company_name, contact_person)
    lines = [
        f"Wener Trading Co. {_prefix(requisition_ref)}Quotation Received",
        f"To: {label}",
        f"Thank you. Your quotation for {requisition_title} has been received.",
    ]
    if quote_pdf_url:
        lines.append(f"Your Quote PDF: {quote_pdf_url}")
    lines.append("- Wener Supplier Portal")
    msg = "\n".join(lines)
    cc_hdr = f"[CC | Supplier Confirmation: {label}]"
    return _expand_with_cc(to_phone, msg, mgmt_ccs, cc_header=cc_hdr)


async def build_decision_notification_sms(
    to_phone: str | None,
    vendor_name: str,
    requisition_title: str,
    approved: bool | None,
    company_name: str | None = None,
    contact_person: str | None = None,
    requisition_ref: str = "",
    for_user=None,
) -> list[dict]:
    if approved is None:
        return []
    cc = await resolve_cc_phones(for_user=for_user, include_procurement_managers=True)
    label = _supplier_label(vendor_name, company_name, contact_person)
    if approved is True:
        msg = "\n".join([
            f"Wener Trading Co. {_prefix(requisition_ref)}Quotation Accepted",
            f"To: {label}",
            f"Congratulations! Your quote for {requisition_title} was accepted. Official Work Order will follow shortly.",
        ])
    else:
        msg = "\n".join([
            f"Wener Trading Co. {_prefix(requisition_ref)}Quotation Update",
            f"To: {label}",
            f"Thank you for quoting on {requisition_title}. We have decided to proceed with another vendor this time.",
        ])
    cc_hdr = f"[CC | Supplier: {label}]"
    return _expand_with_cc(to_phone, msg, cc, cc_header=cc_hdr)


async def build_award_notification_sms(
    to_phone: str | None,
    supplier_name: str,
    requisition_title: str,
    company_name: str | None = None,
    contact_person: str | None = None,
    requisition_ref: str = "",
    for_user=None,
) -> list[dict]:
    return await build_decision_notification_sms(
        to_phone=to_phone,
        vendor_name=supplier_name,
        requisition_title=requisition_title,
        approved=True,
        company_name=company_name,
        contact_person=contact_person,
        requisition_ref=requisition_ref,
        for_user=for_user,
    )


async def build_rejection_notification_sms(
    to_phone: str | None,
    supplier_name: str,
    requisition_title: str,
    company_name: str | None = None,
    contact_person: str | None = None,
    requisition_ref: str = "",
    for_user=None,
) -> list[dict]:
    return await build_decision_notification_sms(
        to_phone=to_phone,
        vendor_name=supplier_name,
        requisition_title=requisition_title,
        approved=False,
        company_name=company_name,
        contact_person=contact_person,
        requisition_ref=requisition_ref,
        for_user=for_user,
    )


async def build_cancellation_notification_sms(
    to_phone: str | None,
    supplier_name: str,
    requisition_title: str,
    company_name: str | None = None,
    contact_person: str | None = None,
    requisition_ref: str = "",
    for_user=None,
) -> list[dict]:
    cc = await resolve_cc_phones(for_user=for_user, include_procurement_managers=True)
    label = _supplier_label(supplier_name, company_name, contact_person)
    msg = "\n".join([
        f"Wener Trading Co. {_prefix(requisition_ref)}RFQ Cancelled",
        f"To: {label}",
        f"The quotation request for {requisition_title} has been cancelled. Submission link is deactivated.",
    ])
    cc_hdr = f"[CC | Supplier: {label}]"
    return _expand_with_cc(to_phone, msg, cc, cc_header=cc_hdr)


async def build_work_order_sms(
    to_phone: str | None,
    supplier_name: str,
    requisition_title: str,
    work_order_ref: str = "",
    pdf_url: str | None = None,
    company_name: str | None = None,
    contact_person: str | None = None,
    requisition_ref: str = "",
    for_user=None,
) -> list[dict]:
    cc = await resolve_cc_phones(for_user=for_user, include_procurement_managers=True)
    label = _supplier_label(supplier_name, company_name, contact_person)
    ref_tag = requisition_ref or work_order_ref
    lines = [
        f"Wener Trading Co. {_prefix(ref_tag)}Work Order Issued",
        f"To: {label}",
        f"Order: {requisition_title}",
    ]
    if work_order_ref:
        lines.append(f"WO Ref: {work_order_ref}")
    if pdf_url:
        lines.append(f"Work Order PDF: {pdf_url}")
    lines.append("Kindly proceed with delivery as agreed. - Wener Trading Co.")
    msg = "\n".join(lines)
    cc_hdr = f"[CC | WO Issued to: {label}]"
    return _expand_with_cc(to_phone, msg, cc, cc_header=cc_hdr)


async def build_challan_sms(
    supplier_name: str,
    requisition_title: str,
    challan_number: str,
    grand_total: float,
    pdf_url: str | None = None,
    requisition_ref: str = "",
) -> list[dict]:
    """SMS to management CC phones when an Accepted Challan / Invoice is finalized."""
    mgmt_ccs = await get_cc_phones()
    if not mgmt_ccs:
        return []
    lines = [
        f"Wener Trading Co. {_prefix(requisition_ref)}Accepted Challan Finalized",
        f"Requisition: {requisition_title}",
        f"Supplier: {supplier_name}",
        f"Challan: {challan_number} | Total: BDT {grand_total:,.2f}",
    ]
    if pdf_url:
        lines.append(f"Challan PDF: {pdf_url}")
    msg = "\n".join(lines)
    return [{"to": p, "message": msg} for p in mgmt_ccs]


async def build_forward_quote_cc_sms(
    vendor_name: str,
    requisition_title: str,
    compare_url: str,
    view_url: str,
    quote_pdf_url: str | None = None,
    requisition_ref: str = "",
) -> list[dict]:
    """SMS to management CC phones when a quotation copy is forwarded to CC."""
    mgmt_ccs = await get_cc_phones()
    if not mgmt_ccs:
        return []
    lines = [
        f"Wener Trading Co. {_prefix(requisition_ref)}Quotation Copy Forwarded",
        f"Supplier: {vendor_name}",
        f"Requisition: {requisition_title}",
        f"Compare: {compare_url}",
        f"Detail: {view_url}",
    ]
    if quote_pdf_url:
        lines.append(f"Quote PDF: {quote_pdf_url}")
    msg = "\n".join(lines)
    return [{"to": p, "message": msg} for p in mgmt_ccs]


async def build_forward_all_quotes_cc_sms(
    requisition_title: str,
    quote_count: int,
    vendor_names: list[str],
    compare_url: str,
    requisition_ref: str = "",
) -> list[dict]:
    """SMS to management CC phones when consolidated quotations summary is forwarded."""
    mgmt_ccs = await get_cc_phones()
    if not mgmt_ccs:
        return []
    vendors_str = ", ".join(vendor_names[:5])
    if len(vendor_names) > 5:
        vendors_str += f" (+{len(vendor_names) - 5} more)"
    lines = [
        f"Wener Trading Co. {_prefix(requisition_ref)}Quotations Summary ({quote_count} Quotes)",
        f"Requisition: {requisition_title}",
        f"Suppliers: {vendors_str}",
        f"Compare Matrix: {compare_url}",
    ]
    msg = "\n".join(lines)
    return [{"to": p, "message": msg} for p in mgmt_ccs]
