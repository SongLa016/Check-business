import sys
import os
import json
import time
from playwright.sync_api import sync_playwright

EDGE_EXECUTABLE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PROFILES_DIR = os.path.join(BASE_DIR, "profiles")
DATA_FILE = os.path.join(BASE_DIR, "data", "accounts.json")

def update_account_status(account_id: str, status: str, label: str, color: str, details: str):
    try:
        if not os.path.exists(DATA_FILE):
            return
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            accounts = json.load(f)
        
        updated = False
        for a in accounts:
            if a.get("id") == account_id:
                a["status"] = status
                a["status_label"] = label
                a["badge_color"] = color
                a["details"] = details
                a["last_checked"] = time.strftime("%Y-%m-%d %H:%M:%S")
                updated = True
                break
        
        if updated:
            with open(DATA_FILE, "w", encoding="utf-8") as f:
                json.dump(accounts, f, ensure_ascii=False, indent=2)
            print(f"[STATUS UPDATED] {account_id} -> {label}")
    except Exception as e:
        print(f"Error updating status: {e}")

def main():
    if len(sys.argv) < 2:
        print("Usage: launch_browser.py <json_account_data>")
        return

    raw_data = sys.argv[1]
    try:
        data = json.loads(raw_data)
    except Exception as e:
        print(f"Error parsing json: {e}")
        return

    account_id = data.get("id", "temp")
    email = data.get("account", "")
    password = data.get("password", "")
    totp = data.get("live_totp", {}).get("code", "")
    link = data.get("link", "https://chatgpt.com/auth/login")

    profile_path = os.path.join(PROFILES_DIR, f"profile_{account_id}")
    os.makedirs(profile_path, exist_ok=True)

    print(f"Launching isolated browser for {email}...")

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=profile_path,
            channel="msedge" if os.path.exists(EDGE_EXECUTABLE) else None,
            executable_path=EDGE_EXECUTABLE if os.path.exists(EDGE_EXECUTABLE) else None,
            headless=False,
            viewport={"width": 1280, "height": 850},
            args=[
                "--disable-blink-features=AutomationControlled",
                "--start-maximized"
            ]
        )

        page = context.pages[0] if context.pages else context.new_page()

        # Navigate to the link
        try:
            page.goto(link, timeout=45000)
        except Exception as ex:
            print(f"Navigation warning: {ex}")

        # Inject helper bar
        def inject_helper(status_msg="Đang kiểm tra..."):
            helper_script = f"""
            (() => {{
                let bar = document.getElementById('sheerid-helper-bar');
                if (!bar) {{
                    bar = document.createElement('div');
                    bar.id = 'sheerid-helper-bar';
                    bar.style.position = 'fixed';
                    bar.style.bottom = '16px';
                    bar.style.right = '16px';
                    bar.style.zIndex = '9999999';
                    bar.style.background = '#0f172a';
                    bar.style.color = '#f8fafc';
                    bar.style.padding = '10px 14px';
                    bar.style.borderRadius = '12px';
                    bar.style.boxShadow = '0 10px 30px rgba(0,0,0,0.6)';
                    bar.style.fontFamily = 'system-ui, sans-serif';
                    bar.style.fontSize = '12px';
                    bar.style.border = '1px solid #334155';
                    bar.style.display = 'flex';
                    bar.style.gap = '8px';
                    bar.style.alignItems = 'center';
                    document.body.appendChild(bar);
                }}

                bar.innerHTML = `
                    <span style="font-weight:700; color:#38bdf8;">ChatGPT Assist:</span>
                    <button id="copy-email" style="background:#3b82f6;color:white;border:none;padding:5px 9px;border-radius:6px;cursor:pointer;font-weight:600;">Copy Email</button>
                    <button id="copy-pass" style="background:#6366f1;color:white;border:none;padding:5px 9px;border-radius:6px;cursor:pointer;font-weight:600;">Copy Pass</button>
                    <button id="copy-totp" style="background:#10b981;color:white;border:none;padding:5px 9px;border-radius:6px;cursor:pointer;font-weight:600;">Copy 2FA ({totp})</button>
                    <span id="helper-status" style="margin-left:6px;padding:3px 8px;border-radius:6px;background:#1e293b;border:1px solid #475569;font-weight:600;">{status_msg}</span>
                `;

                document.getElementById('copy-email').onclick = () => {{
                    navigator.clipboard.writeText('{email}');
                }};
                document.getElementById('copy-pass').onclick = () => {{
                    navigator.clipboard.writeText('{password}');
                }};
                document.getElementById('copy-totp').onclick = () => {{
                    navigator.clipboard.writeText('{totp}');
                }};
            }})();
            """
            try:
                page.evaluate(helper_script)
            except Exception:
                pass

        inject_helper()

        # Monitoring loop while browser is open
        last_status = None
        try:
            while context.pages:
                cur_url = page.url.lower()
                
                # Check for Claimed / Disqualified condition
                if "use-cases/students" in cur_url:
                    if last_status != "claimed":
                        last_status = "claimed"
                        update_account_status(
                            account_id,
                            "claimed",
                            "Đã nhận ưu đãi rồi (Loại)",
                            "red",
                            "URL https://chatgpt.com/use-cases/students/ (Đã nhận gói sinh viên)"
                        )
                        inject_helper("🔴 ĐÃ NHẬN ƯU ĐÃI (LOẠI)")

                else:
                    try:
                        content = page.content().lower()
                        if "you've already claimed this offer" in content or "your student offer is active on your account" in content:
                            if last_status != "claimed":
                                last_status = "claimed"
                                update_account_status(
                                    account_id,
                                    "claimed",
                                    "Đã nhận ưu đãi rồi (Loại)",
                                    "red",
                                    "Màn hình báo: You've already claimed this offer"
                                )
                                inject_helper("🔴 ĐÃ NHẬN ƯU ĐÃI (LOẠI)")

                        elif "sheerid.com/verify" in cur_url or "verify your student status" in content:
                            if last_status != "eligible":
                                last_status = "eligible"
                                update_account_status(
                                    account_id,
                                    "eligible",
                                    "Còn xác minh được",
                                    "green",
                                    "Trang xác minh SheerID sinh viên còn mở"
                                )
                                inject_helper("🟢 CÒN XÁC MINH ĐƯỢC")
                    except Exception:
                        pass

                time.sleep(1.5)
        except Exception:
            pass

if __name__ == "__main__":
    main()
