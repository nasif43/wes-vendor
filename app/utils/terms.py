"""Canonical supplier Terms & Conditions included on all supplier-facing PDFs, pages, and emails."""

import html

SUPPLIER_STANDARD_TERMS: tuple[str, ...] = (
    "*The sample must be developed before going into BULK Production.",
    "**The supplier must obtain approval for the pre-production sample for manufacturing bulk production.",
    "*If, in any reason, the goods do not match the existing product quality, the whole P.O will be cancelled.",
)


def supplier_terms_list_items_html() -> str:
    """Return <li> HTML items for PDF/email unordered lists."""
    return "".join(f"<li>{html.escape(line)}</li>" for line in SUPPLIER_STANDARD_TERMS)


def supplier_terms_pdf_box_html(title: str = "Terms &amp; Conditions") -> str:
    """Return a clean print-safe Terms & Conditions card for WeasyPrint PDFs."""
    items = "".join(
        f"<div style='margin:2px 0;'>{html.escape(line)}</div>"
        for line in SUPPLIER_STANDARD_TERMS
    )
    return (
        "<div style='margin-top:14px;padding:10px 12px;background:#f8fafc;"
        "border:1px solid #cbd5e1;border-radius:4px;page-break-inside:avoid;'>"
        f"<div style='font-size:8.5pt;font-weight:700;text-transform:uppercase;"
        f"letter-spacing:0.05em;color:#0f172a;margin-bottom:5px;border-bottom:1px solid #e2e8f0;padding-bottom:3px;'>{title}</div>"
        f"<div style='font-size:8.5pt;color:#1e293b;line-height:1.55;'>{items}</div>"
        "</div>"
    )


def supplier_terms_email_html(title: str = "Terms &amp; Conditions") -> str:
    """Return a clean Terms & Conditions block for supplier-facing HTML emails."""
    items = "".join(
        f"<p style='margin:3px 0;font-size:12.5px;color:#1e293b;line-height:1.5;'>{html.escape(line)}</p>"
        for line in SUPPLIER_STANDARD_TERMS
    )
    return (
        "<div style='margin:18px 0;padding:12px 14px;background:#f8fafc;"
        "border:1px solid #cbd5e1;border-radius:6px;'>"
        f"<div style='font-size:11px;font-weight:700;text-transform:uppercase;"
        f"letter-spacing:0.5px;color:#0f172a;margin-bottom:6px;'>{title}</div>"
        f"{items}"
        "</div>"
    )
