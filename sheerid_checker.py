import re
import os
import time
import json
import uuid
import shutil
import urllib.request
import urllib.error
from typing import Dict, Any, Optional
import email.utils
import pyotp
from playwright.sync_api import sync_playwright

_SERVER_TIME_CACHE = {"offset": 0.0, "fetched_at": 0.0}


def get_server_time_offset(force: bool = False) -> float:
    """Return (server_epoch - local_epoch) in seconds using OpenAI's HTTP Date header."""
    now = time.monotonic()
    if not force and _SERVER_TIME_CACHE["fetched_at"] and (now - _SERVER_TIME_CACHE["fetched_at"] < 600):
        return _SERVER_TIME_CACHE["offset"]
    for url in ("https://auth.openai.com/", "https://chatgpt.com/"):
        date_hdr = None
        req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "Mozilla/5.0"})
        local_before = time.time()
        try:
            with urllib.request.urlopen(req, timeout=4) as res:
                date_hdr = res.headers.get("Date")
        except urllib.error.HTTPError as exc:
            date_hdr = exc.headers.get("Date") if exc.headers else None
        except Exception:
            continue
        local_after = time.time()
        if date_hdr:
            parsed = email.utils.parsedate_tz(date_hdr)
            if parsed is not None:
                server_ts = float(email.utils.mktime_tz(parsed))
                local_mid = (local_before + local_after) / 2.0
                _SERVER_TIME_CACHE["offset"] = server_ts - local_mid
                _SERVER_TIME_CACHE["fetched_at"] = now
                return _SERVER_TIME_CACHE["offset"]
    _SERVER_TIME_CACHE["fetched_at"] = now
    return _SERVER_TIME_CACHE["offset"]

SHEERID_API_BASE = "https://services.sheerid.com/rest/v2/verification"
EDGE_EXECUTABLE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SCREENSHOTS_DIR = os.path.join(BASE_DIR, "screenshots")

os.makedirs(SCREENSHOTS_DIR, exist_ok=True)

def normalize_text(text: str) -> str:
    """Normalize apostrophes, quotes, and whitespace to standard ASCII lowercase."""
    if not text:
        return ""
    return (
        text.lower()
        .replace("’", "'")
        .replace("‘", "'")
        .replace("`", "'")
        .replace("“", '"')
        .replace("”", '"')
    )

def safe_get_visible_text(page, retries: int = 5, delay: float = 1.0) -> str:
    """Safely get VISIBLE inner text of document body without crashing during active navigation."""
    for _ in range(retries):
        try:
            txt = page.evaluate("() => document.body ? (document.body.innerText || '') : ''")
            if txt:
                return normalize_text(txt)
        except Exception:
            time.sleep(delay)
    return ""

def safe_get_content(page, retries: int = 5, delay: float = 1.0) -> str:
    """Safely get page content without crashing during active navigation."""
    for _ in range(retries):
        try:
            return normalize_text(page.content())
        except Exception:
            time.sleep(delay)
    return ""

def safe_get_url(page) -> str:
    """Safely get current page URL."""
    try:
        return (page.url or "").lower()
    except Exception:
        return ""

def safe_get_title(page) -> str:
    """Safely get current page title."""
    try:
        return normalize_text(page.title() or "")
    except Exception:
        return ""

def safe_screenshot(page, path: str) -> bool:
    """Safely take screenshot."""
    try:
        page.screenshot(path=path)
        return True
    except Exception:
        return False

def is_loading_student_screen(text: str) -> bool:
    """
    Check if visible page text is in the LOADING / INTERMEDIATE state (ẢNH 1).
    E.g. "Verifying your student status. This may take a minute. Please keep this page open."
    This is NOT a final result! Must wait for it to finish.
    """
    txt = normalize_text(text)
    if "verifying your student status" in txt:
        return True
    if "this may take a minute" in txt and "please keep this page open" in txt:
        return True
    return False

def is_claimed_url_or_text(url: str, text: str = "") -> bool:
    """
    Check if URL or visible text indicates the student offer is already claimed (LOẠI BỎ).
    NEVER returns True if the page is still spinning on "Verifying your student status"!
    """
    txt_lower = normalize_text(text)
    url_lower = normalize_text(url)

    # If still spinning on the loading screen, NOT claimed yet!
    if is_loading_student_screen(txt_lower):
        return False

    if "use-cases/students" in url_lower:
        return True

    claimed_phrases = [
        "you've already claimed this offer",
        "already claimed this offer",
        "your student offer is active on your account",
        "student offer is active",
        "offer is active on your account",
        "already redeemed this offer",
        "you have already claimed"
    ]

    for phrase in claimed_phrases:
        if phrase in txt_lower:
            return True

    return False

# Backward compatibility alias
is_claimed_url_or_content = is_claimed_url_or_text

def is_eligible_url_or_text(url: str, text: str = "", title: str = "") -> bool:
    """
    STRICT CHECK FOR ĐẠT YÊU CẦU:
    Chỉ công nhận ĐẠT YÊU CẦU khi hiển thị đúng 1 trong 2 Cấu Trúc sau:

    CẤU TRÚC 1 (Ảnh 1):
    - "We couldn't verify your eligibility"
    - "We couldn't confirm that you're eligible for the student offer"
    - Nút: "Try again" + "Contact support"

    CẤU TRÚC 2 (Ảnh 2):
    - "Study. Build. Launch."
    - "Get 4 months of ChatGPT Work on us" / "Get 4 months of ChatGPT"
    - "This offer will be applied to your ChatGPT account"
    - "Verify your student status to claim"

    Mọi trạng thái khác (đang quay vòng xoay "Verifying your student status", đang tải trang)
    BẮT BUỘC PHẢI TIẾP TỤC CHỜ LOAD XONG HẲN mới được chốt kết quả!
    """
    txt_lower = normalize_text(text)
    url_lower = normalize_text(url)

    # 1. Loading screen tuyệt đối KHÔNG tính là Đạt (phải chờ load xong hẳn)
    if is_loading_student_screen(txt_lower):
        return False

    # 2. Claimed screen là LOẠI!
    if is_claimed_url_or_text(url_lower, txt_lower):
        return False

    # 3. KIỂM TRA CẤU TRÚC 1 (Ảnh 1):
    if "couldn't verify your eligibility" in txt_lower:
        return True
    if "couldn't confirm that you're eligible" in txt_lower:
        return True
    if "we couldn't verify" in txt_lower and "try again" in txt_lower:
        return True
    if "try again" in txt_lower and "contact support" in txt_lower and ("student" in txt_lower or "eligible" in txt_lower):
        return True

    # 4. KIỂM TRA CẤU TRÚC 2 (Ảnh 2):
    # "Study. Build. Launch. Get 4 months of ChatGPT Work on us."
    if "study. build. launch" in txt_lower:
        return True
    if "get 4 months of chatgpt" in txt_lower:
        return True
    if "this offer will be applied to your chatgpt account" in txt_lower:
        return True
    if "verify your student status to claim" in txt_lower and ("4 months" in txt_lower or "college students" in txt_lower or "chatgpt" in txt_lower):
        return True
    if "an $80 value for eligible" in txt_lower:
        return True

    # 5. Link form SheerID trực tiếp
    if "services.sheerid.com/verify" in url_lower:
        return True

    return False

# Backward compatibility alias
is_eligible_url_or_content = is_eligible_url_or_text

def extract_sheerid_id(url: str) -> Optional[str]:
    """Extract verificationId from SheerID URL or parameters."""
    if not url:
        return None
    url = url.strip()

    param_match = re.search(r'verificationId=([a-zA-Z0-9\-]+)', url, re.IGNORECASE)
    if param_match:
        return param_match.group(1)

    path_match = re.search(r'sheerid\.com/verify/([a-zA-Z0-9\-]+)', url, re.IGNORECASE)
    if path_match:
        val = path_match.group(1)
        if len(val) >= 16:
            return val

    if re.match(r'^[a-fA-F0-9]{24}$', url) or re.match(r'^[a-fA-F0-9\-]{36}$', url):
        return url

    return None

def check_sheerid_api(verification_id: str) -> Dict[str, Any]:
    """Query SheerID REST API for fast status (< 300ms)."""
    url = f"{SHEERID_API_BASE}/{verification_id}"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Accept": "application/json"
    }
    
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=8) as res:
            data = json.loads(res.read().decode('utf-8'))
            current_step = data.get("currentStep", "")
            error_ids = data.get("errorIds", []) or []
            redirect_url = data.get("redirectUrl", "") or ""

            if is_claimed_url_or_content(redirect_url):
                return {
                    "status": "claimed",
                    "status_label": "Đã nhận ưu đãi rồi (Loại)",
                    "badge_color": "red",
                    "step": "already_claimed",
                    "details": "Chuyển hướng đến use-cases/students (Đã nhận)",
                    "raw": data
                }
            
            if current_step in ("collectStudentPersonalInfo", "collectPersonalInfo", "docUpload"):
                return {
                    "status": "eligible",
                    "status_label": "ĐẠT YÊU CẦU (Form SheerID)",
                    "badge_color": "green",
                    "step": current_step,
                    "details": "Link SheerID còn mới, sẵn sàng nhập thông tin",
                    "raw": data
                }
            elif current_step == "success":
                return {
                    "status": "claimed",
                    "status_label": "Đã nhận ưu đãi rồi (Loại)",
                    "badge_color": "red",
                    "step": current_step,
                    "details": "Tài khoản đã hoàn tất xác thực sinh viên",
                    "raw": data
                }
            elif current_step == "error" or error_ids:
                err_str = ", ".join(error_ids) if error_ids else "Lỗi không xác định"
                if any(k in err_str.lower() for k in ["already", "claimed", "limit", "redeemed"]):
                    return {
                        "status": "claimed",
                        "status_label": "Đã nhận ưu đãi rồi (Loại)",
                        "badge_color": "red",
                        "step": "already_claimed",
                        "details": f"SheerID: Đã nhận hoặc hết lượt ({err_str})",
                        "raw": data
                    }
                return {
                    "status": "expired",
                    "status_label": f"Hết hạn / Lỗi ({err_str})",
                    "badge_color": "gray",
                    "step": current_step,
                    "details": f"SheerID báo lỗi: {err_str}",
                    "raw": data
                }
            else:
                return {
                    "status": "unknown",
                    "status_label": f"Trạng thái: {current_step}",
                    "badge_color": "gray",
                    "step": current_step,
                    "details": "Trạng thái khác từ SheerID",
                    "raw": data
                }
    except Exception as ex:
        return {
            "status": "error",
            "status_label": "Lỗi kết nối",
            "badge_color": "red",
            "step": "network_error",
            "details": str(ex)
        }

def auto_login_and_check(account: Dict[str, Any], headless: bool = False, timeout_sec: int = 40) -> Dict[str, Any]:
    """
    Automated Login & Check engine:
    1. Launches fresh, isolated browser context.
    2. Navigates to student link.
    3. Fills Email, Password, and TOTP 2FA.
    4. WAITS UNTIL 'Verifying your student status' COMPLETELY FINISHES (up to 60s)!
    5. ONLY marks ĐẠT YÊU CẦU if the final screen is Ảnh 2: 'We couldn't verify your eligibility'.
    6. ONLY marks LOẠI BỎ if the final screen is 'You've already claimed this offer' / 'use-cases/students'.
    """
    email = account.get("account", "").strip()
    password = account.get("password", "").strip()
    two_fa = account.get("two_fa", "").strip()
    link = account.get("link", "").strip() or "https://chatgpt.com/students/2026"
    account_id = account.get("id", f"acc_{uuid.uuid4().hex[:8]}")

    screenshot_filename = f"{account_id}.png"
    screenshot_path = os.path.join(SCREENSHOTS_DIR, screenshot_filename)

    # 1. Fast check if link is already use-cases/students
    if is_claimed_url_or_content(link):
        return {
            "status": "claimed",
            "status_label": "Đã nhận ưu đãi rồi (Loại)",
            "badge_color": "red",
            "step": "already_claimed",
            "details": "Đường link use-cases/students (Đã nhận)",
            "screenshot": None
        }

    browser = None
    context = None
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                channel="msedge" if os.path.exists(EDGE_EXECUTABLE) else None,
                executable_path=EDGE_EXECUTABLE if os.path.exists(EDGE_EXECUTABLE) else None,
                headless=headless,
                args=[
                    "--disable-blink-features=AutomationControlled",
                    "--no-sandbox",
                    "--disable-dev-shm-usage"
                ]
            )

            context = browser.new_context(
                viewport={"width": 1280, "height": 850},
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36 Edg/124.0.0.0"
            )

            page = context.new_page()

            # Navigate to student link
            try:
                page.goto(link, timeout=25000, wait_until="domcontentloaded")
                time.sleep(3.0)
            except Exception:
                pass

            cur_url = safe_get_url(page)
            cur_content = safe_get_content(page)
            cur_title = safe_get_title(page)

            # Check Cloudflare Turnstile block
            if "just a moment..." in cur_title or "performing security verification" in cur_content:
                safe_screenshot(page, screenshot_path)
                return {
                    "status": "cloudflare_blocked",
                    "status_label": "Vướng bảo mật Cloudflare",
                    "badge_color": "orange",
                    "step": "cloudflare",
                    "details": "Cloudflare Turnstile yêu cầu xác minh bảo mật",
                    "screenshot": screenshot_filename
                }

            # Handle Login Flow
            # A. Landing page log in button
            try:
                login_btn = page.query_selector('button:has-text("Log in"), a[href*="/login"], [data-testid="login-button"]')
                if login_btn:
                    login_btn.click()
                    time.sleep(2.5)
            except Exception:
                pass

            # B. Fill Email
            try:
                email_input = page.query_selector('input[type="email"], input[name="email"]')
                if email_input:
                    email_input.fill(email)
                    time.sleep(0.5)
                    email_input.press("Enter")
                    time.sleep(3.5)
            except Exception:
                pass

            # Check Email error
            try:
                err_box = page.query_selector('.error, [data-testid="error-message"]')
                if err_box and err_box.inner_text().strip():
                    txt = err_box.inner_text().strip()
                    if any(w in txt.lower() for w in ["wrong email", "user not found", "không tìm thấy"]):
                        safe_screenshot(page, screenshot_path)
                        return {
                            "status": "login_error",
                            "status_label": f"Lỗi Email: {txt}",
                            "badge_color": "orange",
                            "step": "email_error",
                            "details": txt,
                            "screenshot": screenshot_filename
                        }
            except Exception:
                pass

            # C. Fill Password
            try:
                pwd_input = page.query_selector('input[type="password"]')
                if pwd_input:
                    pwd_input.fill(password)
                    time.sleep(0.5)
                    pwd_input.press("Enter")
                    time.sleep(4.0)
            except Exception:
                pass

            # Check wrong password
            cur_content = safe_get_content(page)
            if "wrong email or password" in cur_content or "incorrect password" in cur_content or "mật khẩu không đúng" in cur_content:
                safe_screenshot(page, screenshot_path)
                return {
                    "status": "login_error",
                    "status_label": "Sai mật khẩu",
                    "badge_color": "orange",
                    "step": "wrong_password",
                    "details": "ChatGPT báo sai email hoặc mật khẩu",
                    "screenshot": screenshot_filename
                }

            # D. Fill 2FA TOTP (with smart window timing & auto-retry on 'Incorrect code')
            try:
                totp_input = page.query_selector('input[name="code"], input[autocomplete="one-time-code"], input[type="text"]')
                if totp_input and two_fa:
                    now_ts = int(time.time())
                    cycle_rem = 30 - (now_ts % 30)
                    if cycle_rem < 4:
                        time.sleep(cycle_rem + 1)

                    totp_val = get_totp_info(two_fa).get("code", "")
                    if totp_val:
                        totp_input.fill(totp_val)
                        time.sleep(0.5)
                        submit_btn = page.query_selector('button[type="submit"]')
                        if submit_btn:
                            submit_btn.click()
                        else:
                            totp_input.press("Enter")
                        time.sleep(3.5)

                        cur_content = safe_get_content(page)
                        if "incorrect code" in cur_content:
                            now_ts = int(time.time())
                            cycle_rem = 30 - (now_ts % 30)
                            time.sleep(cycle_rem + 1)

                            fresh_val = get_totp_info(two_fa).get("code", "")
                            totp_input = page.query_selector('input[name="code"], input[autocomplete="one-time-code"], input[type="text"]')
                            if totp_input and fresh_val:
                                totp_input.fill("")
                                totp_input.fill(fresh_val)
                                time.sleep(0.5)
                                submit_btn = page.query_selector('button[type="submit"]')
                                if submit_btn:
                                    submit_btn.click()
                                else:
                                    totp_input.press("Enter")
                                time.sleep(3.5)

                        cur_vis = safe_get_visible_text(page)
                        if "incorrect code" in cur_vis:
                            safe_screenshot(page, screenshot_path)
                            return {
                                "status": "login_error",
                                "status_label": "Sai mã 2FA / Khóa 2FA lỗi",
                                "badge_color": "orange",
                                "step": "2fa_error",
                                "details": "ChatGPT báo 'Incorrect code. Please try again.' (Khóa 2FA không khớp)",
                                "screenshot": screenshot_filename
                            }
            except Exception:
                pass

            # Wait for redirect away from auth0
            for _ in range(12):
                cur_url = safe_get_url(page)
                if "auth0.openai.com" not in cur_url and "auth.openai.com" not in cur_url and "/u/mfa" not in cur_url:
                    break
                time.sleep(1.0)

            # Ensure we are on the student link
            cur_url = safe_get_url(page)
            if cur_url.rstrip("/") in ("https://chatgpt.com", "https://chatgpt.com/?model=auto") or "/students" not in cur_url:
                try:
                    page.goto(link or "https://chatgpt.com/students/2026", timeout=25000, wait_until="domcontentloaded")
                    time.sleep(3.0)
                except Exception:
                    pass

            # 4. CRITICAL STEP: WAIT UNTIL THE SPINNER FINISHES AND DESTINATION IS RESOLVED!
            # ChatGPT says: "This may take a minute. Please keep this page open."
            # We actively loop and wait up to 90 seconds!
            wait_start = time.time()
            max_wait_seconds = 90
            poll_interval = 1.5

            while time.time() - wait_start < max_wait_seconds:
                vis_text = safe_get_visible_text(page)
                cur_url = safe_get_url(page)
                cur_title = safe_get_title(page)

                # Check Cloudflare Turnstile block
                if "just a moment..." in cur_title or "performing security verification" in vis_text:
                    time.sleep(1.5)
                    safe_screenshot(page, screenshot_path)
                    return {
                        "status": "cloudflare_blocked",
                        "status_label": "Vướng bảo mật Cloudflare",
                        "badge_color": "orange",
                        "step": "cloudflare",
                        "details": "Cloudflare Turnstile yêu cầu xác minh bảo mật",
                        "screenshot": screenshot_filename
                    }

                # Check if stuck on wrong password or 2FA error
                if "wrong email or password" in vis_text or "incorrect password" in vis_text:
                    safe_screenshot(page, screenshot_path)
                    return {
                        "status": "login_error",
                        "status_label": "Sai mật khẩu",
                        "badge_color": "orange",
                        "step": "wrong_password",
                        "details": "ChatGPT báo sai email hoặc mật khẩu",
                        "screenshot": screenshot_filename
                    }
                if "incorrect code. please try again" in vis_text:
                    safe_screenshot(page, screenshot_path)
                    return {
                        "status": "login_error",
                        "status_label": "Sai mã 2FA / Khóa 2FA lỗi",
                        "badge_color": "orange",
                        "step": "2fa_error",
                        "details": "ChatGPT báo 'Incorrect code. Please try again.'",
                        "screenshot": screenshot_filename
                    }

                # If redirected to main root, re-navigate to student claim link
                if cur_url.rstrip("/") in ("https://chatgpt.com", "https://chatgpt.com/?model=auto"):
                    try:
                        page.goto(link or "https://chatgpt.com/students/2026", timeout=20000, wait_until="domcontentloaded")
                        time.sleep(2.0)
                        continue
                    except Exception:
                        pass

                # If the page is currently spinning ("Verifying your student status"), KEEP WAITING!
                if is_loading_student_screen(vis_text):
                    time.sleep(poll_interval)
                    continue

                # Check Outcome A: LOẠI BỎ (Claimed screen / use-cases/students)
                if is_claimed_url_or_text(cur_url, vis_text):
                    time.sleep(1.5)  # Wait for stable paint
                    safe_screenshot(page, screenshot_path)
                    return {
                        "status": "claimed",
                        "status_label": "Đã nhận ưu đãi rồi (Loại)",
                        "badge_color": "red",
                        "step": "already_claimed",
                        "details": "Màn hình: You've already claimed this offer / use-cases/students (Đã nhận)",
                        "screenshot": screenshot_filename
                    }

                # Check Outcome B: ĐẠT YÊU CẦU (Đúng 1 trong 2 cấu trúc)
                if is_eligible_url_or_text(cur_url, vis_text, cur_title):
                    time.sleep(1.5)  # Wait for stable paint
                    safe_screenshot(page, screenshot_path)

                    if any(k in vis_text for k in ["study. build. launch", "get 4 months", "this offer will be applied"]):
                        matched_details = "Cấu trúc 2: Study. Build. Launch. Get 4 months of ChatGPT (Đạt)"
                        matched_label = "ĐẠT YÊU CẦU (Form 4 tháng)"
                    else:
                        matched_details = "Cấu trúc 1: We couldn't verify your eligibility (Đạt)"
                        matched_label = "ĐẠT YÊU CẦU (Thử lại)"

                    return {
                        "status": "eligible",
                        "status_label": matched_label,
                        "badge_color": "green",
                        "step": "eligible_verified",
                        "details": matched_details,
                        "screenshot": screenshot_filename
                    }

                # Check if page is blank or has SVG spinner
                has_spinner = False
                try:
                    has_spinner = bool(page.query_selector('svg.animate-spin, [role="progressbar"], div[class*="spinner"], div[class*="loading"]'))
                except Exception:
                    pass

                if has_spinner or len(vis_text) < 15:
                    time.sleep(poll_interval)
                    continue

                # Content is present but still waiting
                time.sleep(poll_interval)

            # TIMEOUT REACHED (>90s)
            final_vis_text = safe_get_visible_text(page)
            final_url = safe_get_url(page)
            final_title = safe_get_title(page)
            safe_screenshot(page, screenshot_path)

            if is_claimed_url_or_text(final_url, final_vis_text):
                return {
                    "status": "claimed",
                    "status_label": "Đã nhận ưu đãi rồi (Loại)",
                    "badge_color": "red",
                    "step": "already_claimed",
                    "details": "Màn hình: You've already claimed this offer / use-cases/students",
                    "screenshot": screenshot_filename
                }

            if is_eligible_url_or_text(final_url, final_vis_text, final_title):
                if any(k in final_vis_text for k in ["study. build. launch", "get 4 months", "this offer will be applied"]):
                    matched_details = "Cấu trúc 2: Study. Build. Launch. Get 4 months of ChatGPT (Đạt)"
                    matched_label = "ĐẠT YÊU CẦU (Form 4 tháng)"
                else:
                    matched_details = "Cấu trúc 1: We couldn't verify your eligibility (Đạt)"
                    matched_label = "ĐẠT YÊU CẦU (Thử lại)"

                return {
                    "status": "eligible",
                    "status_label": matched_label,
                    "badge_color": "green",
                    "step": "eligible_verified",
                    "details": matched_details,
                    "screenshot": screenshot_filename
                }

            if is_loading_student_screen(final_vis_text):
                return {
                    "status": "pending",
                    "status_label": "Chưa tải xong (>90s)",
                    "badge_color": "gray",
                    "step": "loading_timeout",
                    "details": "Trang vẫn đang quay 'Verifying your student status'. Vui lòng bấm quét lại sau.",
                    "screenshot": screenshot_filename
                }

            return {
                "status": "unknown",
                "status_label": f"Trang: {final_title[:25] or 'Đã tải'}",
                "badge_color": "gray",
                "step": "loaded",
                "details": f"URL: {final_url}",
                "screenshot": screenshot_filename
            }

    except Exception as e:
        err_msg = str(e)
        if any(k in err_msg.lower() for k in ["unable to retrieve content", "execution context was destroyed", "navigating"]):
            err_msg = "Trang chuyển hướng đang tải (Vui lòng bấm quét lại)"
            status_label = "Chuyển hướng (Quét lại)"
            badge_color = "orange"
        else:
            status_label = "Lỗi kiểm tra"
            badge_color = "red"
        return {
            "status": "error",
            "status_label": status_label,
            "badge_color": badge_color,
            "step": "exception",
            "details": err_msg,
            "screenshot": screenshot_filename if os.path.exists(screenshot_path) else None
        }
    finally:
        try:
            if context:
                context.close()
        except Exception:
            pass
        try:
            if browser:
                browser.close()
        except Exception:
            pass

def check_account_sheerid(account: Dict[str, Any], use_browser_fallback: bool = True, headless: bool = False) -> Dict[str, Any]:
    """
    Main checking dispatcher:
    1. If URL is use-cases/students -> claimed (Loại)
    2. If URL contains direct SheerID verificationId -> Fast API check (< 0.3s)
    3. If URL is ChatGPT student link -> Run auto login & wait for final screen
    """
    link = account.get("link", "").strip()
    if not link:
        link = "https://chatgpt.com/students/2026"
        account["link"] = link

    # 1. Immediate URL check
    if is_claimed_url_or_content(link):
        return {
            "status": "claimed",
            "status_label": "Đã nhận ưu đãi rồi (Loại)",
            "badge_color": "red",
            "step": "already_claimed",
            "details": "Đường link use-cases/students (Đã nhận gói sinh viên)"
        }

    # 2. SheerID direct API check
    ver_id = extract_sheerid_id(link)
    if ver_id:
        res = check_sheerid_api(ver_id)
        res["verification_id"] = ver_id
        return res

    # 3. Direct automated check
    return auto_login_and_check(account, headless=headless)

def get_totp_info(secret_or_code: str, use_server_time: bool = True) -> Dict[str, Any]:
    """Generate live 6-digit TOTP code and countdown if given a Base32 secret."""
    if not secret_or_code:
        return {"code": "", "time_remaining": 0, "is_valid": False, "is_totp": False}

    raw = secret_or_code.strip()
    if raw.lower().startswith("otpauth://"):
        m = re.search(r"[?&]secret=([A-Za-z2-7=]+)", raw, re.I)
        if m:
            raw = m.group(1)

    cleaned = re.sub(r"[\s\-]+", "", raw).upper()
    try:
        if len(cleaned) >= 8 and re.match(r'^[A-Z2-7=]+$', cleaned):
            # Fix missing Base32 padding if needed
            pad = (-len(cleaned.rstrip("="))) % 8
            padded = cleaned.rstrip("=") + ("=" * pad)
            totp = pyotp.TOTP(padded)
            offset = get_server_time_offset() if use_server_time else 0.0
            effective_ts = int(time.time() + offset)
            code = totp.at(effective_ts)
            time_remaining = 30 - (effective_ts % 30)
            return {
                "code": code,
                "secret": cleaned,
                "time_remaining": time_remaining,
                "is_valid": True,
                "is_totp": True
            }
    except Exception:
        pass

    return {
        "code": secret_or_code.strip(),
        "time_remaining": 0,
        "is_valid": True,
        "is_totp": False
    }

def parse_account_line(line: str, default_link: str = "https://chatgpt.com/students/2026") -> Optional[Dict[str, str]]:
    """Parses line into 3 or 4 fields: account | password | two_fa [| link]"""
    line = line.strip()
    if not line or line.startswith("#"):
        return None

    delimiters = ["----", "\t", "|", ",", ";"]
    parts = None
    
    for d in delimiters:
        if d in line:
            raw_parts = [p.strip() for p in line.split(d)]
            if len(raw_parts) >= 2:
                parts = raw_parts
                break

    if not parts:
        parts = [p.strip() for p in re.split(r'\s{2,}', line) if p.strip()]

    if not parts:
        return None

    account = parts[0] if len(parts) > 0 else ""
    password = parts[1] if len(parts) > 1 else ""
    two_fa = ""
    link = ""

    if len(parts) >= 4:
        two_fa = parts[2]
        link = parts[3]
    elif len(parts) == 3:
        if parts[2].startswith("http"):
            link = parts[2]
        else:
            two_fa = parts[2]
            link = default_link
    else:
        link = default_link

    return {
        "account": account,
        "password": password,
        "two_fa": two_fa,
        "link": link or default_link
    }
