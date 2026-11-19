import pytest
from unittest.mock import patch, AsyncMock
from app.auth.models import UserProfile, UserRole
from app.email.resend import (
    get_procurement_manager_emails,
    resolve_cc_emails,
    build_vendor_invitation,
    build_submission_notification,
    build_negotiation_procurement_notification,
    build_work_order_email,
)


def test_procurement_roles_enum_and_aliases():
    """Verify UserRole values and fuzzy matching in _missing_."""
    assert UserRole.PROCUREMENT == "procurement"
    assert UserRole.PROCUREMENT_MANAGER == "procurement_manager"
    
    # Aliases
    assert UserRole("procurement_executive") == UserRole.PROCUREMENT
    assert UserRole("procurement_exec") == UserRole.PROCUREMENT
    assert UserRole("proc_exec") == UserRole.PROCUREMENT
    assert UserRole("purchase_person") == UserRole.PROCUREMENT
    
    assert UserRole("procurement_manager") == UserRole.PROCUREMENT_MANAGER
    assert UserRole("purchase_manager") == UserRole.PROCUREMENT_MANAGER
    assert UserRole("proc_manager") == UserRole.PROCUREMENT_MANAGER


def test_procurement_user_profile_properties():
    """Verify is_procurement, is_procurement_executive, and is_procurement_manager."""
    exec_user = UserProfile(
        id="exec-1",
        email="exec@wenerbd.cloud",
        full_name="Procurement Exec",
        role=UserRole.PROCUREMENT,
    )
    assert exec_user.is_procurement is True
    assert exec_user.is_procurement_executive is True
    assert exec_user.is_procurement_manager is False
    assert exec_user.can_create_requisitions is True
    assert exec_user.is_procurement_blind is True  # Default blind unless granted

    mgr_user = UserProfile(
        id="mgr-1",
        email="manager@wenerbd.cloud",
        full_name="Procurement Manager",
        role=UserRole.PROCUREMENT_MANAGER,
        can_view_quotations=True,
    )
    assert mgr_user.is_procurement is True
    assert mgr_user.is_procurement_executive is False
    assert mgr_user.is_procurement_manager is True
    assert mgr_user.can_create_requisitions is True
    assert mgr_user.is_procurement_blind is False


@pytest.mark.anyio
async def test_resolve_cc_emails_routes_to_procurement_manager():
    """When for_user is a Procurement Executive, Procurement Manager is added to CC."""
    exec_user = UserProfile(
        id="exec-1",
        email="exec@wenerbd.cloud",
        full_name="Procurement Exec",
        role=UserRole.PROCUREMENT,
    )
    mgr_user = UserProfile(
        id="mgr-1",
        email="manager@wenerbd.cloud",
        full_name="Procurement Manager",
        role=UserRole.PROCUREMENT_MANAGER,
    )

    with patch("app.email.resend.get_cc_emails", return_value=["management@wenerbd.cloud"]), \
         patch("app.email.resend.get_procurement_manager_emails", return_value=["manager@wenerbd.cloud"]):
        
        # 1. Executive user -> Manager appended to CC
        cc_for_exec = await resolve_cc_emails(for_user=exec_user)
        assert "management@wenerbd.cloud" in cc_for_exec
        assert "manager@wenerbd.cloud" in cc_for_exec
        assert len(cc_for_exec) == 2

        # 2. Manager user -> Executive is NOT appended to CC
        cc_for_mgr = await resolve_cc_emails(for_user=mgr_user)
        assert cc_for_mgr == ["management@wenerbd.cloud"]
        assert "exec@wenerbd.cloud" not in cc_for_mgr

        # 3. None user -> Standard CC only
        cc_default = await resolve_cc_emails(for_user=None)
        assert cc_default == ["management@wenerbd.cloud"]


@pytest.mark.anyio
async def test_submission_notification_cc_routing():
    """Verify that quote submission emails CC the manager when the requisition belongs to an executive."""
    exec_user = UserProfile(
        id="exec-1",
        email="exec@wenerbd.cloud",
        full_name="Procurement Exec",
        role=UserRole.PROCUREMENT,
        can_view_quotations=True,
    )
    mgr_user = UserProfile(
        id="mgr-1",
        email="manager@wenerbd.cloud",
        full_name="Procurement Manager",
        role=UserRole.PROCUREMENT_MANAGER,
    )

    with patch("app.email.resend.get_cc_emails", return_value=["mgmt@wenerbd.cloud"]), \
         patch("app.email.resend.get_procurement_manager_emails", return_value=["manager@wenerbd.cloud"]):

        # Case A: Requisition creator is Executive (not blind)
        payloads = await build_submission_notification(
            to="exec@wenerbd.cloud",
            vendor_name="Acme Corp",
            requisition_title="Office Chairs",
            view_url="https://portal.example.com/q/1",
            is_blind=False,
            officer_user=exec_user,
        )
        assert len(payloads) == 1
        assert "to" in payloads[0] and payloads[0]["to"] == ["exec@wenerbd.cloud"]
        assert "manager@wenerbd.cloud" in payloads[0]["cc"]
        assert "mgmt@wenerbd.cloud" in payloads[0]["cc"]

        # Case B: Requisition creator is Executive (blind mode)
        payloads_blind = await build_submission_notification(
            to="exec@wenerbd.cloud",
            vendor_name="Acme Corp",
            requisition_title="Office Chairs",
            view_url="https://portal.example.com/q/1",
            pdf_bytes=b"%PDF-1.4 quote with price",
            is_blind=True,
            officer_user=exec_user,
        )
        assert len(payloads_blind) == 2
        # Executive email: has Manager in CC (for accountability), but NO attachments (price hidden!)
        assert "cc" in payloads_blind[0]
        assert payloads_blind[0]["cc"] == ["manager@wenerbd.cloud"]
        assert "attachments" not in payloads_blind[0]

        # Top Management copy: sent to management CCs with PDF attachment containing prices
        assert payloads_blind[1]["to"] == ["mgmt@wenerbd.cloud"]
        assert "attachments" in payloads_blind[1]

        # Case C: Requisition creator is Manager
        payloads_mgr = await build_submission_notification(
            to="manager@wenerbd.cloud",
            vendor_name="Acme Corp",
            requisition_title="Industrial Lathe",
            view_url="https://portal.example.com/q/2",
            is_blind=False,
            officer_user=mgr_user,
        )
        assert len(payloads_mgr) == 1
        assert payloads_mgr[0]["to"] == ["manager@wenerbd.cloud"]
        # Executive is NOT in CC
        assert "exec@wenerbd.cloud" not in payloads_mgr[0]["cc"]
        assert payloads_mgr[0]["cc"] == ["mgmt@wenerbd.cloud"]


@pytest.mark.anyio
async def test_negotiation_procurement_notification_cc_routing():
    """Verify that negotiation alerts sent to an Executive CC the Procurement Manager."""
    exec_user = UserProfile(
        id="exec-1",
        email="exec@wenerbd.cloud",
        full_name="Procurement Exec",
        role=UserRole.PROCUREMENT,
    )
    with patch("app.email.resend.get_cc_emails", return_value=["mgmt@wenerbd.cloud"]), \
         patch("app.email.resend.get_procurement_manager_emails", return_value=["manager@wenerbd.cloud"]):

        payload = await build_negotiation_procurement_notification(
            to="exec@wenerbd.cloud",
            procurement_officer_name="Procurement Exec",
            requisition_title="Steel Pipes",
            requisition_ref="REQ-SP-001",
            contacted_suppliers=["Supplier Alpha", "Supplier Beta"],
            requisition_url="https://portal.example.com/req/1",
            officer_user=exec_user,
        )
        assert payload["to"] == ["exec@wenerbd.cloud"]
        assert "manager@wenerbd.cloud" in payload["cc"]
        assert "mgmt@wenerbd.cloud" in payload["cc"]


@pytest.mark.anyio
async def test_startup_migration_aligns_shujon_as_procurement_manager():
    """Verify that init_db() automatically promotes Mizanur Rahman Sujon to procurement_manager."""
    from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
    from sqlalchemy import select
    from app.database import Base, init_db

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_maker = async_sessionmaker(engine, class_=AsyncSession)
    async with session_maker() as session:
        # Seed user as they currently exist in production (role = procurement)
        shujon = UserProfile(
            id="shujon-uuid",
            email="procurement.wener@gmail.com",
            username="procurement.wener",
            full_name="Mizanur Rahman Sujon",
            role=UserRole.PROCUREMENT,
            can_view_quotations=False,
            can_view_all_requisitions=True,
            is_active=True,
        )
        session.add(shujon)
        await session.commit()

    with patch("app.database.engine", engine):
        await init_db()

    async with session_maker() as session:
        res = await session.execute(
            select(UserProfile).where(UserProfile.email == "procurement.wener@gmail.com")
        )
        updated = res.scalar_one()
        assert updated.role == UserRole.PROCUREMENT_MANAGER
        assert updated.is_procurement_manager is True
        assert updated.can_view_quotations is False
        assert updated.is_procurement_blind is True
        assert updated.can_view_all_requisitions is True
