"""Unified company letterhead catalog, resolver, and upload normalizer.

Built-in official pads live in `static/letterheads/*.png` (normalized to exact
A4 210mm x 297mm @ 200 DPI so deployments never depend on runtime PDF tools or
ephemeral upload volumes). Custom slots 1-4 remain fully supported via
`system_settings` and `uploads/letterheads/`.
"""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import tempfile
from io import BytesIO
from pathlib import Path
from typing import Any

from PIL import Image
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.settings.models import SystemSettings

logger = logging.getLogger(__name__)

DEFAULT_LETTERHEAD_KEY = "wener_trading"
CUSTOM_SLOTS: tuple[str, ...] = ("1", "2", "3", "4")
A4_W, A4_H = 1654, 2339  # 210mm x 297mm at 200 DPI

# Project root: .../wes-vendor/app/settings/letterheads.py -> parents[2]
_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_STATIC_LETTERHEADS_DIR = _PROJECT_ROOT / "static" / "letterheads"

# Safe printable margins measured directly from the normalized A4 PNG pads.
BUILTIN_LETTERHEADS: tuple[dict[str, Any], ...] = (
    {
        "key": "wener_trading",
        "name": "Wener Trading Co.",
        "subtitle": "Distributor & Supplier (Default)",
        "url": "/static/letterheads/wener_trading.png",
        "top_mm": 40.0,
        "bottom_mm": 33.0,
    },
    {
        "key": "wener_group",
        "name": "Wener Group",
        "subtitle": "Corporate Group Pad",
        "url": "/static/letterheads/wener_group.png",
        "top_mm": 33.0,
        "bottom_mm": 33.0,
    },
    {
        "key": "temco",
        "name": "TEMCO",
        "subtitle": "TMT Engineering & Manufacturing Co. Ltd.",
        "url": "/static/letterheads/temco.png",
        "top_mm": 40.0,
        "bottom_mm": 17.0,
    },
    {
        "key": "gemco",
        "name": "GEMCO",
        "subtitle": "Global Electro Manufacturing Co.",
        "url": "/static/letterheads/gemco.png",
        "top_mm": 40.0,
        "bottom_mm": 17.0,
    },
    {
        "key": "global_cable",
        "name": "Global Cable Industries (EN)",
        "subtitle": "English Letterhead",
        "url": "/static/letterheads/global_cable.png",
        "top_mm": 42.0,
        "bottom_mm": 24.0,
    },
    {
        "key": "global_cable_bn",
        "name": "Global Cable Industries (BN)",
        "subtitle": "Bangla Letterhead",
        "url": "/static/letterheads/global_cable_bn.png",
        "top_mm": 42.0,
        "bottom_mm": 24.0,
    },
    {
        "key": "wener_electric_mart",
        "name": "Wener Electric Mart",
        "subtitle": "Electrical Goods Supplier & Dealer",
        "url": "/static/letterheads/wener_electric_mart.png",
        "top_mm": 38.0,
        "bottom_mm": 33.0,
    },
    {
        "key": "wener_electric_co",
        "name": "Wener Electric Co.",
        "subtitle": "Retail Store by Wener Group",
        "url": "/static/letterheads/wener_electric_co.png",
        "top_mm": 34.0,
        "bottom_mm": 16.0,
    },
    {
        "key": "reliance",
        "name": "Reliance Electric & Electronics",
        "subtitle": "A Retail Store by Wener Group",
        "url": "/static/letterheads/reliance.png",
        "top_mm": 42.0,
        "bottom_mm": 16.0,
    },
    {
        "key": "megavision",
        "name": "Megavision Properties",
        "subtitle": "Properties Letterhead (A4)",
        "url": "/static/letterheads/megavision.png",
        "top_mm": 43.0,
        "bottom_mm": 48.0,
    },
)

BUILTIN_BY_KEY: dict[str, dict[str, Any]] = {item["key"]: item for item in BUILTIN_LETTERHEADS}
VALID_LETTERHEAD_KEYS: set[str] = set(BUILTIN_BY_KEY.keys()) | set(CUSTOM_SLOTS)


def _safe_setting_str(row: Any) -> str | None:
    """Safely extract string value from a SystemSettings row (ignores AsyncMock artifacts)."""
    if row is None:
        return None
    val = getattr(row, "value", None)
    return val.strip() if isinstance(val, str) and val.strip() else None


async def get_all_letterheads(db: AsyncSession) -> dict[str, dict[str, Any]]:
    """Return all available letterheads (built-in official pads + uploaded custom slots)."""
    catalog: dict[str, dict[str, Any]] = {}

    for item in BUILTIN_LETTERHEADS:
        custom_name = None
        if db is not None:
            name_row = await db.get(SystemSettings, f"letterhead_{item['key']}_name")
            custom_name = _safe_setting_str(name_row)
        catalog[item["key"]] = {
            **item,
            "name": custom_name or item["name"],
            "is_builtin": True,
        }

    for slot in CUSTOM_SLOTS:
        url_val = None
        custom_name = None
        if db is not None:
            url_row = await db.get(SystemSettings, f"letterhead_{slot}")
            url_val = _safe_setting_str(url_row)
            name_row = await db.get(SystemSettings, f"letterhead_{slot}_name")
            custom_name = _safe_setting_str(name_row)
        if url_val:
            catalog[slot] = {
                "key": slot,
                "name": custom_name or f"Custom Letterhead {slot}",
                "subtitle": f"Uploaded Slot {slot}",
                "url": url_val,
                "top_mm": 38.0,
                "bottom_mm": 28.0,
                "is_builtin": False,
            }

    return catalog


async def get_letterhead_choices(db: AsyncSession) -> dict[str, str]:
    """Return ordered {key: display_name} mapping for <select> dropdowns."""
    catalog = await get_all_letterheads(db)
    return {k: v["name"] for k, v in catalog.items()}


async def get_active_letterhead_key(db: AsyncSession) -> str:
    """Return the active default letterhead key (falls back to Wener Trading Co.)."""
    if db is not None:
        active_row = await db.get(SystemSettings, "active_letterhead")
        active_val = _safe_setting_str(active_row)
        if active_val:
            if active_val in BUILTIN_BY_KEY:
                return active_val
            if active_val in CUSTOM_SLOTS:
                lh_row = await db.get(SystemSettings, f"letterhead_{active_val}")
                if _safe_setting_str(lh_row):
                    return active_val
    return DEFAULT_LETTERHEAD_KEY


async def resolve_letterhead(
    db: AsyncSession,
    slot: str | None = None,
) -> tuple[str | None, str | None, float, float]:
    """Resolve a letterhead slot (falling back to active default) to (key, url, top_mm, bottom_mm)."""
    catalog = await get_all_letterheads(db)
    clean_slot = slot.strip() if isinstance(slot, str) else ""

    # Explicit opt-out for printing onto physical pre-printed company pads
    if clean_slot.lower() in ("none", "plain"):
        return "none", None, 18.0, 18.0

    if clean_slot and clean_slot in catalog:
        entry = catalog[clean_slot]
        return entry["key"], entry["url"], float(entry["top_mm"]), float(entry["bottom_mm"])

    active_key = await get_active_letterhead_key(db)
    if active_key in catalog:
        entry = catalog[active_key]
        return entry["key"], entry["url"], float(entry["top_mm"]), float(entry["bottom_mm"])

    return None, None, 20.0, 20.0


async def get_letterhead_display_name(db: AsyncSession, slot: str | None = None) -> str:
    """Return a clean human-readable name for a letterhead slot."""
    resolved_key, _, _, _ = await resolve_letterhead(db, slot)
    if not resolved_key:
        return "Plain A4 (No Letterhead)"
    catalog = await get_all_letterheads(db)
    entry = catalog.get(resolved_key)
    return entry["name"] if entry else resolved_key


def resolve_letterhead_local_uri(url: str | None) -> str | None:
    """Convert `/static/...` or `/uploads/...` URLs into local `file://` URIs for WeasyPrint.

    Avoids HTTP loopback deadlocks inside single-worker or containerized deployments.
    """
    if not url or not isinstance(url, str):
        return None

    clean = url.strip()
    if clean.startswith("file://"):
        return clean

    # Check built-in /static/ assets first (strict containment guard)
    static_root = (_PROJECT_ROOT / "static").resolve()
    if clean.startswith("/static/"):
        rel = clean.removeprefix("/static/").lstrip("/")
        candidate = (static_root / rel).resolve()
        if candidate.is_relative_to(static_root) and candidate.is_file():
            return candidate.as_uri()
        return None

    settings = get_settings()
    if "/static/" in clean and (
        clean.startswith("http://localhost")
        or clean.startswith("http://127.0.0.1")
        or (settings.app_url and clean.startswith(settings.app_url.rstrip("/")))
    ):
        rel = clean.split("/static/", 1)[1].lstrip("/")
        candidate = (static_root / rel).resolve()
        if candidate.is_relative_to(static_root) and candidate.is_file():
            return candidate.as_uri()

    # Check /uploads/ directory (strict containment guard)
    if "uploads/" in clean or clean.startswith("/uploads/"):
        rel = clean
        if settings.app_url:
            rel = rel.replace(settings.app_url.rstrip("/"), "")
        rel = rel.replace("http://localhost:8000", "").replace("http://127.0.0.1:8000", "")
        if "/uploads/" in rel:
            rel = rel.split("/uploads/", 1)[1]
        rel = rel.removeprefix("uploads/").lstrip("/")
        upload_root = Path(settings.upload_dir).resolve()
        local_path = (upload_root / rel).resolve()
        if local_path.is_relative_to(upload_root) and local_path.is_file():
            return local_path.as_uri()
        # Fallback if a relative URL was saved without leading slash
        if not clean.startswith("http"):
            return None

    if clean.startswith("http://") or clean.startswith("https://"):
        return clean

    return None


def _normalize_image_to_a4(im: Image.Image) -> Image.Image:
    """Normalize any portrait pad image to crisp A4 (1654x2339) without distorting logos."""
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        rgba = im.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.split()[-1])
        im = bg
    else:
        im = im.convert("RGB")

    w, h = im.size
    if w <= 0 or h <= 0:
        raise ValueError("Invalid image dimensions")

    if abs((w / h) - (A4_W / A4_H)) < 0.02:
        return im.resize((A4_W, A4_H), Image.Resampling.LANCZOS)

    scaled_h = round(h * (A4_W / w))
    if scaled_h >= A4_H:
        canvas = Image.new("RGB", (A4_W, A4_H), (255, 255, 255))
        im_r = im.resize((round(w * (A4_H / h)), A4_H), Image.Resampling.LANCZOS)
        canvas.paste(im_r, ((A4_W - im_r.width) // 2, 0))
        return canvas

    im_s = im.resize((A4_W, scaled_h), Image.Resampling.LANCZOS)
    extra = A4_H - scaled_h
    non_white = [
        any(min(r, g, b) < 245 for r, g, b in (im_s.getpixel((x, y)) for x in range(0, A4_W, 4)))
        for y in range(scaled_h)
    ]

    hdr_ink = [y for y in range(int(scaled_h * 0.17)) if non_white[y]]
    hdr_end = max(hdr_ink) if hdr_ink else int(scaled_h * 0.13)
    top_gap = next(
        (
            y + 3
            for y in range(hdr_end + 4, int(scaled_h * 0.25))
            if all(not non_white[yy] for yy in range(y, min(scaled_h, y + 6)))
        ),
        None,
    )

    ftr_ink = [y for y in range(int(scaled_h * 0.86), scaled_h) if non_white[y]]
    ftr_start = min(ftr_ink) if ftr_ink else int(scaled_h * 0.90)
    bot_gap = next(
        (
            y - 3
            for y in range(ftr_start - 4, int(scaled_h * 0.60), -1)
            if all(not non_white[yy] for yy in range(max(0, y - 6), y))
        ),
        None,
    )

    if top_gap and bot_gap and top_gap < bot_gap:
        add_top = extra // 2
        add_bot = extra - add_top
        canvas = Image.new("RGB", (A4_W, A4_H), (255, 255, 255))
        canvas.paste(im_s.crop((0, 0, A4_W, top_gap)), (0, 0))
        canvas.paste(im_s.crop((0, top_gap, A4_W, bot_gap)), (0, top_gap + add_top))
        canvas.paste(im_s.crop((0, bot_gap, A4_W, scaled_h)), (0, bot_gap + add_top + add_bot))
        return canvas

    canvas = Image.new("RGB", (A4_W, A4_H), (255, 255, 255))
    canvas.paste(im_s, (0, extra // 2))
    return canvas


def convert_uploaded_letterhead(
    contents: bytes,
    filename: str | None,
    content_type: str | None,
) -> tuple[bytes, str, str]:
    """Validate and convert an uploaded letterhead (PDF or image) into a print-ready A4 PNG.

    Raises ValueError with a clear message if the file cannot be converted.
    """
    if not contents:
        raise ValueError("Uploaded file is empty.")

    ext = Path(filename or "").suffix.lower()
    is_pdf = ext == ".pdf" or (content_type or "").lower() == "application/pdf" or contents[:4] == b"%PDF"

    if is_pdf:
        pdftoppm = shutil.which("pdftoppm")
        if not pdftoppm:
            raise ValueError(
                "PDF conversion tool (pdftoppm) is not available on this server. "
                "Please upload a PNG or JPG image of your letterhead."
            )
        with tempfile.TemporaryDirectory() as tmpdir:
            pdf_path = os.path.join(tmpdir, "pad.pdf")
            out_stem = os.path.join(tmpdir, "pad")
            with open(pdf_path, "wb") as f:
                f.write(contents)
            proc = subprocess.run(
                [pdftoppm, "-png", "-r", "200", "-singlefile", pdf_path, out_stem],
                capture_output=True,
                timeout=20,
            )
            png_path = f"{out_stem}.png"
            if proc.returncode != 0 or not os.path.exists(png_path):
                raise ValueError("Could not render page 1 of the uploaded PDF letterhead.")
            with Image.open(png_path) as im:
                normalized = _normalize_image_to_a4(im)
    else:
        try:
            with Image.open(BytesIO(contents)) as im:
                normalized = _normalize_image_to_a4(im)
        except Exception as exc:
            raise ValueError("Uploaded file is not a valid image (PNG, JPG, WebP) or PDF.") from exc

    buf = BytesIO()
    normalized.save(buf, format="PNG", optimize=True)
    return buf.getvalue(), "png", "image/png"
