"""
Settings routes — management-only page to configure CC email addresses
that are automatically included in all outbound Resend emails.
"""
import logging

from fastapi import APIRouter, Depends, Form, HTTPException, Request, UploadFile, File
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import UserProfile
from app.database import get_db
from app.dependencies import get_current_user
from app.main import templates
from app.settings.models import SystemSettings

logger = logging.getLogger(__name__)
router = APIRouter()


async def require_settings_access(
    user: UserProfile = Depends(get_current_user),
) -> UserProfile:
    if not user.has_settings_access:
        raise HTTPException(
            status_code=403,
            detail="Insufficient permissions to access system settings",
        )
    return user


@router.get("")
async def settings_page(
    request: Request,
    user: UserProfile = Depends(require_settings_access),
    db: AsyncSession = Depends(get_db),
):
    cc_row = await db.get(SystemSettings, SystemSettings.cc_emails_key())
    cc_emails: list[str] = cc_row.get_list() if cc_row else []

    cc_phones_row = await db.get(SystemSettings, SystemSettings.cc_phones_key())
    cc_phones: list[str] = cc_phones_row.get_list() if cc_phones_row else []

    from app.config import get_settings
    cfg = get_settings()
    sms_status = {
        "enabled": bool(cfg.sms_enabled and cfg.sms_username and cfg.sms_password),
        "source": cfg.sms_source or "WENER",
        "test_override": cfg.sms_test_override_number or "",
    }

    from app.settings.letterheads import (
        BUILTIN_LETTERHEADS,
        CUSTOM_SLOTS,
        get_active_letterhead_key,
        get_all_letterheads,
    )

    # Load built-in official company letterheads + custom upload slots (1–4)
    all_lh = await get_all_letterheads(db)
    builtin_letterheads = [all_lh[item["key"]] for item in BUILTIN_LETTERHEADS if item["key"] in all_lh]

    letterheads: dict[str, str | None] = {}
    letterhead_names: dict[str, str] = {}
    for slot in CUSTOM_SLOTS:
        row = await db.get(SystemSettings, f"letterhead_{slot}")
        letterheads[slot] = row.value if row else None
        name_row = await db.get(SystemSettings, f"letterhead_{slot}_name")
        letterhead_names[slot] = name_row.value if name_row else f"Slot {slot}"

    active_slot = await get_active_letterhead_key(db)

    return templates.TemplateResponse(
        request,
        "settings/index.html",
        {
            "user": user,
            "cc_emails": cc_emails,
            "cc_phones": cc_phones,
            "sms_status": sms_status,
            "saved": request.query_params.get("saved"),
            "error": request.query_params.get("error"),
            "sms_test_sent": request.query_params.get("sms_test_sent"),
            "builtin_letterheads": builtin_letterheads,
            "letterheads": letterheads,
            "letterhead_names": letterhead_names,
            "active_slot": active_slot,
        },
    )


@router.post("/cc-emails/add")
async def add_cc_email(
    request: Request,
    email: str = Form(...),
    user: UserProfile = Depends(require_settings_access),
    db: AsyncSession = Depends(get_db),
):
    email = email.strip().lower()
    if not email or "@" not in email:
        return RedirectResponse("/settings?error=invalid_email", status_code=303)

    cc_row = await db.get(SystemSettings, SystemSettings.cc_emails_key())
    if cc_row is None:
        cc_row = SystemSettings(key=SystemSettings.cc_emails_key(), value="[]")
        db.add(cc_row)

    emails = cc_row.get_list()
    if email not in emails:
        emails.append(email)
        cc_row.value = SystemSettings.encode_list(emails)

    await db.commit()
    from app.email.resend import invalidate_cc_cache
    invalidate_cc_cache()
    logger.info("CC email added by %s: %s", user.email, email)
    return RedirectResponse("/settings?saved=1", status_code=303)


@router.post("/cc-emails/remove")
async def remove_cc_email(
    request: Request,
    email: str = Form(...),
    user: UserProfile = Depends(require_settings_access),
    db: AsyncSession = Depends(get_db),
):
    email = email.strip().lower()
    cc_row = await db.get(SystemSettings, SystemSettings.cc_emails_key())
    if cc_row:
        emails = [e for e in cc_row.get_list() if e != email]
        cc_row.value = SystemSettings.encode_list(emails)
        await db.commit()
        from app.email.resend import invalidate_cc_cache
        invalidate_cc_cache()
        logger.info("CC email removed by %s: %s", user.email, email)

    return RedirectResponse("/settings?saved=1", status_code=303)


@router.post("/cc-phones/add")
async def add_cc_phone(
    request: Request,
    phone: str = Form(...),
    user: UserProfile = Depends(require_settings_access),
    db: AsyncSession = Depends(get_db),
):
    from app.sms.rml import invalidate_cc_phones_cache, normalize_bd_phone

    norm = normalize_bd_phone(phone)
    if not norm:
        return RedirectResponse("/settings?error=invalid_phone", status_code=303)

    row = await db.get(SystemSettings, SystemSettings.cc_phones_key())
    if row is None:
        row = SystemSettings(key=SystemSettings.cc_phones_key(), value="[]")
        db.add(row)

    phones = row.get_list()
    if norm not in phones:
        phones.append(norm)
        row.value = SystemSettings.encode_list(phones)

    await db.commit()
    invalidate_cc_phones_cache()
    logger.info("SMS CC phone added by %s: %s", user.email, norm)
    return RedirectResponse("/settings?saved=1", status_code=303)


@router.post("/cc-phones/remove")
async def remove_cc_phone(
    request: Request,
    phone: str = Form(...),
    user: UserProfile = Depends(require_settings_access),
    db: AsyncSession = Depends(get_db),
):
    from app.sms.rml import invalidate_cc_phones_cache

    clean = phone.strip()
    row = await db.get(SystemSettings, SystemSettings.cc_phones_key())
    if row:
        phones = [p for p in row.get_list() if p != clean]
        row.value = SystemSettings.encode_list(phones)
        await db.commit()
        invalidate_cc_phones_cache()
        logger.info("SMS CC phone removed by %s: %s", user.email, clean)

    return RedirectResponse("/settings?saved=1", status_code=303)


@router.post("/sms/test")
async def send_test_sms(
    request: Request,
    phone: str = Form(...),
    user: UserProfile = Depends(require_settings_access),
):
    from app.sms.rml import normalize_bd_phone, send_sms

    norm = normalize_bd_phone(phone)
    if not norm:
        return RedirectResponse("/settings?error=invalid_phone", status_code=303)

    base_url = str(request.base_url).rstrip("/")
    msg = (
        "Wener Trading Co. [TEST]\n"
        f"SMS gateway verified by {user.full_name}.\n"
        f"Portal: {base_url}/settings\n"
        "- Wener Supplier Portal"
    )
    res = await send_sms(norm, msg)
    if res.get("ok"):
        return RedirectResponse("/settings?sms_test_sent=1", status_code=303)
    return RedirectResponse("/settings?error=sms_test_failed", status_code=303)


@router.post("/letterhead/upload")
async def upload_letterhead(
    request: Request,
    letterhead_image: UploadFile = File(...),
    slot: str = Form(...),
    user: UserProfile = Depends(require_settings_access),
    db: AsyncSession = Depends(get_db),
):
    from urllib.parse import quote_plus
    import uuid
    from app.settings.letterheads import CUSTOM_SLOTS, convert_uploaded_letterhead
    from app.storage import BUCKET_NAME, upload_file

    if slot not in CUSTOM_SLOTS:
        return RedirectResponse("/settings?error=invalid_slot", status_code=303)

    contents = await letterhead_image.read()
    try:
        normalized_bytes, ext, content_type = convert_uploaded_letterhead(
            contents,
            letterhead_image.filename,
            letterhead_image.content_type,
        )
    except ValueError as exc:
        return RedirectResponse(f"/settings?error={quote_plus(str(exc))}", status_code=303)

    remote_path = f"letterheads/{uuid.uuid4()}.{ext}"
    url = await upload_file(BUCKET_NAME, remote_path, normalized_bytes, content_type)

    if url:
        key = f"letterhead_{slot}"
        row = await db.get(SystemSettings, key)
        if not row:
            row = SystemSettings(key=key, value=url)
            db.add(row)
        else:
            row.value = url
        await db.commit()
        return RedirectResponse("/settings?saved=1", status_code=303)

    return RedirectResponse("/settings?error=upload_failed", status_code=303)


@router.post("/letterhead/clear")
async def clear_letterhead(
    slot: str = Form(...),
    user: UserProfile = Depends(require_settings_access),
    db: AsyncSession = Depends(get_db),
):
    from app.settings.letterheads import CUSTOM_SLOTS, DEFAULT_LETTERHEAD_KEY

    if slot not in CUSTOM_SLOTS:
        return RedirectResponse("/settings?error=invalid_slot", status_code=303)

    row = await db.get(SystemSettings, f"letterhead_{slot}")
    if row:
        await db.delete(row)

    active_row = await db.get(SystemSettings, "active_letterhead")
    if active_row and active_row.value == slot:
        active_row.value = DEFAULT_LETTERHEAD_KEY

    await db.commit()
    return RedirectResponse("/settings?saved=1", status_code=303)


@router.post("/letterhead/activate")
async def activate_letterhead(
    request: Request,
    slot: str = Form(...),
    user: UserProfile = Depends(require_settings_access),
    db: AsyncSession = Depends(get_db),
):
    from app.settings.letterheads import BUILTIN_BY_KEY, CUSTOM_SLOTS, VALID_LETTERHEAD_KEYS

    if slot not in VALID_LETTERHEAD_KEYS:
        return RedirectResponse("/settings?error=invalid_slot", status_code=303)
    if slot in CUSTOM_SLOTS:
        existing = await db.get(SystemSettings, f"letterhead_{slot}")
        if not existing or not existing.value:
            return RedirectResponse("/settings?error=Upload+a+letterhead+before+activating+this+slot", status_code=303)
    elif slot not in BUILTIN_BY_KEY:
        return RedirectResponse("/settings?error=invalid_slot", status_code=303)

    key = "active_letterhead"
    row = await db.get(SystemSettings, key)
    if not row:
        row = SystemSettings(key=key, value=slot)
        db.add(row)
    else:
        row.value = slot
    await db.commit()
    return RedirectResponse("/settings?saved=1", status_code=303)


@router.post("/letterhead/rename")
async def rename_letterhead(
    request: Request,
    slot: str = Form(...),
    name: str = Form(...),
    user: UserProfile = Depends(require_settings_access),
    db: AsyncSession = Depends(get_db),
):
    from app.settings.letterheads import VALID_LETTERHEAD_KEYS

    if slot not in VALID_LETTERHEAD_KEYS:
        return RedirectResponse("/settings?error=invalid_slot", status_code=303)

    key = f"letterhead_{slot}_name"
    row = await db.get(SystemSettings, key)
    if not row:
        row = SystemSettings(key=key, value=name.strip())
        db.add(row)
    else:
        row.value = name.strip()
    await db.commit()
    return RedirectResponse("/settings?saved=1", status_code=303)
