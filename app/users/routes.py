from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.service import log_action
from app.auth.models import UserProfile, UserRole
from app.database import get_db
from app.dependencies import get_current_user

router = APIRouter()


@router.get("", response_class=HTMLResponse)
async def list_users(
    request: Request,
    user: UserProfile = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    from app.main import templates

    if not user.has_users_access:
        await db.commit()
        return RedirectResponse(url="/?error=Permission+denied", status_code=303)

    result = await db.execute(select(UserProfile).order_by(UserProfile.full_name))
    users_list = result.scalars().all()

    return templates.TemplateResponse(
        request,
        "users/list.html",
        {"user": user, "users_list": users_list},
    )


@router.post("/new")
async def create_user(
    request: Request,
    email: str = Form(...),
    username: str = Form(None),
    password: str = Form(...),
    full_name: str = Form(...),
    role: str = Form("procurement"),
    can_view_quotations: bool = Form(False),
    can_do_qc: bool = Form(False),
    can_view_all_requisitions: bool = Form(False),
    is_management: bool = Form(False),
    can_access_audit: bool = Form(False),
    can_access_users: bool = Form(False),
    can_access_settings: bool = Form(False),
    user: UserProfile = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    from sqlalchemy import func
    if not user.has_users_access:
        await db.commit()
        return RedirectResponse(url="/users?error=Permission+denied", status_code=303)

    clean_email = email.strip().lower()
    clean_username = (username or clean_email.split("@")[0]).strip().lower()
    clean_password = password.strip()
    clean_name = full_name.strip()

    if not clean_email or not clean_name:
        await db.commit()
        return RedirectResponse(url="/users?error=Name+and+Email+are+required", status_code=303)

    if len(clean_password) < 6:
        await db.commit()
        return RedirectResponse(url="/users?error=Password+must+be+at+least+6+characters", status_code=303)

    result_email = await db.execute(
        select(UserProfile).where(func.lower(UserProfile.email) == clean_email)
    )
    if result_email.scalar_one_or_none():
        await db.commit()
        return RedirectResponse(url="/users?error=Email+already+registered", status_code=303)

    result_username = await db.execute(
        select(UserProfile).where(func.lower(UserProfile.username) == clean_username)
    )
    if result_username.scalar_one_or_none():
        await db.commit()
        return RedirectResponse(url="/users?error=Username+already+taken", status_code=303)

    # Resolve role enum
    target_role = UserRole.PROCUREMENT
    for r in UserRole:
        if r.value == role or r.name.lower() == role.lower():
            target_role = r
            break

    # Role defaults
    is_admin = target_role == UserRole.ADMIN
    is_mgmt_role = target_role in (UserRole.MANAGEMENT, UserRole.ADMIN)
    final_is_mgmt = is_management or is_mgmt_role
    # Procurement roles (both Executive and Manager) are strictly blind to prices by default
    final_view_quotes = can_view_quotations or final_is_mgmt or target_role == UserRole.OPERATIONS_MANAGER
    final_view_all = can_view_all_requisitions or final_is_mgmt or target_role in (UserRole.QC_RECEIVER, UserRole.OPERATIONS_MANAGER, UserRole.PROCUREMENT_MANAGER)
    final_do_qc = can_do_qc or final_is_mgmt or target_role in (UserRole.QC_RECEIVER, UserRole.OPERATIONS_MANAGER)
    final_audit = can_access_audit or is_admin
    final_users = can_access_users or is_admin
    final_settings = can_access_settings or is_admin

    new_user = UserProfile(
        email=clean_email,
        username=clean_username,
        full_name=clean_name,
        role=target_role,
        can_view_quotations=final_view_quotes,
        can_do_qc=final_do_qc,
        can_view_all_requisitions=final_view_all,
        is_management=final_is_mgmt,
        can_access_audit=final_audit,
        can_access_users=final_users,
        can_access_settings=final_settings,
        is_active=True,
    )
    new_user.set_password(clean_password)
    db.add(new_user)
    await db.flush()

    await log_action(
        db,
        actor=user,
        action="USER_PROVISIONED",
        entity_type="user_profile",
        entity_id=new_user.id,
        entity_label=new_user.full_name,
        notes=f"User account created by {user.full_name} ({user.email}). Username: @{clean_username}, Role: {target_role.value}.",
    )

    await db.flush()
    await db.commit()
    return RedirectResponse(
        url=f"/users?success=User+{new_user.full_name.replace(' ', '+')}+(@{clean_username})+created+successfully",
        status_code=303,
    )


@router.post("/{target_user_id}/edit")
async def edit_user_profile(
    target_user_id: str,
    request: Request,
    full_name: str = Form(...),
    email: str = Form(...),
    username: str = Form(None),
    user: UserProfile = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    from sqlalchemy import func

    if not user.has_users_access:
        await db.commit()
        return RedirectResponse(url="/users?error=Permission+denied", status_code=303)

    result = await db.execute(select(UserProfile).where(UserProfile.id == target_user_id))
    target_user = result.scalar_one_or_none()
    if not target_user:
        await db.commit()
        return RedirectResponse(url="/users?error=User+not+found", status_code=303)

    clean_full_name = full_name.strip()
    clean_email = email.strip().lower()
    clean_username = username.strip().lower().replace("@", "") if username and username.strip() else None

    if not clean_full_name:
        await db.commit()
        return RedirectResponse(url="/users?error=Full+name+cannot+be+empty", status_code=303)

    if not clean_email or "@" not in clean_email:
        await db.commit()
        return RedirectResponse(url="/users?error=A+valid+email+is+required", status_code=303)

    # Check if email is taken by another user
    email_check = await db.execute(
        select(UserProfile).where(
            func.lower(UserProfile.email) == clean_email,
            UserProfile.id != target_user.id
        )
    )
    if email_check.scalar_one_or_none():
        await db.commit()
        return RedirectResponse(url="/users?error=Email+already+registered+by+another+account", status_code=303)

    # Check if username is taken by another user
    if clean_username:
        user_check = await db.execute(
            select(UserProfile).where(
                func.lower(UserProfile.username) == clean_username,
                UserProfile.id != target_user.id
            )
        )
        if user_check.scalar_one_or_none():
            await db.commit()
            return RedirectResponse(url="/users?error=Username+already+taken", status_code=303)

    old_name = target_user.full_name
    old_email = target_user.email
    old_user = target_user.username

    target_user.full_name = clean_full_name
    target_user.email = clean_email
    target_user.username = clean_username

    await log_action(
        db,
        actor=user,
        action="USER_PROFILE_UPDATED",
        entity_type="user_profile",
        entity_id=target_user.id,
        entity_label=clean_full_name,
        notes=f"Updated account info for {old_name} -> {clean_full_name} (@{clean_username or 'none'}, {clean_email}) by {user.full_name} ({user.email}).",
    )

    await db.flush()
    await db.commit()
    return RedirectResponse(
        url=f"/users?success=User+{clean_full_name.replace(' ', '+')}+details+updated+successfully",
        status_code=303,
    )


@router.post("/{target_user_id}/permissions")
async def update_user_permissions(
    target_user_id: str,
    request: Request,
    role: str = Form(None),
    full_name: str = Form(None),
    can_view_quotations: bool = Form(False),
    can_do_qc: bool = Form(False),
    can_view_all_requisitions: bool = Form(False),
    is_management: bool = Form(False),
    can_access_audit: bool = Form(False),
    can_access_users: bool = Form(False),
    can_access_settings: bool = Form(False),
    user: UserProfile = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if not user.has_users_access:
        await db.commit()
        return RedirectResponse(url="/users?error=Permission+denied", status_code=303)

    result = await db.execute(select(UserProfile).where(UserProfile.id == target_user_id))
    target_user = result.scalar_one_or_none()
    if not target_user:
        await db.commit()
        return RedirectResponse(url="/users?error=User+not+found", status_code=303)

    old_name = target_user.full_name
    old_role = str(target_user.role.value if hasattr(target_user.role, "value") else target_user.role)
    old_view_quotes = target_user.can_view_quotations
    old_do_qc = target_user.can_do_qc
    old_view_all = target_user.can_view_all_requisitions
    old_is_mgmt = target_user.is_management
    old_access_audit = target_user.can_access_audit
    old_access_users = target_user.can_access_users
    old_access_settings = target_user.can_access_settings

    if full_name and full_name.strip():
        target_user.full_name = full_name.strip()

    target_user.can_view_quotations = can_view_quotations
    target_user.can_do_qc = can_do_qc
    target_user.can_view_all_requisitions = can_view_all_requisitions
    target_user.is_management = is_management
    target_user.can_access_audit = can_access_audit
    target_user.can_access_users = can_access_users
    target_user.can_access_settings = can_access_settings

    if role:
        for r in UserRole:
            if r.value == role or r.name.lower() == role.lower():
                target_user.role = r
                break

    # ── Audit log ──────────────────────────────────────────────────────────────
    changes = []
    if full_name and full_name.strip() and old_name != target_user.full_name:
        changes.append(f"Name: {old_name} -> {target_user.full_name}")
    if role and old_role != str(target_user.role.value if hasattr(target_user.role, "value") else target_user.role):
        changes.append(f"Role: {target_user.role.value}")
    if old_view_quotes != can_view_quotations:
        changes.append(f"Quotation Visibility: {'Granted' if can_view_quotations else 'Revoked'}")
    if old_do_qc != can_do_qc:
        changes.append(f"QC Receiver Rights: {'Granted' if can_do_qc else 'Revoked'}")
    if old_view_all != can_view_all_requisitions:
        changes.append(f"All Requisitions Visibility: {'Granted' if can_view_all_requisitions else 'Revoked'}")
    if old_is_mgmt != is_management:
        changes.append(f"Management Authority: {'Granted' if is_management else 'Revoked'}")
    if old_access_audit != can_access_audit:
        changes.append(f"Audit Log Access: {'Granted' if can_access_audit else 'Revoked'}")
    if old_access_users != can_access_users:
        changes.append(f"Users & Permissions Access: {'Granted' if can_access_users else 'Revoked'}")
    if old_access_settings != can_access_settings:
        changes.append(f"System Settings Access: {'Granted' if can_access_settings else 'Revoked'}")

    change_summary = ", ".join(changes) if changes else "Permissions updated"

    await log_action(
        db,
        actor=user,
        action="USER_PERMISSIONS_UPDATED",
        entity_type="user_profile",
        entity_id=target_user.id,
        entity_label=target_user.full_name,
        notes=f"Updated permissions for {target_user.full_name} ({target_user.email}): {change_summary} by {user.full_name} ({user.email}).",
    )

    await db.flush()
    await db.commit()
    return RedirectResponse(
        url=f"/users?success=Permissions+updated+for+{target_user.full_name.replace(' ', '+')}",
        status_code=303,
    )


@router.post("/{target_user_id}/toggle-active")
async def toggle_user_active(
    target_user_id: str,
    request: Request,
    user: UserProfile = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if not user.has_users_access:
        await db.commit()
        return RedirectResponse(url="/users?error=Permission+denied", status_code=303)

    if user.id == target_user_id:
        await db.commit()
        return RedirectResponse(url="/users?error=You+cannot+deactivate+your+own+account", status_code=303)

    result = await db.execute(select(UserProfile).where(UserProfile.id == target_user_id))
    target_user = result.scalar_one_or_none()
    if not target_user:
        await db.commit()
        return RedirectResponse(url="/users?error=User+not+found", status_code=303)

    target_user.is_active = not target_user.is_active
    status_label = "Activated" if target_user.is_active else "Deactivated"

    await log_action(
        db,
        actor=user,
        action="USER_STATUS_TOGGLED",
        entity_type="user_profile",
        entity_id=target_user.id,
        entity_label=target_user.full_name,
        notes=f"User {target_user.full_name} ({target_user.email}) marked as {status_label} by {user.full_name}.",
    )

    await db.flush()
    await db.commit()
    return RedirectResponse(
        url=f"/users?success=User+{target_user.full_name.replace(' ', '+')}+{status_label.lower()}",
        status_code=303,
    )


@router.post("/{target_user_id}/password")
async def reset_user_password(
    target_user_id: str,
    request: Request,
    new_password: str = Form(...),
    user: UserProfile = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if not user.has_users_access:
        await db.commit()
        return RedirectResponse(url="/users?error=Permission+denied", status_code=303)

    clean_pwd = (new_password or "").strip()
    if len(clean_pwd) < 6:
        await db.commit()
        return RedirectResponse(url="/users?error=Password+must+be+at+least+6+characters", status_code=303)

    result = await db.execute(select(UserProfile).where(UserProfile.id == target_user_id))
    target_user = result.scalar_one_or_none()
    if not target_user:
        await db.commit()
        return RedirectResponse(url="/users?error=User+not+found", status_code=303)

    target_user.set_password(clean_pwd)

    await log_action(
        db,
        actor=user,
        action="USER_PASSWORD_RESET",
        entity_type="user_profile",
        entity_id=target_user.id,
        entity_label=target_user.full_name,
        notes=f"Password for {target_user.full_name} updated by {user.full_name}.",
    )

    await db.commit()
    return RedirectResponse(
        url=f"/users?success=Password+for+{target_user.full_name.replace(' ', '+')}+updated+successfully",
        status_code=303,
    )


@router.post("/{target_user_id}/delete")
async def delete_user(
    target_user_id: str,
    request: Request,
    user: UserProfile = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    from sqlalchemy import delete, update
    from app.audit.models import AuditLog
    from app.requisitions.models import Requisition
    from app.vendors.models import Vendor
    from app.decisions.models import Decision
    from app.work_orders.models import WorkOrder, SupplierRating
    from app.cash_purchases.models import CashPurchase

    if not user.has_users_access:
        await db.commit()
        return RedirectResponse(url="/users?error=Permission+denied", status_code=303)

    if user.id == target_user_id:
        await db.commit()
        return RedirectResponse(url="/users?error=You+cannot+delete+your+own+account", status_code=303)

    result = await db.execute(select(UserProfile).where(UserProfile.id == target_user_id))
    target_user = result.scalar_one_or_none()
    if not target_user:
        await db.commit()
        return RedirectResponse(url="/users?error=User+not+found", status_code=303)

    user_name = target_user.full_name
    user_email = target_user.email

    try:
        # 1. Nullify nullable references to target user
        await db.execute(
            update(AuditLog).where(AuditLog.actor_id == target_user.id).values(actor_id=None)
        )
        await db.execute(
            update(Requisition).where(Requisition.qc_done_by == target_user.id).values(qc_done_by=None)
        )
        await db.execute(
            update(Vendor).where(Vendor.created_by == target_user.id).values(created_by=None)
        )
        await db.execute(
            update(Decision).where(Decision.approved_by == target_user.id).values(approved_by=None)
        )
        await db.execute(
            update(CashPurchase).where(CashPurchase.updated_by == target_user.id).values(updated_by=None)
        )

        # 2. Reassign non-nullable references to the active administrator performing the deletion
        await db.execute(
            update(Requisition).where(Requisition.created_by == target_user.id).values(created_by=user.id)
        )
        await db.execute(
            update(Decision).where(Decision.decided_by == target_user.id).values(decided_by=user.id)
        )
        await db.execute(
            update(WorkOrder).where(WorkOrder.issued_by == target_user.id).values(issued_by=user.id)
        )
        await db.execute(
            update(SupplierRating).where(SupplierRating.rated_by == target_user.id).values(rated_by=user.id)
        )
        await db.execute(
            update(CashPurchase).where(CashPurchase.created_by == target_user.id).values(created_by=user.id)
        )

        # 3. Delete the target user
        await db.delete(target_user)
        await db.commit()
        return RedirectResponse(
            url=f"/users?success=User+{user_name.replace(' ', '+')}+permanently+deleted",
            status_code=303,
        )
    except Exception as e:
        await db.rollback()
        logger.exception("Failed to delete user %s: %s", target_user_id, e)
        try:
            target_user_ref = await db.get(UserProfile, target_user_id)
            if target_user_ref:
                target_user_ref.is_active = False
                await db.commit()
            return RedirectResponse(
                url=f"/users?success=User+{user_name.replace(' ', '+')}+deactivated+instead",
                status_code=303,
            )
        except Exception as inner_e:
            await db.rollback()
            logger.exception("Failed to deactivate user %s after failed deletion: %s", target_user_id, inner_e)
            return RedirectResponse(
                url=f"/users?error=Could+not+delete+user+{user_name.replace(' ', '+')}",
                status_code=303,
            )

