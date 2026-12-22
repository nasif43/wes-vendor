"""
Work order business logic:
- PDF generation using WeasyPrint + active letterhead
- Email dispatch to winning supplier + management CC
- Supplier rating creation after invoice finalization
"""
import logging
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession
from app.utils.number_formatting import (
    amount_to_words_bangla,
    format_indian_number,
    format_quantity,
)

logger = logging.getLogger(__name__)


async def generate_work_order_pdf(
    work_order,
    letterhead_url: str | None,
    *,
    top_mm: float = 40.0,
    bottom_mm: float = 33.0,
) -> bytes | None:
    """Render work order HTML template to PDF bytes via WeasyPrint on a full-bleed A4 letterhead."""
    try:
        import html as _html
        from weasyprint import HTML
        from zoneinfo import ZoneInfo
        from datetime import timezone as _tz
        from app.settings.letterheads import resolve_letterhead_local_uri

        req = work_order.requisition
        vendor = work_order.vendor

        # Try to get items from quotation form_data (with fallback to requisition_vendor)
        quotation = getattr(work_order, '_quotation_data', None)
        if not quotation and work_order.requisition_vendor:
            rv = work_order.requisition_vendor
            if rv.quotation and rv.quotation.form_data:
                quotation = rv.quotation.form_data

        # Dates
        issued_date = "N/A"
        if work_order.issued_at:
            try:
                dt_bst = work_order.issued_at.astimezone(ZoneInfo("Asia/Dhaka")) if work_order.issued_at.tzinfo else work_order.issued_at.replace(tzinfo=_tz.utc).astimezone(ZoneInfo("Asia/Dhaka"))
                issued_date = dt_bst.strftime("%B %d, %Y")
            except Exception:
                issued_date = work_order.issued_at.strftime("%B %d, %Y")

        quotation_date_str = ""
        if work_order.requisition_vendor and work_order.requisition_vendor.quotation:
            q = work_order.requisition_vendor.quotation
            if q.submitted_at:
                try:
                    q_bst = q.submitted_at.astimezone(ZoneInfo("Asia/Dhaka")) if q.submitted_at.tzinfo else q.submitted_at.replace(tzinfo=_tz.utc).astimezone(ZoneInfo("Asia/Dhaka"))
                    quotation_date_str = q_bst.strftime("%B %d, %Y")
                except Exception:
                    quotation_date_str = q.submitted_at.strftime("%B %d, %Y")

        # Reference code: WO-{req.id[:8].upper()}
        ref_code = (
            work_order.reference_code
            if hasattr(work_order, "reference_code")
            else (f"WO-{req.id[:8].upper()}" if req and req.id else f"WO-{work_order.id[:8].upper()}")
        )

        # Build items table
        rows_html = ""
        grand_total = 0.0
        if quotation and isinstance(quotation, dict) and quotation.get("items"):
            for idx, item in enumerate(quotation["items"], 1):
                qty = item.get("qty", 0)
                price = item.get("price", 0)
                try:
                    total = float(qty) * float(price)
                except Exception:
                    total = 0.0
                grand_total += total
                unit = item.get("unit") or (req.unit if req else "") or ""
                qty_display = format_quantity(qty)
                if unit:
                    qty_display = f"{qty_display} {unit}"
                price_display = format_indian_number(price)
                total_display = format_indian_number(total)
                rows_html += (
                    f"<tr>"
                    f"<td style='border:1px solid #334155;padding:6px 7px;text-align:center;font-weight:600;'>{idx}</td>"
                    f"<td style='border:1px solid #334155;padding:6px 7px;'><b>{_html.escape(str(item.get('name','') or ''))}</b></td>"
                    f"<td style='border:1px solid #334155;padding:6px 7px;font-size:10px;color:#334155;'>{_html.escape(str(item.get('description','') or ''))}</td>"
                    f"<td style='border:1px solid #334155;padding:6px 7px;text-align:center;font-weight:600;white-space:nowrap;'>{_html.escape(str(qty_display))}</td>"
                    f"<td style='border:1px solid #334155;padding:6px 7px;text-align:right;font-family:monospace;white-space:nowrap;'>{price_display}</td>"
                    f"<td style='border:1px solid #334155;padding:6px 7px;text-align:right;font-family:monospace;font-weight:600;white-space:nowrap;'>{total_display}</td>"
                    f"</tr>"
                )

        if not rows_html:
            # Fallback for old/empty quotation data
            raw_price = (quotation or {}).get("price", 0.0) if isinstance(quotation, dict) else 0.0
            try:
                grand_total = float(raw_price)
            except Exception:
                grand_total = 0.0
            rows_html = (
                f"<tr>"
                f"<td style='border:1px solid #334155;padding:8px;text-align:center;'>1</td>"
                f"<td style='border:1px solid #334155;padding:8px;'><b>{req.title if req else 'Procurement Scope'}</b></td>"
                f"<td style='border:1px solid #334155;padding:8px;font-size:11px;color:#555;'>As per submitted quotation</td>"
                f"<td style='border:1px solid #334155;padding:8px;text-align:center;'>1</td>"
                f"<td style='border:1px solid #334155;padding:8px;text-align:right;font-family:monospace;'>{format_indian_number(grand_total)}</td>"
                f"<td style='border:1px solid #334155;padding:8px;text-align:right;font-family:monospace;font-weight:600;'>{format_indian_number(grand_total)}</td>"
                f"</tr>"
            )

        # Dynamic Terms & Conditions from Quotation + Mandatory Standard Terms
        from app.utils.terms import SUPPLIER_STANDARD_TERMS
        terms_items = []
        if isinstance(quotation, dict):
            delivery_days = quotation.get("delivery_days")
            payment_terms = quotation.get("payment_terms")
            warranty = quotation.get("warranty")
            notes = quotation.get("notes") or getattr(work_order, 'notes', None)

            if delivery_days:
                terms_items.append(f"<li><b>Delivery Timeline:</b> Delivery within next <b>{_html.escape(str(delivery_days))} days</b> from PO issuance date.</li>")
            if payment_terms:
                terms_items.append(f"<li><b>Payment Terms:</b> {_html.escape(str(payment_terms))}</li>")
            if warranty:
                terms_items.append(f"<li><b>Warranty / Support:</b> {_html.escape(str(warranty))}</li>")
            if notes:
                terms_items.append(f"<li><b>Special Conditions:</b> {_html.escape(str(notes))}</li>")

        if not terms_items:
            terms_items.append("<li>Terms strictly as per approved quotation specifications.</li>")
        for std_term in SUPPLIER_STANDARD_TERMS:
            terms_items.append(f"<li><b>{_html.escape(std_term)}</b></li>")
        terms_html = "".join(terms_items)

        # Vendor Contact Information
        vendor_name = _html.escape(vendor.company_name if vendor and vendor.company_name else "N/A")
        contact_parts = []
        if vendor and vendor.contact_person:
            contact_parts.append(f"<b>Attn:</b> {_html.escape(vendor.contact_person)}")
        if vendor and vendor.phone:
            contact_parts.append(f"<b>Phone:</b> {_html.escape(vendor.phone)}")
        if vendor and vendor.contact_email:
            contact_parts.append(f"<b>Email:</b> {_html.escape(vendor.contact_email)}")
        contact_line = " &nbsp;|&nbsp; ".join(contact_parts) if contact_parts else "Contact information as per vendor directory."

        # Salutation
        salutation_intro = (
            f"Referring to your quotation submitted on <b>{quotation_date_str}</b>, we are pleased to place this official Purchase Order for supply. "
            if quotation_date_str
            else "We are pleased to place this official Purchase Order for supply. "
        )

        # Draft watermark banner (only on preview/draft work orders)
        is_draft = getattr(work_order, "status", None) == "draft"
        draft_banner = (
            "<div style='background:#fef3c7;border:1px solid #d97706;color:#92400e;"
            "text-align:center;font-size:9px;font-weight:800;letter-spacing:1.2px;"
            "text-transform:uppercase;padding:4px 8px;border-radius:4px;margin-bottom:8px;'>"
            "DRAFT / PREVIEW — NOT ISSUED TO SUPPLIER"
            "</div>"
            if is_draft
            else ""
        )

        actual_bg_url = resolve_letterhead_local_uri(letterhead_url)
        if actual_bg_url:
            page_margin_css = f"{top_mm:.1f}mm 14mm {bottom_mm:.1f}mm 14mm"
            bg_img_html = (
                f"<img class='lh-bg' src='{actual_bg_url}' alt='' "
                f"style='position:fixed;top:-{top_mm:.1f}mm;left:-14mm;width:210mm;height:297mm;z-index:-1;'>"
            )
            table_bg_css = "background: rgba(255,255,255,0.82);"
        else:
            page_margin_css = "18mm 15mm 18mm 15mm"
            bg_img_html = ""
            table_bg_css = "background: #ffffff;"

        html_content = f"""
        <!DOCTYPE html>
        <html>
        <head>
          <meta charset="utf-8">
          <style>
            @page {{
                size: A4 portrait;
                margin: {page_margin_css};
            }}
            body {{
                font-family: 'Noto Sans Bengali', 'SolaimanLipi', 'Helvetica Neue', Helvetica, Arial, sans-serif;
                color: #0f172a;
                line-height: 1.45;
                font-size: 10.5px;
                margin: 0;
                background: transparent;
            }}
            .header-table {{ width: 100%; margin-bottom: 8px; border-collapse: collapse; }}
            .header-table td {{ padding: 0; vertical-align: middle; }}
            .doc-title {{
                text-align: center; font-size: 15px; font-weight: 800; letter-spacing: 1.6px;
                text-transform: uppercase; margin: 6px 0 12px 0; color: #0f172a;
                border-bottom: 1.8px solid #0f172a; padding-bottom: 4px;
            }}
            .recipient-box {{
                margin-bottom: 10px; font-size: 10.5px; line-height: 1.5;
                background: rgba(248,250,252,0.85); border: 1px solid #cbd5e1; border-radius: 5px; padding: 8px 12px;
            }}
            .salutation {{
                margin-bottom: 10px; font-size: 10.5px; color: #1e293b; line-height: 1.5; text-align: justify;
            }}
            table.items {{
                width: 100%; border-collapse: collapse; font-size: 10px; margin-bottom: 12px; {table_bg_css}
            }}
            table.items thead {{ display: table-header-group; }}
            table.items tr {{ page-break-inside: avoid; }}
            table.items th {{
                border: 1px solid #1e293b; background: rgba(241,245,249,0.92); padding: 6px 6px;
                font-weight: 700; font-size: 9.5px; text-align: center; color: #0f172a;
                text-transform: uppercase; letter-spacing: 0.3px;
            }}
            table.items td {{
                border: 1px solid #334155; padding: 6px 7px; vertical-align: top;
            }}
            table.items .totals-row td {{
                border: 1px solid #1e293b; padding: 7px 8px; font-weight: 700;
            }}
            .in-words-row {{
                background: rgba(248,250,252,0.92); font-size: 10px; color: #0f172a; padding: 6px 8px;
                border: 1px solid #1e293b;
            }}
            .terms-card {{
                border: 1px solid #cbd5e1; border-radius: 5px; background: rgba(255,255,255,0.86);
                padding: 9px 13px; margin-top: 10px; margin-bottom: 14px; page-break-inside: avoid;
            }}
            .terms-card-title {{
                font-size: 9.5px; font-weight: 700; color: #0f172a; text-transform: uppercase;
                letter-spacing: 0.5px; margin-bottom: 5px; border-bottom: 1px solid #e2e8f0; padding-bottom: 3px;
            }}
            .terms-list {{
                margin: 0; padding-left: 16px; font-size: 9.5px; color: #1e293b; line-height: 1.5;
            }}
            .signature-row {{
                width: 100%; margin-top: 26px; margin-bottom: 14px; border-collapse: collapse; page-break-inside: avoid;
            }}
            .signature-row td {{
                width: 50%; vertical-align: bottom; font-size: 9.5px; color: #334155;
            }}
            .sig-line {{
                border-top: 1px solid #475569; padding-top: 4px; width: 170px; font-weight: 700; color: #0f172a;
            }}
            .footer-notes {{
                margin-top: 10px; font-size: 9px; color: #334155; border-top: 1px solid #cbd5e1;
                padding-top: 7px; line-height: 1.45; page-break-inside: avoid;
            }}
            .footer-notes b {{ color: #0f172a; }}
          </style>
        </head>
        <body>
            {bg_img_html}
            {draft_banner}
            <!-- Header: Ref & Date -->
            <table class="header-table">
            <tr>
                <td style="text-align:left;font-weight:700;font-size:11px;color:#0f172a;font-family:monospace;">
                    Ref: {_html.escape(ref_code)}
                </td>
                <td style="text-align:right;font-size:10.5px;color:#334155;">
                    Date: <b>{_html.escape(issued_date)}</b>
                </td>
            </tr>
            </table>

            <!-- Document Title -->
            <div class="doc-title">PURCHASE ORDER</div>

            <!-- Recipient Block -->
            <div class="recipient-box">
                <div style="font-size:8.5px;font-weight:700;color:#64748b;text-transform:uppercase;letter-spacing:0.5px;">To Supplier:</div>
                <div style="font-size:12.5px;font-weight:800;color:#0f172a;margin-top:1px;">{vendor_name}</div>
                <div style="color:#334155;font-size:9.8px;margin-top:2px;">
                    {contact_line}
                </div>
            </div>

            <!-- Salutation & Body Intro -->
            <div class="salutation">
                <b>Dear Concern,</b><br>
                {salutation_intro}Please supply the below items strictly as per the specified descriptions, accepted quantities, and agreed terms:
            </div>

            <!-- Items Table -->
            <table class="items">
            <thead>
                <tr>
                    <th style="width:6%;">S/N</th>
                    <th style="width:26%;text-align:left;">Item Name</th>
                    <th style="width:36%;text-align:left;">Specification</th>
                    <th style="width:12%;">Quantity</th>
                    <th style="width:10%;text-align:right;">Rate (Tk)</th>
                    <th style="width:10%;text-align:right;">Total (Tk)</th>
                </tr>
            </thead>
            <tbody>
                {rows_html}
                <tr class="totals-row">
                    <td colspan="5" style="text-align:right;background:rgba(248,250,252,0.92);font-size:10px;letter-spacing:0.4px;">TOTAL PAYABLE (BDT):</td>
                    <td style="text-align:right;font-family:monospace;font-weight:800;background:rgba(248,250,252,0.92);font-size:11px;color:#0f172a;white-space:nowrap;">{format_indian_number(grand_total)}</td>
                </tr>
                <tr>
                    <td colspan="6" class="in-words-row">
                        <b>In Word:</b> {amount_to_words_bangla(grand_total)}
                    </td>
                </tr>
            </tbody>
            </table>

            <!-- Dynamic Terms & Conditions from Quotation -->
            <div class="terms-card">
                <div class="terms-card-title">Agreed Terms &amp; Conditions (as per Quotation)</div>
                <ul class="terms-list">
                    {terms_html}
                </ul>
            </div>

            <!-- Signature Row -->
            <table class="signature-row">
                <tr>
                    <td style="text-align:left;">
                        <div class="sig-line">Authorized Signature</div>
                        <div style="font-size:8.5px;color:#475569;margin-top:2px;">Procurement &amp; Supply Chain</div>
                    </td>
                    <td style="text-align:right;">
                        <div class="sig-line" style="margin-left:auto;text-align:center;">Supplier Acceptance</div>
                        <div style="font-size:8.5px;color:#475569;margin-top:2px;">Signature &amp; Company Seal</div>
                    </td>
                </tr>
            </table>

            <!-- Footer Notes: CC & N.B. -->
            <div class="footer-notes">
                <div style="margin-bottom:3px;">
                    <b>CC TO:</b> 01. Managing Director &amp; CEO &nbsp;|&nbsp; 02. Deputy General Manager &nbsp;|&nbsp; 03. Accounts &amp; Finance &nbsp;|&nbsp; 04. Store/QC Receiving
                </div>
                <div>
                    <b>N.B:</b> The supplier's physical delivery challan and final invoice must explicitly quote this Purchase Order Reference Number (<b>{_html.escape(ref_code)}</b>) to clear goods receipt inspection and release payment.
                </div>
            </div>
        </body>
        </html>
        """

        pdf_bytes = HTML(string=html_content).write_pdf()
        return pdf_bytes

    except Exception as exc:
        logger.exception("generate_work_order_pdf failed: %s", exc)
        return None


async def send_work_order_email(
    work_order,
    pdf_bytes: bytes,
    pdf_url: str | None = None,
) -> bool:
    """Send the work order PDF to the winning supplier + management CC (email + companion SMS)."""
    try:
        from app.email.resend import resolve_cc_emails, _apply_cc, send_batch, settings
        from app.sms.rml import build_work_order_sms, send_sms_batch
        vendor = work_order.vendor
        req = work_order.requisition
        if not vendor:
            return False

        creator = req.creator if (req and hasattr(req, "creator")) else None
        cc = await resolve_cc_emails(for_user=creator)
        supplier_name = vendor.company_name
        req_title = req.title if req else "N/A"
        req_ref = req.reference_code if (req and hasattr(req, "reference_code")) else ""
        wo_ref = work_order.id[:8].upper()

        email_sent = False
        if vendor.contact_email:
            from app.utils.terms import supplier_terms_email_html
            html = f"""
            <h2>Work Order Issued</h2>
            <p>Dear {supplier_name},</p>
            <p>Please find attached the official Work Order / Purchase Order for
            <strong>{req_title}</strong>.</p>
            <p>Kindly proceed with the delivery of the requested items as per the agreed specifications.</p>
            <p>Work Order Reference: <strong>{wo_ref}</strong></p>
            {supplier_terms_email_html()}
            """

            payload = _apply_cc({
                "from": f"Wener Supplier Management <{settings.mail_from}>",
                "to": [vendor.contact_email],
                "subject": f"Work Order: {req_title}",
                "html": html,
                "attachments": [{
                    "filename": f"WorkOrder_{wo_ref}.pdf",
                    "content": list(pdf_bytes),
                }],
            }, cc)

            email_sent = await send_batch([payload])

        # Companion SMS with direct Work Order PDF link
        try:
            resolved_pdf_url = pdf_url
            if not resolved_pdf_url and getattr(work_order, "pdf_url", None):
                base = (settings.app_url or "").rstrip("/")
                raw_url = work_order.pdf_url
                resolved_pdf_url = raw_url if raw_url.startswith("http") else f"{base}{raw_url}"
            sms_payloads = await build_work_order_sms(
                to_phone=vendor.phone,
                supplier_name=supplier_name,
                requisition_title=req_title,
                work_order_ref=wo_ref,
                pdf_url=resolved_pdf_url,
                company_name=vendor.company_name,
                contact_person=vendor.contact_person,
                requisition_ref=req_ref,
                for_user=creator,
            )
            if sms_payloads:
                await send_sms_batch(sms_payloads)
        except Exception as _sms_exc:
            logger.warning("Work order SMS dispatch failed: %s", _sms_exc)

        return email_sent
    except Exception as exc:
        logger.exception("send_work_order_email failed: %s", exc)
        return False


async def create_supplier_rating(
    db: AsyncSession,
    work_order,
    received_items: list,
    rated_by_id: str,
) -> "SupplierRating":
    """Create a SupplierRating record after invoice is finalized.
    
    Args:
        received_items: list of ReceivedItem ORM objects
        rated_by_id: user.id of the QC receiver
    """
    from app.work_orders.models import SupplierRating
    from datetime import datetime, timezone

    # Deduplicate ordered_qty per line item_index so multi-batch partial shipments
    # don't inflate ordered_qty or distort defect_rate_pct.
    ordered_by_item: dict[int, float] = {}
    for ri in received_items:
        idx = getattr(ri, "item_index", 0)
        ordered_val = float(ri.ordered_qty)
        if idx not in ordered_by_item or ordered_val > ordered_by_item[idx]:
            ordered_by_item[idx] = ordered_val
    total_ordered = sum(ordered_by_item.values())
    total_received = sum(float(ri.received_qty) for ri in received_items)
    total_rejected = sum(float(ri.rejected_qty) for ri in received_items)
    defect_rate = (total_rejected / total_ordered * 100.0) if total_ordered > 0 else 0.0

    delivery_days = None
    if work_order.delivery_started_at and work_order.delivery_completed_at:
        delta = work_order.delivery_completed_at - work_order.delivery_started_at
        delivery_days = round(delta.total_seconds() / 86400.0, 2)

    rating = SupplierRating(
        vendor_id=work_order.vendor_id,
        requisition_id=work_order.requisition_id,
        work_order_id=work_order.id,
        rated_by=rated_by_id,
        delivery_days=delivery_days,
        ordered_qty=total_ordered,
        received_qty=total_received,
        rejected_qty=total_rejected,
        defect_rate_pct=round(defect_rate, 2),
    )
    db.add(rating)
    await db.flush()
    return rating
