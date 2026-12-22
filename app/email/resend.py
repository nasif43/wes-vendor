"""
Email helpers using the Resend Python SDK.

CC recipients are fetched from the system_settings DB table (key='cc_emails')
so management can configure them via /settings without a redeploy.
The DEFAULT_CC env var is only used as a seed fallback if no DB row exists yet.

Resend API reference: https://resend.com/docs/api-reference/emails/send-email
  - `cc` accepts a list of email strings
  - `to` accepts a list of email strings
  - `from` must be a verified sending address
"""
import asyncio
import logging

import resend

from app.config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()

if settings.resend_api_key:
    resend.api_key = settings.resend_api_key


_cc_cache: list[str] | None = None


def invalidate_cc_cache() -> None:
    global _cc_cache
    _cc_cache = None


def _seed_from_env() -> list[str]:
    env_cc = settings.default_cc.strip() if settings.default_cc else ""
    return [e.strip() for e in env_cc.split(",") if e.strip()] if env_cc else []


# ──────────────────────────────────────────────────────────────────────────────
# CC helpers
# ──────────────────────────────────────────────────────────────────────────────

async def get_cc_emails() -> list[str]:
    """
    Return the current CC list directly from the database.
    Always queries the DB so changes made in /settings take effect immediately
    across all Uvicorn worker processes without stale cache delays.
    Falls back to in-memory cache or DEFAULT_CC env var if DB query fails.
    Never raises — returns [] on any error.
    """
    global _cc_cache
    try:
        from app.database import AsyncSessionLocal
        from app.settings.models import SystemSettings

        async with AsyncSessionLocal() as db:
            row = await db.get(SystemSettings, SystemSettings.cc_emails_key())
            if row is not None:
                _cc_cache = row.get_list()
                return _cc_cache

            # No DB row yet — seed from env var and persist
            seeded = _seed_from_env()
            if seeded:
                new_row = SystemSettings(
                    key=SystemSettings.cc_emails_key(),
                    value=SystemSettings.encode_list(seeded),
                )
                db.add(new_row)
                await db.commit()
                logger.info("Seeded CC emails from env: %s", seeded)
            _cc_cache = seeded
            return _cc_cache
    except Exception as exc:
        logger.warning("Could not load CC emails from DB: %s", exc)
        if _cc_cache is not None:
            return _cc_cache
        return _seed_from_env()


def _apply_cc(payload: dict, cc: list[str]) -> dict:
    """Attach cc field to a Resend email payload if the list is non-empty."""
    if cc:
        payload["cc"] = cc
    return payload


async def get_procurement_manager_emails(db=None, for_user=None) -> list[str]:
    """
    Return active email addresses of all users with role UserRole.PROCUREMENT_MANAGER.
    Used for routing CC copies of all procurement activity and notifications.
    Supports explicit db session, inspection of for_user session, or fallback to AsyncSessionLocal.
    """
    try:
        from app.auth.models import UserProfile, UserRole
        from sqlalchemy import select
        from sqlalchemy.ext.asyncio import AsyncSession
        from sqlalchemy.orm import object_session
        from sqlalchemy.util import greenlet_spawn

        stmt = select(UserProfile.email).where(
            UserProfile.role == UserRole.PROCUREMENT_MANAGER,
            UserProfile.is_active == True,
        )

        if db is not None:
            if isinstance(db, AsyncSession):
                result = await db.execute(stmt)
            else:
                result = await greenlet_spawn(db.execute, stmt)
            return [email.strip() for (email,) in result.all() if email and email.strip()]

        if for_user is not None:
            sync_s = object_session(for_user)
            if sync_s is not None:
                result = await greenlet_spawn(sync_s.execute, stmt)
                return [email.strip() for (email,) in result.all() if email and email.strip()]

        from app.database import AsyncSessionLocal
        async with AsyncSessionLocal() as session:
            result = await session.execute(stmt)
            return [email.strip() for (email,) in result.all() if email and email.strip()]
    except Exception as exc:
        logger.warning("Could not load procurement manager emails: %s", exc)
        return []


async def resolve_cc_emails(
    for_user=None,
    base_ccs: list[str] | None = None,
    db=None,
) -> list[str]:
    """
    Resolve the final CC list for an email.
    Starts with system-wide CCs.
    If `for_user` is a Procurement Executive (role 'procurement' or is_procurement_executive=True),
    automatically appends all active Procurement Manager email addresses
    so the manager oversees all executive correspondence.
    If `for_user` is a Procurement Manager, executives are NOT appended.
    """
    if base_ccs is None:
        base_ccs = await get_cc_emails()

    combined: list[str] = list(base_ccs)
    seen_lower = {e.lower() for e in combined}

    if for_user is not None:
        role_str = str(for_user.role.value if hasattr(for_user.role, "value") else (for_user.role or "")).lower()
        is_exec = (role_str == "procurement") or getattr(for_user, "is_procurement_executive", False)
        if is_exec:
            manager_emails = await get_procurement_manager_emails(db=db, for_user=for_user)
            for m_email in manager_emails:
                if m_email.lower() not in seen_lower:
                    combined.append(m_email)
                    seen_lower.add(m_email.lower())

    return combined


# ──────────────────────────────────────────────────────────────────────────────
# Batch sender
# ──────────────────────────────────────────────────────────────────────────────

async def send_batch(params: list[dict]) -> bool:
    if not settings.resend_api_key or settings.resend_api_key == "re_xxxxxxxxx":
        logger.warning("Resend API key not configured — skipping %d email(s)", len(params))
        import os, uuid
        os.makedirs("local_emails", exist_ok=True)
        for p in params:
            email_id = str(uuid.uuid4())[:8]
            html_content = p.get("html", "")
            with open(f"local_emails/{email_id}.html", "w") as f_out:
                f_out.write(html_content)
            logger.info("--> Saved mock email to local_emails/%s.html", email_id)
        return False
    if not params:
        return False

    # Ensure all outgoing emails strictly use wenerbd.cloud instead of legacy domains
    for p in params:
        if "from" in p and "coolcompany.tech" in p["from"]:
            p["from"] = p["from"].replace("coolcompany.tech", "wenerbd.cloud")

    async def _send_async(p):
        def _send():
            return resend.Emails.send(p)
        try:
            result = await asyncio.to_thread(_send)
            return "id" in result
        except Exception as e:
            logger.error("Failed to send email: %s", e)
            return False

    # Execute all email requests concurrently to prevent hindering the user's workflow
    results = await asyncio.gather(*[_send_async(p) for p in params])
    success = all(results)
    
    if success:
        logger.info("Sent %d email(s) concurrently using Emails.send", len(params))
    return success

# ──────────────────────────────────────────────────────────────────────────────
# Email builders — all pull CC from DB via get_cc_emails()
# ──────────────────────────────────────────────────────────────────────────────

def _format_supplier_salutation(
    vendor_name: str,
    company_name: str | None = None,
    contact_person: str | None = None,
) -> str:
    """Format salutation as: To [supplier name] from [supplier organisation name in bold]."""
    comp = (company_name or vendor_name or "").strip()
    contact = (contact_person or "").strip()
    if contact and comp and contact.lower() != comp.lower():
        return f"To {contact} from <strong>{comp}</strong>,"
    elif comp:
        return f"To <strong>{comp}</strong>,"
    elif contact:
        return f"To <strong>{contact}</strong>,"
    return "To Valued Supplier,"


def _format_recipient_cc_box(
    to: str,
    vendor_name: str,
    company_name: str | None = None,
    contact_person: str | None = None,
) -> str:
    """Explicitly show management CC who was the supplier and which email address received it."""
    comp = (company_name or vendor_name or "").strip()
    contact = (contact_person or "").strip()
    contact_str = f"{contact} &lt;{to}&gt;" if contact else f"&lt;{to}&gt;"
    return f"""
    <div style="background:#f8fafc; border:1px solid #e2e8f0; border-radius:8px; padding:10px 14px; margin-bottom:16px; font-size:12px; color:#475569; line-height:1.5;">
      <span style="font-size:10px; font-weight:700; color:#64748b; text-transform:uppercase; letter-spacing:0.5px; display:block; margin-bottom:2px;">Dispatched To Supplier:</span>
      <strong>To:</strong> {contact_str}<br>
      <strong>Organization:</strong> <strong>{comp}</strong>
    </div>
    """


def _email_footer() -> str:
    return """
    <p style="margin-top:24px; color:#334155; line-height:1.6; font-size:13px;">
    Regards,<br>
    <strong>Wener Trading Company</strong>
    </p>
    """


async def build_vendor_invitation(
    to: str,
    vendor_name: str,
    requisition_title: str,
    quote_url: str,
    pdf_bytes: bytes | None = None,
    company_name: str | None = None,
    contact_person: str | None = None,
    requisition_ref: str = "",
    for_user=None,
) -> dict:
    cc = await resolve_cc_emails(for_user=for_user)
    salutation = _format_supplier_salutation(vendor_name, company_name, contact_person)
    cc_box = _format_recipient_cc_box(to, vendor_name, company_name, contact_person) if cc else ""
    footer = _email_footer()
    prefix = f"[{requisition_ref}] " if requisition_ref else ""

    from app.utils.terms import supplier_terms_email_html
    terms_html = supplier_terms_email_html()

    html = f"""
    {cc_box}
    <h2>Quotation Request</h2>
    <p>{salutation}</p>
    <p>You have been invited to submit a quotation for: <strong>{requisition_title}</strong>.</p>
    <p>Please review the attached Request for Quotation (RFQ) document with specifications.</p>
    <p><a href="{quote_url}" style="display:inline-block;background:#1d4ed8;color:white;padding:10px 20px;border-radius:6px;text-decoration:none;font-weight:600;margin:15px 0;">Click here to submit your quotation online</a></p>
    <p>This link is unique to you. Do not share it.</p>
    {terms_html}
    {footer}
    """
    payload = {
        "from": f"Wener Supplier Management <{settings.mail_from}>",
        "to": [to],
        "subject": f"{prefix}Quotation Request: {requisition_title}",
        "html": html,
    }
    if pdf_bytes:
        payload["attachments"] = [{"filename": f"RFQ_{requisition_title.replace(' ', '_')}.pdf", "content": list(pdf_bytes), "content_type": "application/pdf"}]
    return _apply_cc(payload, cc)


async def build_decision_notification(
    to: str,
    vendor_name: str,
    requisition_title: str,
    approved: bool | None,
    company_name: str | None = None,
    contact_person: str | None = None,
    requisition_ref: str = "",
    for_user=None,
) -> dict | None:
    prefix = f"[{requisition_ref}] " if requisition_ref else ""
    salutation = _format_supplier_salutation(vendor_name, company_name, contact_person)
    cc_box = _format_recipient_cc_box(to, vendor_name, company_name, contact_person)
    footer = _email_footer()

    if approved is True:
        from app.utils.terms import supplier_terms_email_html
        subject = f"{prefix}Congratulations! Your quote for {requisition_title} was accepted"
        body = (
            f"{cc_box}<p>{salutation}</p><p>Your quotation for "
            f"<strong>{requisition_title}</strong> has been accepted. "
            f"We will be in touch shortly with official next steps.</p>"
            f"{supplier_terms_email_html()}"
            f"{footer}"
        )
    elif approved is False:
        subject = f"{prefix}Update on your quote for {requisition_title}"
        body = (
            f"{cc_box}<p>{salutation}</p><p>Thank you for your quotation for "
            f"<strong>{requisition_title}</strong>. Unfortunately, "
            f"we have decided to go with another vendor this time.</p>"
            f"{footer}"
        )
    else:
        return None

    cc = await resolve_cc_emails(for_user=for_user)
    return _apply_cc({
        "from": f"Wener Supplier Management <{settings.mail_from}>",
        "to": [to],
        "subject": subject,
        "html": body,
    }, cc)


async def build_submission_notification(
    to: str,
    vendor_name: str,
    requisition_title: str,
    view_url: str,
    pdf_bytes: bytes | None = None,
    is_blind: bool = False,
    compare_url: str | None = None,
    requisition_ref: str = "",
    officer_user=None,
) -> list[dict]:
    cc = await resolve_cc_emails(for_user=officer_user)
    prefix = f"[{requisition_ref}] " if requisition_ref else ""
    footer = _email_footer()

    compare_block = ""
    if compare_url:
        compare_block = f"""
        <p style="margin: 20px 0 16px 0;">
            <a href="{compare_url}" style="display:inline-block;background:#1d4ed8;color:#ffffff;padding:10px 20px;border-radius:8px;text-decoration:none;font-weight:600;font-size:13px;">
                📊 Compare All Quotations Side-by-Side
            </a>
        </p>
        """

    html = f"""
    <h2>Quotation Submitted</h2>
    <p>Supplier <strong>{vendor_name}</strong> has submitted a quotation for your requisition: <strong>{requisition_title}</strong>.</p>
    {compare_block}
    <p><a href="{view_url}" style="font-size:13px;color:#2563eb;">View this quotation details in the portal &rarr;</a></p>
    {footer}
    """
    
    payloads = []
    
    # 1. Primary email for Procurement (Officer + Manager CC)
    to_payload = {
        "from": f"Wener Supplier Management <{settings.mail_from}>",
        "to": [to],
        "subject": f"{prefix}{requisition_title} - {vendor_name}",
        "html": html,
    }
    
    if not is_blind:
        # Non-blind mode: attach PDF and CC everyone on the single email
        if pdf_bytes:
            to_payload["attachments"] = [{"filename": f"Quotation_{vendor_name.replace(' ', '_')}.pdf", "content": list(pdf_bytes), "content_type": "application/pdf"}]
        to_payload = _apply_cc(to_payload, cc)
        payloads.append(to_payload)
    else:
        # Blind mode:
        # Neither Executive nor Manager may see prices in emails or attachments.
        # But Manager is CC'd on the Executive's notification so the manager knows the executive was alerted.
        manager_emails = await get_procurement_manager_emails(for_user=officer_user) if (
            officer_user and getattr(officer_user, "is_procurement_executive", False)
        ) else []
        if manager_emails:
            to_payload = _apply_cc(to_payload, manager_emails)
        payloads.append(to_payload)
        
        # 2. Separate email for Top Management CCs (MD/Chairman) so they get the PDF with pricing
        mgmt_ccs = await get_cc_emails()
        if mgmt_ccs:
            cc_box = f"""
            <div style="background:#f8fafc; border:1px solid #e2e8f0; border-radius:8px; padding:10px 14px; margin-bottom:16px; font-size:12px; color:#475569;">
              <strong>Submitted By:</strong> <strong>{vendor_name}</strong> &nbsp;|&nbsp; <strong>Requisition:</strong> {requisition_title}
            </div>
            """
            cc_payload = {
                "from": f"Wener Supplier Management <{settings.mail_from}>",
                "to": mgmt_ccs,
                "subject": f"{prefix}Management Copy: {requisition_title} - {vendor_name}",
                "html": f"{cc_box}{html}",
            }
            if pdf_bytes:
                cc_payload["attachments"] = [{"filename": f"Quotation_{vendor_name.replace(' ', '_')}.pdf", "content": list(pdf_bytes), "content_type": "application/pdf"}]
            payloads.append(cc_payload)
            
    return payloads


async def build_submission_confirmation(
    to: str,
    vendor_name: str,
    requisition_title: str,
    pdf_bytes: bytes | None = None,
    company_name: str | None = None,
    contact_person: str | None = None,
    requisition_ref: str = "",
    for_user=None,
) -> dict:
    # Strictly supplier-only receipt: NEVER CC internal procurement/management here.
    # Internal notifications (blind-safe for procurement, priced copy for management)
    # are dispatched separately by build_submission_notification().
    salutation = _format_supplier_salutation(vendor_name, company_name, contact_person)
    footer = _email_footer()
    prefix = f"[{requisition_ref}] " if requisition_ref else ""

    from app.utils.terms import supplier_terms_email_html
    terms_html = supplier_terms_email_html()

    html = f"""
    <h2>Quotation Received</h2>
    <p>{salutation}</p>
    <p>Thank you for submitting your quotation for <strong>{requisition_title}</strong>. We have received it successfully and will review it shortly.</p>
    <p>Attached is a copy of your submitted quotation for your records.</p>
    {terms_html}
    {footer}
    """
    payload = {
        "from": f"Wener Supplier Management <{settings.mail_from}>",
        "to": [to],
        "subject": f"{prefix}Quotation Received: {requisition_title}",
        "html": html,
    }
    if pdf_bytes:
        payload["attachments"] = [{
            "filename": f"Quotation_Submitted_{requisition_title.replace(' ', '_')}.pdf",
            "content": list(pdf_bytes),
            "content_type": "application/pdf"
        }]
    return payload


async def build_work_order_email(
    to: str,
    supplier_name: str,
    requisition_title: str,
    pdf_bytes: bytes,
    work_order_ref: str = "",
    company_name: str | None = None,
    contact_person: str | None = None,
    requisition_ref: str = "",
    for_user=None,
) -> dict:
    """Work order email with PDF attachment sent to winning supplier + management CC."""
    cc = await resolve_cc_emails(for_user=for_user)
    salutation = _format_supplier_salutation(supplier_name, company_name, contact_person)
    cc_box = _format_recipient_cc_box(to, supplier_name, company_name, contact_person) if cc else ""
    footer = _email_footer()
    prefix = f"[{requisition_ref or work_order_ref}] " if (requisition_ref or work_order_ref) else ""

    from app.utils.terms import supplier_terms_email_html
    terms_html = supplier_terms_email_html()

    html = f"""
    {cc_box}
    <h2>Work Order Issued</h2>
    <p>{salutation}</p>
    <p>Please find attached the official Work Order / Purchase Order for
    <strong>{requisition_title}</strong>.</p>
    <p>Kindly proceed with the delivery of the requested items as per the agreed
    specifications and timeline.</p>
    {f'<p>Work Order Reference: <strong>{work_order_ref}</strong></p>' if work_order_ref else ''}
    {terms_html}
    <p>If you have any questions regarding this order, please contact us directly.</p>
    {footer}
    """
    payload = {
        "from": f"Wener Supplier Management <{settings.mail_from}>",
        "to": [to],
        "subject": f"{prefix}Work Order: {requisition_title}",
        "html": html,
        "attachments": [{
            "filename": f"WorkOrder_{work_order_ref or 'ref'}.pdf",
            "content": list(pdf_bytes),
        }],
    }
    return _apply_cc(payload, cc)


async def build_invoice_email(
    to: str,
    supplier_name: str,
    requisition_title: str,
    invoice_number: str,
    grand_total: float,
    pdf_bytes: bytes,
    requisition_ref: str = "",
    for_user=None,
) -> dict:
    """Invoice email with PDF attachment sent to management CC on invoice finalization."""
    cc = await resolve_cc_emails(for_user=for_user)
    prefix = f"[{requisition_ref}] " if requisition_ref else ""
    cc_box = _format_recipient_cc_box(to, supplier_name) if cc else ""
    footer = _email_footer()

    html = f"""
    {cc_box}
    <h2>Invoice Generated</h2>
    <p>The invoice for requisition <strong>{requisition_title}</strong> has been
    generated and finalized.</p>
    <table style="font-family: sans-serif; font-size: 14px; width: 100%; max-width: 400px; margin: 16px 0;">
      <tr><td style="padding: 4px 0; color: #666;">Supplier:</td>
          <td style="padding: 4px 0; font-weight: 600;">{supplier_name}</td></tr>
      <tr><td style="padding: 4px 0; color: #666;">Invoice No:</td>
          <td style="padding: 4px 0; font-weight: 600;">{invoice_number}</td></tr>
      <tr><td style="padding: 4px 0; color: #666;">Total Payable:</td>
          <td style="padding: 4px 0; font-weight: 700; font-size: 16px;">BDT {grand_total:.2f}</td></tr>
    </table>
    <p style="font-size: 12px; color: #888;">This invoice reflects accepted quantities only.
    Rejected items have been excluded from the total.</p>
    {footer}
    """
    payload = {
        "from": f"Wener Supplier Management <{settings.mail_from}>",
        "to": [to],
        "subject": f"{prefix}Invoice #{invoice_number} — {requisition_title} (BDT {grand_total:.2f})",
        "html": html,
        "attachments": [{
            "filename": f"Invoice_{invoice_number}.pdf",
            "content": list(pdf_bytes),
        }],
    }
    return _apply_cc(payload, cc)


async def build_negotiation_invitation(
    to: str,
    supplier_name: str,
    requisition_title: str,
    quote_url: str,
    pdf_bytes: bytes | None = None,
    company_name: str | None = None,
    contact_person: str | None = None,
    requisition_ref: str = "",
    for_user=None,
) -> dict:
    """v2 negotiation invitation — clearly labeled as a revision request.
    
    Sent to shortlisted suppliers when management starts the negotiation round.
    """
    cc = await resolve_cc_emails(for_user=for_user)
    salutation = _format_supplier_salutation(supplier_name, company_name, contact_person)
    cc_box = _format_recipient_cc_box(to, supplier_name, company_name, contact_person) if cc else ""
    footer = _email_footer()
    prefix = f"[{requisition_ref}] " if requisition_ref else ""

    from app.utils.terms import supplier_terms_email_html
    terms_html = supplier_terms_email_html()

    html = f"""
    {cc_box}
    <h2>Revised Quotation Request (Round 2)</h2>
    <p>{salutation}</p>
    <p>You have been shortlisted for the next round of evaluation for:
    <strong>{requisition_title}</strong>.</p>
    <p>We invite you to submit a <strong>revised quotation</strong> for the specific
    items allocated to you. Please review the attached Request for Quotation (RFQ) document.</p>
    <p><a href="{quote_url}" style="display:inline-block;background:#1d4ed8;color:white;
    padding:10px 20px;border-radius:6px;text-decoration:none;font-weight:600;
    margin:20px 0;">Submit Revised Quotation</a></p>
    <p>This link is unique to you. Do not share it.</p>
    {terms_html}
    {footer}
    """
    payload = {
        "from": f"Wener Supplier Management <{settings.mail_from}>",
        "to": [to],
        "subject": f"{prefix}Revised Quotation Request (Round 2): {requisition_title}",
        "html": html,
    }
    if pdf_bytes:
        payload["attachments"] = [{"filename": f"Revised_RFQ_{requisition_title.replace(' ', '_')}.pdf", "content": list(pdf_bytes), "content_type": "application/pdf"}]
    return _apply_cc(payload, cc)


async def build_negotiation_procurement_notification(
    to: str,
    procurement_officer_name: str,
    requisition_title: str,
    requisition_ref: str,
    contacted_suppliers: list[str],
    requisition_url: str,
    officer_user=None,
) -> dict:
    """Notify the procurement officer that negotiation requests have been dispatched to specific suppliers."""
    cc = await resolve_cc_emails(for_user=officer_user)
    prefix = f"[{requisition_ref}] " if requisition_ref else ""
    suppliers_list_html = "".join(f"<li><strong>{s}</strong></li>" for s in contacted_suppliers)
    footer = _email_footer()

    html = f"""
    <h2>Negotiation Started: {requisition_ref} — {requisition_title}</h2>
    <p>Dear {procurement_officer_name},</p>
    <p>Management has initiated a negotiation round for <strong>{requisition_ref} ({requisition_title})</strong>.</p>
    <p>The following suppliers have been contacted directly with revised quotation requests:</p>
    <ul>
        {suppliers_list_html}
    </ul>
    <p>You may follow up with these suppliers by phone or resend them their quotation links via the portal in case they require assistance providing their revised quote.</p>
    <p><a href="{requisition_url}" style="display:inline-block;background:#2563eb;color:white;
    padding:10px 20px;border-radius:6px;text-decoration:none;font-weight:600;
    margin:15px 0;">View Requisition &amp; Quotation Links</a></p>
    {footer}
    """
    return _apply_cc({
        "from": f"Wener Supplier Management <{settings.mail_from}>",
        "to": [to],
        "subject": f"{prefix}Negotiation Started: {requisition_ref} ({requisition_title})",
        "html": html,
    }, cc)


async def build_rejection_notification(
    to: str,
    supplier_name: str,
    requisition_title: str,
    company_name: str | None = None,
    contact_person: str | None = None,
    requisition_ref: str = "",
    for_user=None,
) -> dict:
    """Rejection notification sent to non-shortlisted suppliers after negotiation starts."""
    cc = await resolve_cc_emails(for_user=for_user)
    prefix = f"[{requisition_ref}] " if requisition_ref else ""
    salutation = _format_supplier_salutation(supplier_name, company_name, contact_person)
    cc_box = _format_recipient_cc_box(to, supplier_name, company_name, contact_person) if cc else ""
    footer = _email_footer()

    html = f"""
    {cc_box}
    <h2>Update on Your Quotation</h2>
    <p>{salutation}</p>
    <p>Thank you for your quotation for <strong>{requisition_title}</strong>.</p>
    <p>After careful evaluation, we regret to inform you that we will not be
    proceeding with your quotation for this particular requisition.</p>
    <p>We appreciate your participation and hope to work with you on future
    opportunities.</p>
    {footer}
    """
    return _apply_cc({
        "from": f"Wener Supplier Management <{settings.mail_from}>",
        "to": [to],
        "subject": f"{prefix}Update on Your Quotation: {requisition_title}",
        "html": html,
    }, cc)


async def build_award_notification(
    to: str,
    supplier_name: str,
    requisition_title: str,
    company_name: str | None = None,
    contact_person: str | None = None,
    requisition_ref: str = "",
    for_user=None,
) -> dict:
    """Award notification sent to winning supplier when management selects them.
    
    Informs the winner that they've been selected and to expect a Work Order.
    """
    cc = await resolve_cc_emails(for_user=for_user)
    prefix = f"[{requisition_ref}] " if requisition_ref else ""
    salutation = _format_supplier_salutation(supplier_name, company_name, contact_person)
    cc_box = _format_recipient_cc_box(to, supplier_name, company_name, contact_person) if cc else ""
    footer = _email_footer()

    html = f"""
    {cc_box}
    <h2>Congratulations! Your Quotation Has Been Accepted</h2>
    <p>{salutation}</p>
    <p>We are pleased to inform you that your quotation for
    <strong>{requisition_title}</strong> has been accepted.</p>
    <p>You will shortly receive an official <strong>Work Order / Purchase Order</strong>
    with the full details of the items to be supplied.</p>
    <p>Please be prepared to proceed with delivery upon receiving the Work Order.</p>
    {footer}
    """
    return _apply_cc({
        "from": f"Wener Supplier Management <{settings.mail_from}>",
        "to": [to],
        "subject": f"{prefix}Award Notification: {requisition_title}",
        "html": html,
    }, cc)


async def build_cancellation_notification(
    to: str,
    supplier_name: str,
    requisition_title: str,
    company_name: str | None = None,
    contact_person: str | None = None,
    requisition_ref: str = "",
    for_user=None,
) -> dict:
    cc = await resolve_cc_emails(for_user=for_user)
    prefix = f"[{requisition_ref}] " if requisition_ref else ""
    salutation = _format_supplier_salutation(supplier_name, company_name, contact_person)
    cc_box = _format_recipient_cc_box(to, supplier_name, company_name, contact_person) if cc else ""
    footer = _email_footer()

    html = f"""
    {cc_box}
    <h2>Update: Quotation Request Cancelled</h2>
    <p>{salutation}</p>
    <p>This is to inform you that the Request for Quotation (RFQ) for <strong>{requisition_title}</strong> has been cancelled by our management team.</p>
    <p>If you were preparing a quotation for this request, please do not submit it, as the submission link has been deactivated.</p>
    <p>We apologize for any inconvenience this may cause and look forward to working with you on future opportunities.</p>
    {footer}
    """
    return _apply_cc({
        "from": f"Wener Supplier Management <{settings.mail_from}>",
        "to": [to],
        "subject": f"{prefix}Update: RFQ Cancelled - {requisition_title}",
        "html": html,
    }, cc)


# ──────────────────────────────────────────────────────────────────────────────
# Resend Health & Quota Checker
# ──────────────────────────────────────────────────────────────────────────────

async def get_resend_health_data() -> dict:
    """
    Query the Resend API dynamically to compute live quota usage and health metrics.
    Free tier limits: 100 emails/day, 3,000 emails/month.
    """
    import httpx
    from datetime import datetime, timezone

    MONTHLY_LIMIT = 3000
    DAILY_LIMIT = 100

    api_key = settings.resend_api_key
    if not api_key or api_key == "re_xxxxxxxxx":
        return {
            "status": "unconfigured",
            "error": "Resend API key is not configured.",
            "monthly_limit": MONTHLY_LIMIT,
            "daily_limit": DAILY_LIMIT,
            "monthly_used": 0,
            "monthly_remaining": MONTHLY_LIMIT,
            "daily_used": 0,
            "daily_remaining": DAILY_LIMIT,
            "monthly_pct": 0,
            "daily_pct": 0,
            "recent_emails": [],
            "domains": [],
            "rate_limit": None,
            "checked_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        }

    headers = {
        "Authorization": f"Bearer {api_key}",
        "User-Agent": "wes-vendor-portal",
    }

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            emails_resp, domains_resp = await asyncio.gather(
                client.get("https://api.resend.com/emails", headers=headers),
                client.get("https://api.resend.com/domains", headers=headers),
                return_exceptions=True,
            )

        if isinstance(emails_resp, Exception):
            raise emails_resp
        if emails_resp.status_code != 200:
            return {
                "status": "error",
                "error": f"Resend API error ({emails_resp.status_code}): {emails_resp.text}",
                "monthly_limit": MONTHLY_LIMIT,
                "daily_limit": DAILY_LIMIT,
                "monthly_used": 0,
                "monthly_remaining": MONTHLY_LIMIT,
                "daily_used": 0,
                "daily_remaining": DAILY_LIMIT,
            "monthly_pct": 0,
            "daily_pct": 0,
                "recent_emails": [],
                "domains": [],
                "rate_limit": None,
                "checked_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
            }

        emails_data = emails_resp.json().get("data", [])
        domains_data = []
        if not isinstance(domains_resp, Exception) and domains_resp.status_code == 200:
            domains_data = domains_resp.json().get("data", [])

        now = datetime.now(timezone.utc)
        current_month_str = now.strftime("%Y-%m")
        today_str = now.strftime("%Y-%m-%d")

        monthly_used = 0
        daily_used = 0

        for e in emails_data:
            created_at = e.get("created_at", "")
            if created_at.startswith(current_month_str):
                monthly_used += 1
            if created_at.startswith(today_str):
                daily_used += 1

        monthly_remaining = max(0, MONTHLY_LIMIT - monthly_used)
        daily_remaining = max(0, DAILY_LIMIT - daily_used)

        rate_limit = {
            "limit": emails_resp.headers.get("ratelimit-limit"),
            "remaining": emails_resp.headers.get("ratelimit-remaining"),
            "reset": emails_resp.headers.get("ratelimit-reset"),
        }

        return {
            "status": "healthy",
            "error": None,
            "monthly_limit": MONTHLY_LIMIT,
            "daily_limit": DAILY_LIMIT,
            "monthly_used": monthly_used,
            "monthly_remaining": monthly_remaining,
            "monthly_pct": round((monthly_used / MONTHLY_LIMIT) * 100, 2),
            "daily_used": daily_used,
            "daily_remaining": daily_remaining,
            "daily_pct": round((daily_used / DAILY_LIMIT) * 100, 2),
            "recent_emails": emails_data[:20],
            "domains": domains_data,
            "rate_limit": rate_limit,
            "checked_at": now.strftime("%Y-%m-%d %H:%M:%S UTC"),
        }
    except Exception as exc:
        logger.exception("Failed to fetch Resend health: %s", exc)
        return {
            "status": "error",
            "error": str(exc),
            "monthly_limit": MONTHLY_LIMIT,
            "daily_limit": DAILY_LIMIT,
            "monthly_used": 0,
            "monthly_remaining": MONTHLY_LIMIT,
            "daily_used": 0,
            "daily_remaining": DAILY_LIMIT,
            "monthly_pct": 0,
            "daily_pct": 0,
            "recent_emails": [],
            "domains": [],
            "rate_limit": None,
            "checked_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        }
