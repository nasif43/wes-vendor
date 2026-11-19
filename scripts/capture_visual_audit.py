import os
import shutil
import sqlite3
import subprocess
import time
from pathlib import Path
from playwright.sync_api import sync_playwright

SCREENSHOTS_DIR = Path("docs/screenshots")
MOBILE_DIR = SCREENSHOTS_DIR / "mobile"
DESKTOP_DIR = SCREENSHOTS_DIR / "desktop"
MOBILE_DIR.mkdir(parents=True, exist_ok=True)
DESKTOP_DIR.mkdir(parents=True, exist_ok=True)

ARTIFACT_DIR = Path("/home/muhts/.gemini/antigravity-cli/brain/e4981fde-5c73-44fa-86c2-55aa7470c48b/screenshots")
ARTIFACT_MOBILE = ARTIFACT_DIR / "mobile"
ARTIFACT_DESKTOP = ARTIFACT_DIR / "desktop"
ARTIFACT_MOBILE.mkdir(parents=True, exist_ok=True)
ARTIFACT_DESKTOP.mkdir(parents=True, exist_ok=True)

PORT = 8100
BASE_URL = f"http://127.0.0.1:{PORT}"

def setup_database():
    if os.path.exists("test_visual.db"):
        os.remove("test_visual.db")
    print("Seeding fresh test_visual.db...")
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
    # Reassign requisitions to admin so init_db() doesn't delete them
    cur.execute("UPDATE requisitions SET created_by = ?", (admin_id,))
    conn.commit()
    conn.close()
    print("Database seeded and admin credentials configured!")

def get_demo_ids():
    conn = sqlite3.connect("test_visual.db")
    cur = conn.cursor()
    draft_id = cur.execute("SELECT id FROM requisitions WHERE status='draft' LIMIT 1").fetchone()[0]
    in_progress_id = cur.execute("SELECT id FROM requisitions WHERE status='in_progress' LIMIT 1").fetchone()[0]
    submitted_id = cur.execute("SELECT id FROM requisitions WHERE status='submitted' LIMIT 1").fetchone()[0]
    received_id = cur.execute("SELECT id FROM requisitions WHERE status='received' LIMIT 1").fetchone()[0]
    vendor_id = cur.execute("SELECT id FROM vendors LIMIT 1").fetchone()[0]
    
    token_row = cur.execute("SELECT unique_link_token FROM requisition_vendors WHERE status='pending' LIMIT 1").fetchone()
    token = token_row[0] if token_row else None
    if not token:
        token_row = cur.execute("SELECT unique_link_token FROM requisition_vendors LIMIT 1").fetchone()
        token = token_row[0] if token_row else None
    conn.close()
    return {
        "draft_id": draft_id,
        "in_progress_id": in_progress_id,
        "compare_id": in_progress_id,
        "received_id": received_id,
        "vendor_id": vendor_id,
        "quote_token": token
    }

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
            print("Server is up and healthy on port 8100!")
            return proc
        except Exception:
            time.sleep(0.5)
    raise RuntimeError("Server failed to start on port 8100")

def run():
    setup_database()
    demo_ids = get_demo_ids()
    print("Loaded Demo IDs:", demo_ids)

    server_proc = start_server()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                executable_path="/usr/bin/brave-browser",
                args=["--headless", "--disable-gpu", "--no-sandbox"]
            )

            viewports = [
                ("desktop", {"width": 1440, "height": 900, "is_mobile": False, "has_touch": False}, DESKTOP_DIR),
                ("mobile", {"width": 393, "height": 852, "is_mobile": True, "has_touch": True, "device_scale_factor": 2}, MOBILE_DIR)
            ]

            for vp_name, vp_opts, out_dir in viewports:
                print(f"\n==================================================")
                print(f"--- Capturing {vp_name.upper()} Screens ({vp_opts['width']}x{vp_opts['height']}) ---")
                print(f"==================================================")
                context = browser.new_context(
                    viewport={"width": vp_opts["width"], "height": vp_opts["height"]},
                    is_mobile=vp_opts.get("is_mobile", False),
                    has_touch=vp_opts.get("has_touch", False),
                    device_scale_factor=vp_opts.get("device_scale_factor", 1)
                )
                page = context.new_page()

                # 1. Login Page
                page.goto(f"{BASE_URL}/auth/login", wait_until="networkidle")
                page.screenshot(path=str(out_dir / "01_login.png"), full_page=True)
                print("  [01] Login Page ->", out_dir / "01_login.png")

                # Perform Login
                page.fill("input[name='username']", "muhts")
                page.fill("input[name='password']", "pu55inboot$")
                page.click("button[type='submit']")
                page.wait_for_load_state("networkidle")
                time.sleep(1)
                print(f"  Authenticated! Current URL: {page.url} | Title: {page.title()}")

                # 2. Requisitions Pipeline / Dashboard
                page.goto(f"{BASE_URL}/requisitions", wait_until="networkidle")
                page.screenshot(path=str(out_dir / "02_requisitions_list.png"), full_page=True)
                print("  [02] Requisitions Pipeline ->", out_dir / "02_requisitions_list.png")

                # If mobile, capture Mobile Navigation Drawer open state
                if vp_name == "mobile":
                    drawer_btn = page.query_selector("#mobile-drawer-open")
                    if drawer_btn and drawer_btn.is_visible():
                        drawer_btn.click()
                        time.sleep(0.5)
                        page.screenshot(path=str(out_dir / "02b_mobile_drawer_open.png"))
                        print("  [02b] Mobile Slide-Over Drawer Open ->", out_dir / "02b_mobile_drawer_open.png")
                        close_btn = page.query_selector("#mobile-drawer-close")
                        if close_btn:
                            close_btn.click()
                            time.sleep(0.3)

                # 3. Requisition Detail (Draft View)
                page.goto(f"{BASE_URL}/requisitions/{demo_ids['draft_id']}", wait_until="networkidle")
                page.screenshot(path=str(out_dir / "03_requisition_detail_draft.png"), full_page=True)
                print("  [03] Requisition Detail (Draft) ->", out_dir / "03_requisition_detail_draft.png", f"({page.title()})")

                # 4. Requisition Detail (In Progress with Quotations)
                page.goto(f"{BASE_URL}/requisitions/{demo_ids['in_progress_id']}", wait_until="networkidle")
                page.screenshot(path=str(out_dir / "04_requisition_detail_in_progress.png"), full_page=True)
                print("  [04] Requisition Detail (In Progress) ->", out_dir / "04_requisition_detail_in_progress.png", f"({page.title()})")

                # 5. Quotation Comparison Matrix & Cards
                page.goto(f"{BASE_URL}/quotations/compare/{demo_ids['compare_id']}", wait_until="networkidle")
                page.screenshot(path=str(out_dir / "05_quotation_comparison.png"), full_page=True)
                print("  [05] Quotation Comparison Table/Cards ->", out_dir / "05_quotation_comparison.png", f"({page.title()})")

                # 6. Requisition Create Form
                page.goto(f"{BASE_URL}/requisitions/new", wait_until="networkidle")
                page.screenshot(path=str(out_dir / "06_requisition_create.png"), full_page=True)
                print("  [06] Requisition Create Form ->", out_dir / "06_requisition_create.png")

                # 7. Cash Purchases List
                page.goto(f"{BASE_URL}/cash-purchases", wait_until="networkidle")
                page.screenshot(path=str(out_dir / "07_cash_purchases_list.png"), full_page=True)
                print("  [07] Cash Purchases List ->", out_dir / "07_cash_purchases_list.png")

                # 8. Cash Purchase Entry Form
                page.goto(f"{BASE_URL}/cash-purchases/new", wait_until="networkidle")
                page.screenshot(path=str(out_dir / "08_cash_purchase_create.png"), full_page=True)
                print("  [08] Cash Purchase Entry ->", out_dir / "08_cash_purchase_create.png")

                # 9. QC Receiving Inspection Screen
                page.goto(f"{BASE_URL}/requisitions/{demo_ids['received_id']}/receive", wait_until="networkidle")
                page.screenshot(path=str(out_dir / "09_qc_receiving.png"), full_page=True)
                print("  [09] QC Receiving Inspection ->", out_dir / "09_qc_receiving.png", f"({page.title()})")

                # 10. Vendors Directory
                page.goto(f"{BASE_URL}/vendors", wait_until="networkidle")
                page.screenshot(path=str(out_dir / "10_vendors_list.png"), full_page=True)
                print("  [10] Vendors Directory ->", out_dir / "10_vendors_list.png")

                # 11. Vendor Create Screen
                page.goto(f"{BASE_URL}/vendors/new", wait_until="networkidle")
                page.screenshot(path=str(out_dir / "11_vendor_create.png"), full_page=True)
                print("  [11] Vendor Create Form ->", out_dir / "11_vendor_create.png")

                # 12. Vendor Detail View
                page.goto(f"{BASE_URL}/vendors/{demo_ids['vendor_id']}", wait_until="networkidle")
                page.screenshot(path=str(out_dir / "12_vendor_detail.png"), full_page=True)
                print("  [12] Vendor Detail ->", out_dir / "12_vendor_detail.png")

                # 13. Users & Permissions Page
                page.goto(f"{BASE_URL}/users", wait_until="networkidle")
                page.screenshot(path=str(out_dir / "13_users_list.png"), full_page=True)
                print("  [13] Users & Permissions ->", out_dir / "13_users_list.png")

                # 14. System Settings
                page.goto(f"{BASE_URL}/settings", wait_until="networkidle")
                page.screenshot(path=str(out_dir / "14_system_settings.png"), full_page=True)
                print("  [14] System Settings ->", out_dir / "14_system_settings.png")

                # 15. Vendor Quotation Submission Form (Public Link)
                if demo_ids.get("quote_token"):
                    page.goto(f"{BASE_URL}/vendor-quote/{demo_ids['quote_token']}", wait_until="networkidle")
                    page.screenshot(path=str(out_dir / "15_vendor_quote_submission.png"), full_page=True)
                    print("  [15] Vendor Quote Submission Form ->", out_dir / "15_vendor_quote_submission.png")

                context.close()

            browser.close()
            print("\nAll visual audit screenshots successfully captured with Brave Browser!")

            # Copy to artifacts directory
            for f in MOBILE_DIR.glob("*.png"):
                shutil.copy2(f, ARTIFACT_MOBILE / f.name)
            for f in DESKTOP_DIR.glob("*.png"):
                shutil.copy2(f, ARTIFACT_DESKTOP / f.name)
            print(f"Screenshots synced to artifact directory: {ARTIFACT_DIR}")

    finally:
        server_proc.terminate()
        server_proc.wait()
        if os.path.exists("test_visual.db"):
            os.remove("test_visual.db")
        print("Server terminated cleanly on port 8100 and test_visual.db removed.")

if __name__ == "__main__":
    run()
