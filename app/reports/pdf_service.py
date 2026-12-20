import html
import logging
from datetime import UTC

from weasyprint import HTML

from app.utils.number_formatting import format_quantity
from app.utils.terms import supplier_terms_pdf_box_html

logger = logging.getLogger(__name__)


def generate_pdf_from_html(html_content: str) -> bytes | None:
    """Generate a PDF from raw HTML string using WeasyPrint."""
    try:
        pdf_bytes = HTML(string=html_content).write_pdf()
        return pdf_bytes
    except Exception as exc:
        logger.exception("generate_pdf_from_html failed: %s", exc)
        return None


def generate_rfq_pdf(
    requisition,
    supplier_name: str,
    items: list,
    issuer_name: str = "Procurement Department",
    issued_at=None,
) -> bytes | None:
    """Generate clean A4 portrait Request for Quotation (RFQ) PDF."""
    from datetime import datetime as _dt
    from zoneinfo import ZoneInfo

    if issued_at is None:
        issued_at = _dt.now(UTC)

    try:
        dhaka_tz = ZoneInfo("Asia/Dhaka")
        dhaka_time = (
            issued_at.astimezone(dhaka_tz)
            if issued_at.tzinfo
            else issued_at.replace(tzinfo=UTC).astimezone(dhaka_tz)
        )
        date_str = dhaka_time.strftime("%B %d, %Y")
        time_str = dhaka_time.strftime("%I:%M %p")
    except Exception:
        date_str = issued_at.strftime("%B %d, %Y")
        time_str = issued_at.strftime("%I:%M %p")

    req_ref = (
        requisition.reference_code
        if hasattr(requisition, "reference_code")
        else f"REQ-{str(getattr(requisition, 'id', ''))[:8].upper()}"
    )
    req_title = html.escape(getattr(requisition, "title", "") or "")
    req_notes = html.escape(getattr(requisition, "notes", "") or "")
    safe_supplier = html.escape(supplier_name or "")
    safe_issuer = html.escape(issuer_name or "Procurement Department")

    rows_html = ""
    for idx, item in enumerate(items, 1):
        name = html.escape(str(item.get("name", "") or ""))
        desc = html.escape(str(item.get("description", "") or ""))
        qty = item.get("shortlisted_qty", item.get("qty", ""))
        unit = html.escape(str(item.get("unit") or getattr(requisition, "unit", "") or "—"))
        qty_display = format_quantity(qty)
        desc_html = f"<div class='item-desc'>{desc}</div>" if desc else ""
        rows_html += (
            f"<tr>"
            f"<td class='col-idx'>{idx}</td>"
            f"<td class='col-item'><div class='item-name'>{name}</div>{desc_html}</td>"
            f"<td class='col-qty'>{qty_display}</td>"
            f"<td class='col-unit'>{unit}</td>"
            f"</tr>"
        )

    notes_block = (
        f"<div class='notes-box'><div class='notes-label'>General Notes &amp; Delivery Instructions</div>"
        f"<div class='notes-text'>{req_notes.replace(chr(10), '<br>')}</div></div>"
        if req_notes
        else ""
    )

    html_content = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<style>
  @page {{
    size: A4 portrait;
    margin: 14mm 15mm 18mm 15mm;
    @bottom-right {{
      content: "Page " counter(page) " of " counter(pages);
      font-family: 'Helvetica Neue', Arial, sans-serif;
      font-size: 8pt;
      color: #64748b;
    }}
  }}
  body {{
    font-family: 'Noto Sans Bengali', 'SolaimanLipi', 'Helvetica Neue', Arial, sans-serif;
    color: #0f172a;
    font-size: 9.5pt;
    line-height: 1.48;
    margin: 0;
  }}
  .header {{
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    border-bottom: 2px solid #0f172a;
    padding-bottom: 10px;
    margin-bottom: 14px;
  }}
  .company-name {{
    font-size: 16pt;
    font-weight: 800;
    letter-spacing: -0.02em;
    text-transform: uppercase;
    margin: 0;
    color: #0f172a;
  }}
  .company-sub {{
    font-size: 8pt;
    color: #475569;
    margin-top: 2px;
  }}
  .ref-box {{
    text-align: right;
  }}
  .ref-code {{
    display: inline-block;
    border: 1.5px solid #0f172a;
    background: #f8fafc;
    padding: 3px 9px;
    font-family: monospace;
    font-weight: 700;
    font-size: 10pt;
  }}
  .ref-date {{
    font-size: 8pt;
    color: #475569;
    margin-top: 4px;
  }}
  .doc-title {{
    text-align: center;
    margin: 10px 0 14px 0;
  }}
  .doc-title span {{
    font-size: 11.5pt;
    font-weight: 800;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    border-bottom: 1.5px solid #0f172a;
    padding-bottom: 2px;
  }}
  table.meta {{
    width: 100%;
    border-collapse: collapse;
    margin-bottom: 14px;
    font-size: 9pt;
  }}
  table.meta td {{
    padding: 4px 0;
    vertical-align: top;
  }}
  .meta-label {{
    width: 16%;
    color: #475569;
    font-weight: 700;
    text-transform: uppercase;
    font-size: 8pt;
  }}
  .intro {{
    font-size: 9pt;
    color: #334155;
    margin: 0 0 12px 0;
  }}
  table.items {{
    border-collapse: collapse;
    width: 100%;
    font-size: 9pt;
    table-layout: fixed;
  }}
  table.items thead {{
    display: table-header-group;
  }}
  table.items tr {{
    page-break-inside: avoid;
  }}
  table.items th {{
    background: #f1f5f9;
    color: #0f172a;
    border: 1px solid #334155;
    padding: 6px 8px;
    font-size: 8pt;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    text-align: left;
  }}
  table.items td {{
    border: 1px solid #94a3b8;
    padding: 6px 8px;
    vertical-align: top;
    word-wrap: break-word;
  }}
  .col-idx {{ width: 7%; text-align: center; font-family: monospace; color: #475569; }}
  .col-item {{ width: 65%; }}
  .col-qty {{ width: 15%; text-align: right; font-family: monospace; font-weight: 700; }}
  .col-unit {{ width: 13%; text-align: center; color: #334155; }}
  .item-name {{ font-weight: 700; color: #0f172a; }}
  .item-desc {{ font-size: 8.2pt; color: #475569; margin-top: 2px; }}
  .notes-box {{
    margin-top: 14px;
    padding: 8px 10px;
    background: #f8fafc;
    border: 1px solid #cbd5e1;
    border-radius: 4px;
    page-break-inside: avoid;
  }}
  .notes-label {{
    font-size: 7.5pt;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.05em;
    color: #475569;
    margin-bottom: 3px;
  }}
  .notes-text {{ font-size: 8.5pt; color: #1e293b; }}
  .footer {{
    margin-top: 24px;
    font-size: 8pt;
    color: #475569;
    border-top: 1px solid #cbd5e1;
    padding-top: 10px;
    page-break-inside: avoid;
  }}
  .footer strong {{ color: #0f172a; }}
</style>
</head>
<body>
  <div class="header">
    <div>
      <h1 class="company-name">Wener Trading Company</h1>
      <div class="company-sub">TMT Engineering &amp; Manufacturing Co. Ltd. · Procurement &amp; Supply Chain Division</div>
      <div class="company-sub">Mirer Bazar, Pubail, Gazipur · Contact: +88 01700 776 239</div>
    </div>
    <div class="ref-box">
      <div class="ref-code">{req_ref}</div>
      <div class="ref-date">Issued: {date_str}</div>
    </div>
  </div>

  <div class="doc-title"><span>Request for Quotation (RFQ / Tender)</span></div>

  <table class="meta">
    <tr><td class="meta-label">Supplier:</td><td><strong>{safe_supplier}</strong></td></tr>
    <tr><td class="meta-label">Requisition:</td><td><strong>{req_title}</strong></td></tr>
  </table>

  <p class="intro">
    Please provide your competitive quotation for the line items specified below. Submit your quotation via the unique portal link provided in your email or SMS notification.
  </p>

  <table class="items">
    <thead>
      <tr>
        <th class="col-idx" style="text-align:center;">#</th>
        <th class="col-item">Item &amp; Technical Specification</th>
        <th class="col-qty" style="text-align:right;">Qty</th>
        <th class="col-unit" style="text-align:center;">Unit</th>
      </tr>
    </thead>
    <tbody>{rows_html}</tbody>
  </table>

  {notes_block}

  {supplier_terms_pdf_box_html("Terms &amp; Conditions")}

  <div class="footer">
    Issued by: <strong>{safe_issuer}</strong> &nbsp;|&nbsp; Date: <strong>{date_str}</strong> &nbsp;|&nbsp; Time: <strong>{time_str} BST</strong>
    <div style="font-size:7.5pt;color:#64748b;margin-top:3px;">
      Official Request for Quotation generated by Wener Supplier Management Platform.
    </div>
  </div>
</body>
</html>"""
    return generate_pdf_from_html(html_content)
