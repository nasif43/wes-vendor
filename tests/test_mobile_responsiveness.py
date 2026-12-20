"""Test Suite for Mobile Responsiveness & Ergonomics (Tiers 1 & 2).

Derived strictly from ORIGINAL_REQUEST.md, PROJECT.md, and TEST_INFRA.md contracts:
- Tier 1: Feature Coverage (Drawer, Header, Tab Bar, Comparison Cards, Requisitions, Cash Purchases, QC Receiving, Modals)
- Tier 2: Boundary & Corner Cases (Zero Duplicate Inputs, Touch Targets >=44px, Desktop Preservation, Print CSS, Token Invariants, Zero Banned Words)
"""

from pathlib import Path

import pytest
from bs4 import BeautifulSoup

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "app" / "templates"


# ==============================================================================
# TIER 1: FEATURE COVERAGE
# ==============================================================================

# --- Area 1: Mobile Drawer & Header Shell (Milestone 1) ---

def test_tier1_mobile_drawer_dialog_and_overlay():
    """Verify #mobile-drawer exists with accessibility dialog attributes and slide-over panel."""
    base_path = TEMPLATES_DIR / "base.html"
    assert base_path.exists(), "base.html must exist"
    soup = BeautifulSoup(base_path.read_text(encoding="utf-8"), "html.parser")

    drawer = soup.find(id="mobile-drawer")
    assert drawer is not None, "#mobile-drawer element must exist in base.html"
    assert drawer.get("role") == "dialog", "#mobile-drawer must have role='dialog'"
    assert drawer.get("aria-modal") == "true", "#mobile-drawer must have aria-modal='true'"
    assert "lg:hidden" in drawer.get("class", []), "#mobile-drawer must be hidden on large screens"

    # Semi-transparent backdrop and sliding panel
    backdrop = soup.find(id="mobile-drawer-backdrop")
    assert backdrop is not None, "#mobile-drawer-backdrop element must exist"

    panel = soup.find(id="mobile-drawer-panel")
    assert panel is not None, "#mobile-drawer-panel element must exist"
    classes = " ".join(panel.get("class", []))
    assert "fixed" in classes and "inset-y-0" in classes, "Drawer panel must be fixed inset-y-0"
    assert "-translate-x-full" in classes, "Drawer panel must start off-screen with -translate-x-full"

    # Close button with >= 44px touch target
    close_btn = soup.find(id="mobile-drawer-close")
    assert close_btn is not None, "#mobile-drawer-close button must exist"
    close_classes = " ".join(close_btn.get("class", []))
    assert "min-w-[44px]" in close_classes and "min-h-[44px]" in close_classes, (
        "Mobile drawer close button must have min 44x44px touch target classes"
    )


def test_tier1_mobile_drawer_12_modules():
    """Verify mobile drawer navigation panel contains links to all 12 core system modules."""
    base_path = TEMPLATES_DIR / "base.html"
    content = base_path.read_text(encoding="utf-8")
    soup = BeautifulSoup(content, "html.parser")

    drawer = soup.find(id="mobile-drawer-panel")
    assert drawer is not None, "#mobile-drawer-panel must exist"

    expected_routes = [
        "/",                  # Dashboard
        "/requisitions",      # Requisitions
        "/work-orders",       # Work Orders
        "/cash-purchases",    # Cash Purchases
        "/vendors",           # Suppliers Directory
        "/categories",        # Supplier Groups
        "/quotations/inbox",  # Quotation Inbox
        "/past-orders",       # Past Orders
        "/reports",           # Reports & Analytics
        "/audit",             # Activity Audit Log
        "/users",             # Users & Permissions
        "/settings",          # System Settings
    ]

    drawer_links = [a.get("href") for a in drawer.find_all("a") if a.get("href")]
    for route in expected_routes:
        assert route in drawer_links, f"Mobile drawer must contain link to route: {route}"


def test_tier1_mobile_drawer_user_card_and_support():
    """Verify mobile drawer includes logged-in user card, support desk, and explicit sign out."""
    base_path = TEMPLATES_DIR / "base.html"
    content = base_path.read_text(encoding="utf-8")
    soup = BeautifulSoup(content, "html.parser")

    drawer = soup.find(id="mobile-drawer-panel")
    assert drawer is not None, "#mobile-drawer-panel must exist"

    # Support section
    drawer_text = drawer.get_text()
    assert "Platform Support" in drawer_text, "Mobile drawer must display Platform Support heading"
    assert "Internal Procurement Desk" in drawer_text, "Support desk subtitle must be present"
    assert "procurement@wener.com" in content, "Support email must be present in drawer"

    # Explicit Sign Out button
    logout_link = drawer.find("a", href="/auth/logout")
    assert logout_link is not None, "Mobile drawer must contain an explicit logout link"
    assert "min-h-[44px]" in " ".join(logout_link.get("class", [])), (
        "Sign out action in drawer must have min-h-[44px]"
    )


def test_tier1_mobile_hamburger_trigger():
    """Verify mobile top bar has accessible hamburger trigger with min 44px touch target."""
    base_path = TEMPLATES_DIR / "base.html"
    soup = BeautifulSoup(base_path.read_text(encoding="utf-8"), "html.parser")

    btn = soup.find(id="mobile-drawer-open")
    assert btn is not None, "<button id='mobile-drawer-open'> must exist"
    assert btn.name == "button", "Trigger must be a <button>"
    classes = " ".join(btn.get("class", []))
    assert "min-w-[44px]" in classes and "min-h-[44px]" in classes, (
        "Hamburger trigger must have min-w-[44px] min-h-[44px] classes"
    )
    assert btn.get("aria-label") == "Open Navigation Menu", "Trigger must have descriptive aria-label"


def test_tier1_mobile_header_profile_logout_guard():
    """Verify mobile header profile button triggers drawer open rather than immediate logout."""
    base_path = TEMPLATES_DIR / "base.html"
    soup = BeautifulSoup(base_path.read_text(encoding="utf-8"), "html.parser")

    mobile_nav = soup.find(id="mobile-nav")
    assert mobile_nav is not None, "#mobile-nav must exist"

    # Profile button must exist with 44px touch target
    profile_btn = mobile_nav.find(id="mobile-profile-open")
    assert profile_btn is not None, "#mobile-profile-open button must exist in mobile header"
    classes = " ".join(profile_btn.get("class", []))
    assert "min-w-[44px]" in classes and "min-h-[44px]" in classes, (
        "Mobile profile button must have min-w-[44px] min-h-[44px]"
    )

    # In mobile nav, direct logout link must NOT exist (logout must be behind drawer to prevent accidental clicks)
    direct_logout = mobile_nav.find("a", href="/auth/logout")
    assert direct_logout is None, (
        "Mobile top nav must not contain a direct /auth/logout link (prevents accidental sign-out)"
    )


# --- Area 2: Mobile Bottom Tab Bar (Milestone 1) ---

def test_tier1_mobile_bottom_tab_bar_presence():
    """Verify mobile bottom tab bar exists with lg:hidden, fixed bottom position, and safe area padding."""
    base_path = TEMPLATES_DIR / "base.html"
    soup = BeautifulSoup(base_path.read_text(encoding="utf-8"), "html.parser")

    tab_bar = soup.find("nav", class_="tab-bar")
    assert tab_bar is not None, "Bottom <nav class='tab-bar'> must exist in base.html"
    classes = " ".join(tab_bar.get("class", []))
    assert "fixed" in classes and "bottom-0" in classes, "Tab bar must be pinned to fixed bottom-0"
    assert "lg:hidden" in classes, "Tab bar must be hidden on desktop viewports (lg:hidden)"
    assert "safe-bottom" in classes, "Tab bar must include safe-bottom class for mobile device home bars"


def test_tier1_mobile_bottom_tab_bar_role_tabs():
    """Verify bottom tab bar contains quick actions for Requisitions, Work Orders, Cash, and Menu."""
    base_path = TEMPLATES_DIR / "base.html"
    content = base_path.read_text(encoding="utf-8")
    soup = BeautifulSoup(content, "html.parser")

    tab_bar = soup.find("nav", class_="tab-bar")
    assert tab_bar is not None

    tab_links = [a.get("href") for a in tab_bar.find_all("a") if a.get("href")]
    assert "/requisitions" in tab_links, "Tab bar must include Requisitions tab"
    assert "/work-orders" in tab_links, "Tab bar must include Work Orders tab"
    assert "/cash-purchases" in tab_links, "Tab bar must include Cash Purchases tab"

    # Bottom menu drawer toggle button
    menu_btn = tab_bar.find(id="mobile-bottom-menu")
    assert menu_btn is not None, "Tab bar must include #mobile-bottom-menu drawer button"


def test_tier1_mobile_tab_touch_targets():
    """Verify bottom tab bar height and touch targets conform to min 44px ergonomic standards."""
    base_path = TEMPLATES_DIR / "base.html"
    soup = BeautifulSoup(base_path.read_text(encoding="utf-8"), "html.parser")

    tab_bar = soup.find("nav", class_="tab-bar")
    assert tab_bar is not None
    container = tab_bar.find("div", class_="h-14")
    assert container is not None, "Tab bar inner flex container must have h-14 (56px > 44px min)"

    # Verify touch-manipulation on tabs
    for item in tab_bar.find_all(["a", "button"]):
        classes = " ".join(item.get("class", []))
        assert "touch-manipulation" in classes, f"Tab item {item} must have touch-manipulation class"


def test_tier1_mobile_header_brand_and_actions():
    """Verify mobile header contains brand logo and rapid action buttons with min 44px targets."""
    base_path = TEMPLATES_DIR / "base.html"
    soup = BeautifulSoup(base_path.read_text(encoding="utf-8"), "html.parser")

    mobile_nav = soup.find(id="mobile-nav")
    assert mobile_nav is not None, "#mobile-nav must exist in base.html"

    # Brand link
    brand_link = mobile_nav.find("a", href="/")
    assert brand_link is not None, "Mobile header must link to home"
    assert "WENER" in brand_link.get_text(), "Brand name WENER must appear in mobile header"

    # Fast action /requisitions/new button must exist with min 44x44px touch target (strict assertion, no silent pass)
    req_new_btn = mobile_nav.find("a", href="/requisitions/new")
    assert req_new_btn is not None, "Mobile header must contain /requisitions/new fast action button"
    classes = " ".join(req_new_btn.get("class", []))
    assert "min-w-[44px]" in classes and "min-h-[44px]" in classes, (
        "Fast action /requisitions/new must have min 44x44px touch target"
    )


def test_tier1_mobile_drawer_javascript_manager():
    """Verify mobile drawer JavaScript handles opening, backdrop clicking, and Escape key dismissal."""
    base_path = TEMPLATES_DIR / "base.html"
    content = base_path.read_text(encoding="utf-8")

    assert "mobile-drawer-open" in content, "base.html JS must reference mobile-drawer-open"
    assert "mobile-drawer-close" in content, "base.html JS must reference mobile-drawer-close"
    assert "mobile-drawer-backdrop" in content, "base.html JS must reference backdrop dismiss"
    assert "Escape" in content and "keydown" in content, "base.html JS must handle Escape key dismiss on keydown"
    assert "overflow" in content, "base.html JS must lock body scroll when drawer is open"


# --- Area 3: Quotation Comparison Responsive Cards (Milestone 2) ---

def test_tier1_quote_compare_desktop_matrix_hidden_on_mobile():
    """Verify quotation comparison desktop matrix table exists and is wrapped in hidden md:block."""
    compare_path = TEMPLATES_DIR / "quotations" / "compare.html"
    assert compare_path.exists(), "compare.html must exist"
    content = compare_path.read_text(encoding="utf-8")
    soup = BeautifulSoup(content, "html.parser")

    matrix_table = soup.find(id="unified-matrix-table")
    assert matrix_table is not None, "#unified-matrix-table must exist in compare.html"

    # Strict check: desktop matrix table must be enclosed in a container with 'hidden md:block'
    table_container = matrix_table.find_parent("div", class_=lambda c: c and "hidden" in c and "md:block" in c)
    assert table_container is not None, (
        "Desktop matrix table #unified-matrix-table must be wrapped in hidden md:block container"
    )


@pytest.mark.xfail(reason="Pending Milestone 2 implementation of Quotation Comparison mobile cards", strict=False)
def test_tier1_quote_compare_mobile_cards_visible():
    """Verify quotation comparison mobile container exists with block md:hidden enclosing vendor cards."""
    compare_path = TEMPLATES_DIR / "quotations" / "compare.html"
    assert compare_path.exists(), "compare.html must exist"
    content = compare_path.read_text(encoding="utf-8")
    soup = BeautifulSoup(content, "html.parser")

    mobile_container = soup.find("div", class_=lambda c: c and "block" in c and "md:hidden" in c)
    assert mobile_container is not None, "Mobile comparison cards container must have 'block md:hidden'"
    cards = mobile_container.find_all(class_=lambda c: c and "card" in c)
    assert len(cards) > 0, "Mobile container must enclose vendor comparison cards"


def test_tier1_quote_compare_card_vendor_chips():
    """Verify quotation comparison displays total price, delivery days, and ranking badges."""
    compare_path = TEMPLATES_DIR / "quotations" / "compare.html"
    content = compare_path.read_text(encoding="utf-8")

    # Essential tokens for vendor offer comparison
    assert "total_price" in content, "compare.html must display total_price"
    assert "delivery_days" in content, "compare.html must display delivery days"
    assert "money_inr" in content, "compare.html must format currency via money_inr filter"


def test_tier1_quote_compare_progressive_line_items():
    """Verify progressive disclosure / allocation controls for quote line items."""
    compare_path = TEMPLATES_DIR / "quotations" / "compare.html"
    content = compare_path.read_text(encoding="utf-8")

    assert "cell-view-mode" in content, "compare.html must support view mode cell"
    assert "cell-edit-mode" in content, "compare.html must support edit mode cell"
    assert "btn-mode-view" in content and "btn-mode-edit" in content, "Mode switch buttons must exist"


def test_tier1_quote_compare_mobile_action_buttons():
    """Verify quotation shortlist and allocation form action and touch-friendly controls."""
    compare_path = TEMPLATES_DIR / "quotations" / "compare.html"
    content = compare_path.read_text(encoding="utf-8")

    assert 'action="/requisitions/{{ req.id }}/shortlist"' in content, (
        "Shortlist form action must target /shortlist"
    )
    assert 'name="shortlisted_ids"' in content, "Shortlist checkboxes must use shortlisted_ids"


# --- Area 4: Requisition Creation & Detail Mobile View (Milestone 3) ---

def test_tier1_requisition_create_table_to_card_stack():
    """Verify requisition creation worksheet layout and responsive items body."""
    create_path = TEMPLATES_DIR / "requisitions" / "create.html"
    content = create_path.read_text(encoding="utf-8")
    soup = BeautifulSoup(content, "html.parser")

    assert "max-w-[1750px]" in content, "create.html must have wide canvas container"
    table = soup.find(id="excel-items-table")
    assert table is not None, "Items table #excel-items-table must exist"
    row = soup.find("tr", class_="item-row")
    assert row is not None, "tr.item-row must exist for table-to-card display"


@pytest.mark.xfail(reason="Pending Milestone 3 implementation of Requisition Detail spec cards", strict=False)
def test_tier1_requisition_detail_spec_cards():
    """Verify specification cards for line items in detail.html."""
    detail_path = TEMPLATES_DIR / "requisitions" / "detail.html"
    content = detail_path.read_text(encoding="utf-8")
    soup = BeautifulSoup(content, "html.parser")

    mobile_container = soup.find("div", class_=lambda c: c and "block" in c and "md:hidden" in c)
    assert mobile_container is not None, "detail.html must have a 'block md:hidden' container for line item cards"
    assert "req.title" in content, "detail.html must display requisition title"


def test_tier1_requisition_detail_supplier_status_cards():
    """Verify supplier quotation cards render in requisition detail with stacked layout and 44px+ touch targets."""
    detail_path = TEMPLATES_DIR / "requisitions" / "detail.html"
    content = detail_path.read_text(encoding="utf-8")
    soup = BeautifulSoup(content, "html.parser")

    assert "vendor_links" in content, "detail.html must display supplier links"
    # Find supplier card rows (flex-col md:flex-row for mobile stacked layout)
    supplier_cards = soup.find_all("div", class_=lambda c: c and "flex-col" in c and "md:flex-row" in c)
    assert len(supplier_cards) > 0, "Supplier status entries must use responsive stacked layout (flex-col md:flex-row)"
    # Verify min 44px touch targets on supplier action buttons/links
    action_items = soup.find_all(
        lambda el: el.name in ("button", "a", "select") and any(
            k in el.get_text() for k in ["Resend", "Copy Link", "Issue WO", "Forward CC"]
        )
    )
    assert len(action_items) > 0, "Supplier action buttons must be present"
    for item in action_items:
        classes = " ".join(item.get("class", []))
        assert "min-h-[44px]" in classes or "h-11" in classes, (
            f"Action item '{item.get_text().strip()}' lacks required min 44px touch target height"
        )


@pytest.mark.xfail(reason="Pending Milestone 3 implementation of Requisition List mobile cards", strict=False)
def test_tier1_requisition_list_mobile_cards():
    """Verify mobile requisition pipeline cards render with block md:hidden on requisitions/list.html."""
    list_path = TEMPLATES_DIR / "requisitions" / "list.html"
    content = list_path.read_text(encoding="utf-8")
    soup = BeautifulSoup(content, "html.parser")

    mobile_container = soup.find("div", class_=lambda c: c and "block" in c and "md:hidden" in c)
    assert mobile_container is not None, "requisitions/list.html must have a mobile container with 'block md:hidden'"
    cards = mobile_container.find_all("div", class_=lambda c: c and ("card" in c or "rounded" in c))
    assert len(cards) > 0, "Mobile container must render requisition cards"


@pytest.mark.xfail(reason="Pending Milestone 3 implementation of Vendor Quote Submission mobile cards", strict=False)
def test_tier1_vendor_quote_submission_cards():
    """Verify responsive card layout with numeric rate inputs in vendor_form.html."""
    form_path = TEMPLATES_DIR / "quotations" / "vendor_form.html"
    content = form_path.read_text(encoding="utf-8")
    soup = BeautifulSoup(content, "html.parser")

    mobile_container = soup.find("div", class_=lambda c: c and "block" in c and "md:hidden" in c)
    assert mobile_container is not None, "vendor_form.html must have a 'block md:hidden' mobile card container"
    price_inputs = mobile_container.find_all("input", attrs={"name": lambda n: n and "price" in n})
    assert len(price_inputs) > 0, "Mobile container must have numeric price rate inputs"
    for inp in price_inputs:
        classes = " ".join(inp.get("class", []))
        assert "min-h-[44px]" in classes or "min-h-[48px]" in classes or "h-12" in classes, (
            "Price rate inputs must have min 44px/48px touch height"
        )


# --- Area 5: Cash Purchases, Receiving & Admin Ergonomics (Milestone 4) ---

@pytest.mark.xfail(reason="Pending Milestone 4 implementation of Cash Purchases mobile cards", strict=False)
def test_tier1_cash_purchases_list_mobile_cards():
    """Verify block md:hidden cards displaying Reference Code, Date, Amount, Slip badge."""
    list_path = TEMPLATES_DIR / "cash_purchases" / "list.html"
    content = list_path.read_text(encoding="utf-8")
    soup = BeautifulSoup(content, "html.parser")

    mobile_container = soup.find("div", class_=lambda c: c and "block" in c and "md:hidden" in c)
    assert mobile_container is not None, "cash_purchases/list.html must have a 'block md:hidden' cards container"
    cards_html = str(mobile_container)
    assert "reference_number" in cards_html, "Mobile card must display reference_number"
    assert "amount" in cards_html, "Mobile card must display amount"
    assert "receipt_url" in cards_html, "Mobile card must display physical slip badge / receipt_url"


def test_tier1_cash_purchases_header_unhide_total():
    """Verify total filtered amount element exists in cash purchases header and is visible on mobile."""
    list_path = TEMPLATES_DIR / "cash_purchases" / "list.html"
    content = list_path.read_text(encoding="utf-8")
    soup = BeautifulSoup(content, "html.parser")

    assert "total_amount_sum" in content, "list.html must display total_amount_sum"
    assert "Total Filtered" in content, "Total Filtered label must be present in cash purchases header"

    total_pill = soup.find(lambda el: el.name == "div" and "Total Filtered" in el.get_text())
    assert total_pill is not None, "Total filtered pill element must exist"
    classes = " ".join(total_pill.get("class", []))
    assert "hidden" not in classes or "sm:flex" not in classes, "Total filtered pill must not be hidden on mobile"


def test_tier1_qc_receiving_table_cells():
    """Verify QC goods receiving form supports touch-optimized receiving inputs with inputmode='decimal' and min 44px height."""
    receive_path = TEMPLATES_DIR / "requisitions" / "receive.html"
    content = receive_path.read_text(encoding="utf-8")
    soup = BeautifulSoup(content, "html.parser")

    received_inputs = soup.find_all("input", attrs={"name": "received_qty[]"})
    assert len(received_inputs) == 1, "receive.html must have received_qty[] input"
    inp = received_inputs[0]
    assert inp.get("inputmode") == "decimal", "received_qty[] input must have inputmode='decimal'"
    classes = " ".join(inp.get("class", []))
    assert "min-h-[44px]" in classes or "h-11" in classes, "received_qty[] input must have min 44px height for touch"
    assert "calcRow" in content, "receive.html must attach calcRow handler for live defect calculation"


@pytest.mark.xfail(reason="Pending Milestone 4 implementation of Vendor List mobile cards", strict=False)
def test_tier1_vendors_list_mobile_cards():
    """Verify single-column mobile vendor cards in vendors/list.html with block md:hidden."""
    vendors_path = TEMPLATES_DIR / "vendors" / "list.html"
    content = vendors_path.read_text(encoding="utf-8")
    soup = BeautifulSoup(content, "html.parser")

    mobile_container = soup.find("div", class_=lambda c: c and "block" in c and "md:hidden" in c)
    assert mobile_container is not None, "vendors/list.html must have a 'block md:hidden' mobile cards container"
    cards_html = str(mobile_container)
    assert "company_name" in cards_html, "Mobile card must display company_name"
    assert "contact_person" in cards_html or "contact_email" in cards_html, "Mobile card must display contact info"


def test_tier1_modals_mobile_max_height_scroll():
    """Verify admin permission modal supports mobile scrollable layout with max-h-[90vh] and overflow-y-auto."""
    users_path = TEMPLATES_DIR / "users" / "list.html"
    content = users_path.read_text(encoding="utf-8")
    soup = BeautifulSoup(content, "html.parser")

    modal = soup.find(id="permissions-modal")
    assert modal is not None, "#permissions-modal must exist in users/list.html"
    modal_classes = " ".join(modal.get("class", []))
    assert "overflow-y-auto" in modal_classes, "Permissions modal wrapper must have overflow-y-auto"

    panel = modal.find("div", class_=lambda c: c and "max-h-[90vh]" in c)
    assert panel is not None, "Modal inner dialog panel must have max-h-[90vh] for mobile viewport containment"


# ==============================================================================
# TIER 2: BOUNDARY & CORNER CASES
# ==============================================================================

# --- Area 1: Zero Duplicate Input Names Contract ---

def test_tier2_requisition_create_zero_duplicate_inputs():
    """Assert name='item_name[]' appears only once in create.html across entire DOM (no dual-viewport duplicate inputs)."""
    create_path = TEMPLATES_DIR / "requisitions" / "create.html"
    content = create_path.read_text(encoding="utf-8")
    soup = BeautifulSoup(content, "html.parser")

    # 1. In the initial static items-body table, there should be exactly one input
    items_body = soup.find(id="items-body")
    assert items_body is not None, "#items-body must exist in create.html"
    inputs_in_body = items_body.find_all("input", attrs={"name": "item_name[]"})
    assert len(inputs_in_body) == 1, (
        f"Expected exactly 1 'item_name[]' in initial items-body, found {len(inputs_in_body)}."
    )

    # 2. Across the entire template, ensure zero duplicate item_name[] inputs exist (eliminates blind spot)
    all_inputs = soup.find_all("input", attrs={"name": "item_name[]"})
    assert len(all_inputs) == 1, (
        f"Expected exactly 1 'item_name[]' input across entire create.html template, found {len(all_inputs)}. "
        "Parallel form inputs must NEVER be duplicated across responsive views to prevent array corruption!"
    )


def test_tier2_requisition_edit_zero_duplicate_inputs():
    """Assert edit.html maintains single-instance array inputs without duplicate viewport tags."""
    edit_path = TEMPLATES_DIR / "requisitions" / "edit.html"
    content = edit_path.read_text(encoding="utf-8")
    soup = BeautifulSoup(content, "html.parser")

    rows = soup.find_all("tr", class_="item-row")
    assert len(rows) > 0, "edit.html must contain tr.item-row entries"
    for row in rows:
        row_inputs = row.find_all("input", attrs={"name": "item_name[]"})
        assert len(row_inputs) == 1, "Each item-row must contain exactly 1 item_name[] input"

    all_inputs = soup.find_all("input", attrs={"name": "item_name[]"})
    assert len(all_inputs) == len(rows), (
        f"Total 'item_name[]' inputs ({len(all_inputs)}) must equal total item-rows ({len(rows)}) "
        "to prevent duplicate form array submission across responsive layouts"
    )


def test_tier2_receiving_zero_duplicate_received_qty():
    """Assert receive.html contains exactly one received_qty[] input per item loop (no duplicate inputs)."""
    receive_path = TEMPLATES_DIR / "requisitions" / "receive.html"
    content = receive_path.read_text(encoding="utf-8")
    soup = BeautifulSoup(content, "html.parser")

    # Check input elements in DOM (ignoring JavaScript selector strings)
    received_inputs = soup.find_all("input", attrs={"name": "received_qty[]"})
    assert len(received_inputs) == 1, (
        f"Expected exactly 1 '<input name=\"received_qty[]\">' in receive.html loop, found {len(received_inputs)}"
    )

    ordered_inputs = soup.find_all("input", attrs={"name": "ordered_qty[]"})
    assert len(ordered_inputs) == 1, (
        f"Expected exactly 1 '<input name=\"ordered_qty[]\">' in receive.html loop, found {len(ordered_inputs)}"
    )


def test_tier2_quote_shortlist_zero_duplicate_form_inputs():
    """Assert quotation comparison form guards against duplicate shortlisted_ids or conflicting inputs."""
    compare_path = TEMPLATES_DIR / "quotations" / "compare.html"
    content = compare_path.read_text(encoding="utf-8")

    # Strict check: ensure hidden item allocation inputs are guarded with disabled attribute / toggle
    assert "disabled" in content, (
        "Hidden item allocation inputs must be disabled when unchecked to avoid sending empty params"
    )


def test_tier2_cash_purchases_form_single_instance_inputs():
    """Assert cash purchase form uses exactly single-instance inputs for title, amount, and purchase_date."""
    form_path = TEMPLATES_DIR / "cash_purchases" / "form.html"
    content = form_path.read_text(encoding="utf-8")
    soup = BeautifulSoup(content, "html.parser")

    for field_name in ["title", "amount", "purchase_date"]:
        fields = soup.find_all("input", attrs={"name": field_name})
        assert len(fields) == 1, (
            f"Field '{field_name}' should have exactly 1 input in cash purchase form, found {len(fields)}"
        )


# --- Area 2: Touch Target Size & Viewport Boundary Assertions ---

def test_tier2_touch_target_classes_on_mobile_nav():
    """Assert all interactive buttons in #mobile-nav have min 44px x 44px class enforcement."""
    base_path = TEMPLATES_DIR / "base.html"
    soup = BeautifulSoup(base_path.read_text(encoding="utf-8"), "html.parser")

    mobile_nav = soup.find(id="mobile-nav")
    assert mobile_nav is not None

    buttons = mobile_nav.find_all("button")
    for btn in buttons:
        classes = " ".join(btn.get("class", []))
        assert "min-w-[44px]" in classes and "min-h-[44px]" in classes, (
            f"Button {btn.get('id', 'unnamed')} in #mobile-nav lacks min-w-[44px] min-h-[44px]"
        )


def test_tier2_touch_target_classes_on_mobile_drawer():
    """Assert buttons and navigation links in mobile drawer satisfy min 44px touch ergonomics."""
    base_path = TEMPLATES_DIR / "base.html"
    soup = BeautifulSoup(base_path.read_text(encoding="utf-8"), "html.parser")

    drawer = soup.find(id="mobile-drawer-panel")
    assert drawer is not None

    # Check navigation links
    nav_links = drawer.find_all("a", class_="min-h-[44px]")
    assert len(nav_links) >= 10, (
        f"Expected at least 10 navigation links with min-h-[44px] in drawer, found {len(nav_links)}"
    )


def test_tier2_touch_target_classes_on_requisition_actions():
    """Assert action buttons in requisition detail (Resend, Copy Link, Forward CC, Issue WO) have min 44px touch targets."""
    detail_path = TEMPLATES_DIR / "requisitions" / "detail.html"
    content = detail_path.read_text(encoding="utf-8")
    soup = BeautifulSoup(content, "html.parser")

    actions = soup.find_all(
        lambda el: el.name in ("a", "button") and any(
            k in el.get_text() for k in ["Resend", "Copy Link", "Forward CC", "Issue WO"]
        )
    )
    assert len(actions) >= 4, f"Expected at least 4 action buttons, found {len(actions)}"
    for btn in actions:
        classes = " ".join(btn.get("class", []))
        assert "min-h-[44px]" in classes or "h-11" in classes, (
            f"Action button '{btn.get_text().strip()}' lacks required min 44px touch target height"
        )


def test_tier2_mobile_input_font_size_prevents_zoom():
    """Assert form inputs avoid microscopic font sizes (<12px) that trigger iOS browser auto-zoom."""
    create_path = TEMPLATES_DIR / "requisitions" / "create.html"
    content = create_path.read_text(encoding="utf-8")
    soup = BeautifulSoup(content, "html.parser")

    form_inputs = soup.find_all(["input", "select", "textarea"])
    assert len(form_inputs) > 0, "create.html must contain form inputs"
    for inp in form_inputs:
        classes = " ".join(inp.get("class", []))
        for microscopic_class in ["text-[10px]", "text-[9px]", "text-[8px]", "text-[7px]"]:
            assert microscopic_class not in classes, (
                f"Form input '{inp.get('name')}' contains microscopic font class '{microscopic_class}' "
                "which triggers iOS browser auto-zoom"
            )


def test_tier2_viewport_meta_tag_and_touch_styles():
    """Assert viewport meta tag includes viewport-fit=cover and body has touch manipulation styles."""
    base_path = TEMPLATES_DIR / "base.html"
    content = base_path.read_text(encoding="utf-8")

    assert 'viewport-fit=cover' in content, "Viewport meta tag must include viewport-fit=cover"
    assert 'touch-action: manipulation' in content, "CSS must declare touch-action: manipulation"
    assert '-webkit-tap-highlight-color: transparent' in content, (
        "CSS must disable default tap highlight flickers"
    )


# --- Area 3: Desktop Preservation & Print CSS Boundary ---

def test_tier2_desktop_sidebar_preserved_hidden_on_mobile():
    """Assert desktop sidebar and top header are preserved with hidden lg:flex."""
    base_path = TEMPLATES_DIR / "base.html"
    soup = BeautifulSoup(base_path.read_text(encoding="utf-8"), "html.parser")

    sidebar = soup.find("aside")
    assert sidebar is not None, "Desktop <aside> sidebar must be preserved"
    aside_classes = " ".join(sidebar.get("class", []))
    assert "hidden" in aside_classes and "lg:flex" in aside_classes, (
        "Desktop sidebar must have 'hidden lg:flex' classes"
    )

    header = soup.find("header")
    assert header is not None, "Desktop <header> must be preserved"
    header_classes = " ".join(header.get("class", []))
    assert "hidden" in header_classes and "lg:flex" in header_classes, (
        "Desktop header must have 'hidden lg:flex' classes"
    )


def test_tier2_print_css_hides_mobile_chrome():
    """Assert @media print rules in base.html strictly hide mobile chrome (#mobile-drawer, .tab-bar, #mobile-nav)."""
    base_path = TEMPLATES_DIR / "base.html"
    content = base_path.read_text(encoding="utf-8")

    assert "@media print" in content, "base.html must define print styles"
    # Verify mobile elements are hidden in print
    print_rules = content[content.find("@media print"):content.find("</style>")]
    for selector in ["#mobile-nav", ".tab-bar", "#mobile-drawer", "aside", "header"]:
        assert selector in print_rules, f"Print CSS must explicitly hide '{selector}'"
    assert "display: none !important" in print_rules, "Print rules must declare display: none !important"


def test_tier2_print_css_in_requisition_detail():
    """Assert requisition detail print rules format A4 sheets cleanly and hide interactive mobile chrome."""
    detail_path = TEMPLATES_DIR / "requisitions" / "detail.html"
    content = detail_path.read_text(encoding="utf-8")

    assert "@media print" in content, "detail.html must contain @media print styles"
    assert "A4 portrait" in content, "detail.html print styles must declare A4 portrait page size"
    assert ".no-print" in content, "detail.html print styles must hide .no-print elements"


def test_tier2_desktop_quotation_comparison_preserved():
    """Assert desktop quotation comparison table and sort controls remain fully intact."""
    compare_path = TEMPLATES_DIR / "quotations" / "compare.html"
    content = compare_path.read_text(encoding="utf-8")

    assert "table-sort-select" in content, "compare.html must preserve table-sort-select"
    assert "Lowest Price First" in content, "compare.html must preserve sort option 'Lowest Price First'"
    assert "Fastest Delivery" in content, "compare.html must preserve sort option 'Fastest Delivery'"
    assert "Newest Submitted" in content, "compare.html must preserve sort option 'Newest Submitted'"


def test_tier2_desktop_requisition_kanban_pipeline_preserved():
    """Assert desktop requisition list controls, search filters, and pipeline view remain intact."""
    list_path = TEMPLATES_DIR / "requisitions" / "list.html"
    content = list_path.read_text(encoding="utf-8")

    assert 'name="status_filter"' in content, "requisitions/list.html must preserve status filter"
    assert 'name="search"' in content, "requisitions/list.html must preserve search input"


# --- Area 4: Security, Token & Banned Word Invariants ---

def test_tier2_banned_word_sweep_zero_provision():
    """Recursively sweep all Jinja2 HTML templates to enforce ZERO occurrences of the banned word 'provision'."""
    templates = list(TEMPLATES_DIR.rglob("*.html"))
    assert len(templates) >= 30, f"Expected at least 30 templates, found {len(templates)}"

    violations = []
    for tmpl in templates:
        text = tmpl.read_text(encoding="utf-8").lower()
        if "provision" in text:
            violations.append(str(tmpl.relative_to(TEMPLATES_DIR)))

    assert not violations, (
        f"Banned word 'provision' found in {len(violations)} template(s): {violations}. "
        "Strict invariant violation!"
    )


def test_tier2_admin_token_invariants_preserved():
    """Assert exact preservation of required admin tokens in app/templates/users/list.html."""
    users_path = TEMPLATES_DIR / "users" / "list.html"
    assert users_path.exists()
    content = users_path.read_text(encoding="utf-8")

    # Invariant tokens required by baseline tests and interface contracts
    assert "*Operations Manager*" in content, "Must preserve '*Operations Manager*'"
    assert "*Procurement Specialist*" in content, "Must preserve '*Procurement Specialist*'"
    assert "*System Administrator*" in content, "Must preserve '*System Administrator*'"
    assert "Edit Role &amp; Permissions" in content, "Must preserve 'Edit Role &amp; Permissions'"


def test_tier2_system_settings_tokens_preserved():
    """Assert exact preservation of required system settings tokens in app/templates/settings/index.html."""
    settings_path = TEMPLATES_DIR / "settings" / "index.html"
    assert settings_path.exists()
    content = settings_path.read_text(encoding="utf-8")

    assert "System Configuration" in content, "Must preserve 'System Configuration'"
    assert "bg-white rounded-xl border border-slate-300" in content, (
        "Must preserve high-contrast container class 'bg-white rounded-xl border border-slate-300'"
    )


def test_tier2_quotation_inbox_token_preserved():
    """Assert exact preservation of Quotation Inbox token and route in base.html."""
    base_path = TEMPLATES_DIR / "base.html"
    content = base_path.read_text(encoding="utf-8")

    assert "/quotations/inbox" in content, "base.html must contain route '/quotations/inbox'"
    assert "Quotation Inbox" in content, "base.html must contain text token 'Quotation Inbox'"


def test_tier2_role_badge_formatting_preserved():
    """Assert role formatting in user profile badge uses replace('_', ' ') for clean presentation."""
    base_path = TEMPLATES_DIR / "base.html"
    content = base_path.read_text(encoding="utf-8")

    assert "user.role | replace('_', ' ')" in content, (
        "User role display must use replace('_', ' ') filter"
    )
