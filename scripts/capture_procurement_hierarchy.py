import os
import sqlite3
import subprocess
import time
from pathlib import Path
from playwright.sync_api import sync_playwright

ARTIFACT_DIR = Path("/home/muhts/.gemini/antigravity-cli/brain/e4981fde-5c73-44fa-86c2-55aa7470c48b/screenshots/hierarchy")
ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)

PORT = 8105
BASE_URL = f"http://127.0.0.1:{PORT}"

def setup_database():
    if os.path.exists("test_visual.db"):
        os.remove("test_visual.db")
    print("Seeding test_visual.db...")
    env = os.environ.copy()
    env["DATABASE_URL"] = "sqlite+aiosqlite:///./test_visual.db"
    res = subprocess.run(["./.venv/bin/python3", "-m", "scripts.seed"], env=env, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"Seed failed: {res.stderr}")
    
    from app.auth.security import hash_password
    conn = sqlite3.connect("test_visual.db")
    cur = conn.cursor()
    pwhash = hash_password("pu55inboot$")
    admin_row = cur.execute("SELECT id FROM user_profiles WHERE email = 'admin@wenerbd.com'").fetchone()
    admin_id = admin_row[0]
    cur.execute("UPDATE user_profiles SET username = 'muhts', password_hash = ?, is_active = 1 WHERE id = ?", (pwhash, admin_id))
    
    # Add Procurement Manager (Farhana) and Procurement Executive (Kamal) demo users
    cur.execute("""
        INSERT INTO user_profiles (id, email, username, password_hash, full_name, role, can_view_quotations, can_do_qc, can_view_all_requisitions, is_management, is_active, created_at, updated_at)
        VALUES ('pm-user-1', 'farhana.manager@wenerbd.cloud', 'farhana.pm', ?, 'Farhana Rahman', 'procurement_manager', 0, 0, 1, 0, 1, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
    """, (pwhash,))
    
    cur.execute("""
        INSERT INTO user_profiles (id, email, username, password_hash, full_name, role, can_view_quotations, can_do_qc, can_view_all_requisitions, is_management, is_active, created_at, updated_at)
        VALUES ('pe-user-1', 'kamal.exec@wenerbd.cloud', 'kamal.pe', ?, 'Kamal Hossain', 'procurement', 0, 0, 0, 0, 1, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
    """, (pwhash,))

    # Give Kamal some requisitions, Farhana sees all
    cur.execute("UPDATE requisitions SET created_by = 'pe-user-1' WHERE id IN (SELECT id FROM requisitions LIMIT 6)")
    cur.execute("UPDATE requisitions SET created_by = ? WHERE created_by != 'pe-user-1'", (admin_id,))
    
    # Ensure one in_progress requisition has a mix of submitted & pending quotes for the progress indicator
    in_prog_req = cur.execute("SELECT id FROM requisitions WHERE status = 'in_progress' LIMIT 1").fetchone()
    if in_prog_req:
        rv_rows = cur.execute("SELECT id FROM requisition_vendors WHERE requisition_id = ?", (in_prog_req[0],)).fetchall()
        if len(rv_rows) >= 2:
            # Delete quotation for the second vendor to make it pending
            cur.execute("DELETE FROM quotations WHERE requisition_vendor_id = ?", (rv_rows[1][0],))
            cur.execute("UPDATE requisition_vendors SET status = 'pending' WHERE id = ?", (rv_rows[1][0],))

    conn.commit()
    conn.close()
    print("Demo hierarchy users & requisitions configured!")

def start_server():
    env = os.environ.copy()
    env["DATABASE_URL"] = "sqlite+aiosqlite:///./test_visual.db"
    env["PORT"] = str(PORT)
    env["HOST"] = "127.0.0.1"
    
    proc = subprocess.Popen(
        ["./.venv/bin/python3", "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(PORT)],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    for _ in range(30):
        try:
            import urllib.request
            urllib.request.urlopen(f"{BASE_URL}/health")
            print(f"Server is up and healthy on port {PORT}!")
            return proc
        except Exception:
            time.sleep(0.5)
    raise RuntimeError(f"Server failed to start on port {PORT}")

def run():
    setup_database()
    server_proc = start_server()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                executable_path="/usr/bin/brave-browser",
                args=["--headless", "--disable-gpu", "--no-sandbox"]
            )

            # ────────────────────────────────────────────────────────────
            # 1. ADMIN USER MANAGEMENT & SETTINGS VIEWS
            # ────────────────────────────────────────────────────────────
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.goto(f"{BASE_URL}/auth/login")
            page.fill('input[name="username"]', "muhts")
            page.fill('input[name="password"]', "pu55inboot$")
            page.click('button[type="submit"]')
            page.wait_for_load_state("networkidle")

            # Capture Desktop Users List
            page.goto(f"{BASE_URL}/users")
            page.wait_for_load_state("networkidle")
            page.screenshot(path=str(ARTIFACT_DIR / "desktop_01_users_list_hierarchy.png"), full_page=True)
            print("Captured desktop_01_users_list_hierarchy.png")

            # Open New User Form on Desktop
            page.click('#btn-toggle-new-user')
            page.wait_for_timeout(300)
            page.screenshot(path=str(ARTIFACT_DIR / "desktop_02_new_user_roles_selector.png"), full_page=False)
            print("Captured desktop_02_new_user_roles_selector.png")

            # Open Permissions Modal on Kamal Hossain (Procurement Executive)
            page.click('button:has-text("Edit Role") >> nth=0')
            page.wait_for_timeout(300)
            page.screenshot(path=str(ARTIFACT_DIR / "desktop_03_edit_role_modal.png"), full_page=False)
            print("Captured desktop_03_edit_role_modal.png")

            # Settings Page with Hierarchy Note
            page.goto(f"{BASE_URL}/settings")
            page.wait_for_load_state("networkidle")
            page.screenshot(path=str(ARTIFACT_DIR / "desktop_04_settings_cc_hierarchy.png"), full_page=True)
            print("Captured desktop_04_settings_cc_hierarchy.png")
            page.close()

            # ────────────────────────────────────────────────────────────
            # 2. PROCUREMENT REQUISITIONS & QUOTATION INBOX (DESKTOP)
            # ────────────────────────────────────────────────────────────
            proc_page = browser.new_page(viewport={"width": 1440, "height": 900})
            proc_page.goto(f"{BASE_URL}/auth/login")
            proc_page.fill('input[name="username"]', "farhana.pm")
            proc_page.fill('input[name="password"]', "pu55inboot$")
            proc_page.click('button[type="submit"]')
            proc_page.wait_for_load_state("networkidle")

            # Requisitions list default (in_progress active filter)
            proc_page.goto(f"{BASE_URL}/requisitions")
            proc_page.wait_for_load_state("networkidle")
            proc_page.screenshot(path=str(ARTIFACT_DIR / "desktop_05_procurement_requisitions_active_default.png"), full_page=True)
            print("Captured desktop_05_procurement_requisitions_active_default.png")

            # Requisitions list with All Statuses selected
            proc_page.goto(f"{BASE_URL}/requisitions?status=all")
            proc_page.wait_for_load_state("networkidle")
            proc_page.screenshot(path=str(ARTIFACT_DIR / "desktop_06_procurement_requisitions_all_statuses.png"), full_page=True)
            print("Captured desktop_06_procurement_requisitions_all_statuses.png")

            # Quotation Status Inbox (Blind status tracking without prices)
            proc_page.goto(f"{BASE_URL}/quotations/inbox")
            proc_page.wait_for_load_state("networkidle")
            proc_page.screenshot(path=str(ARTIFACT_DIR / "desktop_07_quotation_status_inbox_blind.png"), full_page=True)
            print("Captured desktop_07_quotation_status_inbox_blind.png")
            proc_page.close()

            # ────────────────────────────────────────────────────────────
            # 3. MOBILE VIEWS (iPhone 14 style: 393x852)
            # ────────────────────────────────────────────────────────────
            mobile_page = browser.new_page(
                viewport={"width": 393, "height": 852},
                is_mobile=True,
                has_touch=True,
                device_scale_factor=2
            )
            # Admin mobile users list
            mobile_page.goto(f"{BASE_URL}/auth/login")
            mobile_page.fill('input[name="username"]', "muhts")
            mobile_page.fill('input[name="password"]', "pu55inboot$")
            mobile_page.click('button[type="submit"]')
            mobile_page.wait_for_load_state("networkidle")

            mobile_page.goto(f"{BASE_URL}/users")
            mobile_page.wait_for_load_state("networkidle")
            mobile_page.screenshot(path=str(ARTIFACT_DIR / "mobile_01_users_list_hierarchy.png"), full_page=False)
            print("Captured mobile_01_users_list_hierarchy.png")

            mobile_page.click('#btn-toggle-new-user')
            mobile_page.wait_for_timeout(300)
            mobile_page.screenshot(path=str(ARTIFACT_DIR / "mobile_02_new_user_roles_selector.png"), full_page=False)
            print("Captured mobile_02_new_user_roles_selector.png")

            # Now login as procurement manager on mobile
            mobile_page.goto(f"{BASE_URL}/auth/logout")
            mobile_page.wait_for_load_state("networkidle")
            mobile_page.goto(f"{BASE_URL}/auth/login")
            mobile_page.fill('input[name="username"]', "farhana.pm")
            mobile_page.fill('input[name="password"]', "pu55inboot$")
            mobile_page.click('button[type="submit"]')
            mobile_page.wait_for_load_state("networkidle")

            # Mobile Requisitions default active
            mobile_page.goto(f"{BASE_URL}/requisitions")
            mobile_page.wait_for_load_state("networkidle")
            mobile_page.screenshot(path=str(ARTIFACT_DIR / "mobile_05_procurement_requisitions_active_default.png"), full_page=False)
            print("Captured mobile_05_procurement_requisitions_active_default.png")

            # Mobile Quotation Status Inbox
            mobile_page.goto(f"{BASE_URL}/quotations/inbox")
            mobile_page.wait_for_load_state("networkidle")
            mobile_page.screenshot(path=str(ARTIFACT_DIR / "mobile_06_quotation_status_inbox_blind.png"), full_page=False)
            print("Captured mobile_06_quotation_status_inbox_blind.png")

            mobile_page.close()
            browser.close()
    finally:
        server_proc.terminate()
        server_proc.wait()
        if os.path.exists("test_visual.db"):
            os.remove("test_visual.db")
        print("Server stopped and test_visual.db cleaned up.")

if __name__ == "__main__":
    run()
