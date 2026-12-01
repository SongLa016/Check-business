import re
import time
import uuid
from pathlib import Path
from time import monotonic
from urllib.parse import urlparse

from playwright.sync_api import Error, sync_playwright

import sheerid_checker
from sheerid_checker import (
    BASE_DIR,
    EDGE_EXECUTABLE,
    get_totp_info,
    normalize_text,
)

# Keep attribute lookup dynamic so tests patching sheerid_checker or business_checker.SCREENSHOTS_DIR both work.
SCREENSHOTS_DIR = sheerid_checker.SCREENSHOTS_DIR

LABELS = {
    "eligible": "ĐẠT",
    "ineligible": "KHÔNG ĐẠT",
    "review": "CẦN KIỂM TRA LẠI",
}

BUSINESS_PRICING_URL = "https://chatgpt.com/?utm_source=chatgpt.com&cta_tab=business&highlight_plan=team#pricing"

CLOUDFLARE_MARKERS = (
    "just a moment...",
    "performing security verification",
    "verify you are human",
)

EMAIL_VERIFICATION_MARKERS = (
    "check your inbox",
    "we sent a code",
    "enter the code we sent",
    "verification code sent to",
)

DEVICE_PROMPT_MARKERS = (
    "open chatgpt on your",
    "approve this request to continue",
    "resend prompt",
)

MONTHLY_TOKENS = (
    "monthly",
    "hằng tháng",
    "hàng tháng",
    "mensuel",
    "mensual",
    "mensal",
    "monatlich",
    "mensile",
)

CURRENCY_SYMBOLS = r"[$₫€£¥₩₹฿₱₺₴₦₪₡₲₵₸₼₾]"
CURRENCY_WORDS = r"(?:[A-Z][A-Za-z]{1,3}|(?i:đồng|đ|kr|zł|kč|ft|lei|chf|rp|rm|rs))"
MONTH_UNITS = r"(?i:month|tháng|mo|mois|mes|mês|monat|mese)"

# Matches the active Standard seat monthly price right before "/ month" or "/ tháng" in ANY currency.
PRICE_PER_MONTH_RE = re.compile(
    rf"(?:"
    rf"(?:(?:[A-Z]{{1,3}})?{CURRENCY_SYMBOLS}|{CURRENCY_WORDS}\b)\s*(?P<num1>\d[\d.,]*)"
    rf"|(?P<num2>\d[\d.,]*)\s*(?:{CURRENCY_SYMBOLS}|{CURRENCY_WORDS}\b)"
    rf")\s*/\s*{MONTH_UNITS}\b"
)


def extract_standard_seat_price(text):
    """
    Parse the Business Monthly card text and return (is_zero_price, matched_price_str)
    or None if the card is incomplete or ambiguous.
    """
    if not text:
        return None
    compact = " ".join(text.split())
    lower = compact.casefold()
    has_monthly = any(tok in lower for tok in MONTHLY_TOKENS)
    has_standard = any(tok in lower for tok in ("standard seat", "suất người dùng tiêu chuẩn"))
    has_premium = any(tok in lower for tok in ("premium seat", "suất người dùng cao cấp"))
    if "business" not in lower or not (has_monthly and has_standard and has_premium):
        return None

    row = re.search(
        r"(?:\bstandard seat\b|suất người dùng tiêu chuẩn)(.*?)(?:\bpremium seat\b|suất người dùng cao cấp)",
        compact,
        re.I,
    )
    if not row:
        return None

    matches = list(PRICE_PER_MONTH_RE.finditer(row.group(1)))
    if len(matches) != 1:
        return None

    m = matches[0]
    raw_num = m.group("num1") or m.group("num2") or ""
    digits = re.sub(r"[.,]", "", raw_num)
    if not digits.isdecimal():
        return None

    return (int(digits) == 0, m.group(0).strip())


def classify_card(text):
    """
    Rule:
    - Business Monthly card showing 0 price (in VND or ANY currency) for Standard seat -> 'eligible' (ĐẠT)
    - Business Monthly card showing non-zero price for Standard seat -> 'ineligible' (KHÔNG ĐẠT)
    - Incomplete / unloaded / ambiguous text -> 'review' (CẦN KIỂM TRA LẠI)
    """
    parsed = extract_standard_seat_price(text)
    if parsed is None:
        return "review"
    is_zero, _ = parsed
    return "eligible" if is_zero else "ineligible"


def result(status, details, screenshot=None):
    return dict(status=status, label=LABELS[status], details=details, screenshot=screenshot)


def _fast_url(page):
    try:
        return (page.url or "").strip()
    except Exception:
        return ""


def _fast_title(page):
    try:
        return normalize_text(page.title() or "")
    except Exception:
        return ""


def _fast_visible_text(page):
    """Single non-blocking read of document.body.innerText (no multi-second retry stalls)."""
    try:
        txt = page.evaluate("() => (document.body && document.body.innerText) ? document.body.innerText : ''")
        return normalize_text(txt) if txt else ""
    except Exception:
        return ""


def _save_screenshot(target):
    """Capture a Business screenshot and return its filename, or None on failure."""
    screenshots_dir = Path(SCREENSHOTS_DIR)
    screenshots_dir.mkdir(parents=True, exist_ok=True)
    filename = f"business_{uuid.uuid4().hex}.png"
    path = screenshots_dir / filename
    try:
        target.screenshot(path=str(path), animations="disabled")
        if path.is_file():
            return filename
    except Error:
        path.unlink(missing_ok=True)
    return None


def _is_cloudflare(title, vis_text):
    combined = f"{title}\n{vis_text}"
    return any(marker in combined for marker in CLOUDFLARE_MARKERS)


def _first_visible(locator):
    try:
        count = locator.count()
        for idx in range(count):
            item = locator.nth(idx)
            if item.is_visible():
                return item
    except Error:
        pass
    return None


def _click_submit(page, fallback_input=None):
    if fallback_input is not None:
        try:
            form = fallback_input.locator("xpath=ancestor::form[1]")
            if form.count() > 0:
                btn = _first_visible(
                    form.locator("button:visible").filter(
                        has_text=re.compile(r"^\s*(continue|tiếp tục|verify|log in|sign in|next)\s*$", re.I)
                    )
                )
                if btn is None:
                    btn = _first_visible(
                        form.locator('button[type="submit"]:visible:not([value="reject"]):not([value="accept"])')
                    )
                if btn is not None:
                    try:
                        btn.click(timeout=3500)
                        return
                    except Error:
                        pass
            fallback_input.press("Enter")
            return
        except Error:
            pass

    submit = _first_visible(
        page.locator('button[type="submit"]:visible:not([value="reject"]):not([value="accept"])').filter(
            has_text=re.compile(r"\S")
        )
    )
    if submit is None:
        submit = _first_visible(
            page.locator("button:visible").filter(has_text=re.compile(r"^\s*(continue|tiếp tục|verify|log in)\s*$", re.I))
        )
    if submit is not None:
        submit.click(timeout=3500)
        return
    if fallback_input is not None:
        fallback_input.press("Enter")


def _find_continue_with_password(page):
    controls = page.locator('button, a, [role="button"]').filter(
        has_text=re.compile(r"^\s*(continue with password|tiếp tục bằng mật khẩu)\s*$", re.I)
    )
    control = _first_visible(controls)
    if control is None:
        return None
    try:
        if not control.is_enabled():
            return None
    except Error:
        return None
    return control


def _find_device_prompt_escape(page):
    """On 'Open ChatGPT on your iPhone/device' screens, click 'Try with email' / 'Try another method'."""
    controls = page.locator('button, a, [role="button"]').filter(
        has_text=re.compile(
            r"^\s*(try with email|try another method|use another method|thử bằng email|thử cách khác)\s*$",
            re.I,
        )
    )
    return _first_visible(controls)


def _is_email_verification_screen(url, vis_text):
    path = urlparse(url).path.rstrip("/").lower()
    if path == "/email-verification":
        return True
    return any(marker in vis_text for marker in EMAIL_VERIFICATION_MARKERS)


def _has_profile_menu(page):
    menu = page.locator('[data-testid="accounts-profile-button"]:visible').or_(
        page.get_by_role("button", name=re.compile(r"^(open )?profile menu$|menu hồ sơ", re.I))
    )
    return _first_visible(menu)


def _fetch_session_email(page):
    """Fast (~30ms) same-origin check of ChatGPT's logged-in session email."""
    try:
        data = page.evaluate(
            """async () => {
                try {
                    const res = await fetch('/api/auth/session', { credentials: 'include' });
                    if (!res.ok) return null;
                    const ct = res.headers.get('content-type') || '';
                    if (!ct.includes('application/json')) return null;
                    return await res.json();
                } catch {
                    return null;
                }
            }"""
        )
        if isinstance(data, dict):
            user = data.get("user")
            if isinstance(user, dict) and isinstance(user.get("email"), str):
                return user["email"].strip()
    except Error:
        pass
    return ""


def _verify_identity_fast(page, email, open_menu_for_upgrade=False):
    """
    Verify logged-in account matches `email`.
    Checks `/api/auth/session` first (~30ms), falling back to opening the profile menu.
    Returns ('matched'|'mismatch'|'unavailable', open_panel_or_None).
    """
    menu = _has_profile_menu(page)
    if menu is None:
        return "unavailable", None

    # Fast path via session endpoint when we don't immediately need the menu open,
    # or before opening the menu to avoid waiting 2.5s for email text that may not exist.
    session_email = _fetch_session_email(page)
    if session_email:
        if session_email.casefold() != email.strip().casefold():
            return "mismatch", None
        if not open_menu_for_upgrade:
            return "matched", None
        try:
            menu.click(timeout=6000)
            panel = page.locator(
                '[role="menu"]:visible, [role="dialog"]:visible, [data-radix-popper-content-wrapper]:visible'
            )
            return "matched", panel
        except Error:
            return "matched", None

    # Fallback: inspect profile menu DOM directly (also supports offline/mocked unit tests).
    try:
        menu.click(timeout=8000)
        panel = page.locator(
            '[role="menu"]:visible, [role="dialog"]:visible, [data-radix-popper-content-wrapper]:visible'
        )
        identity = panel.get_by_text(re.compile(r"^\s*" + re.escape(email) + r"\s*$", re.I)).filter(visible=True)
        try:
            identity.first.wait_for(timeout=2000)
            if not open_menu_for_upgrade:
                page.keyboard.press("Escape")
                return "matched", None
            return "matched", panel
        except Error:
            panel_text = ""
            try:
                panel_text = panel.first.inner_text()
            except Error:
                pass
            page.keyboard.press("Escape")
            if "@" in panel_text:
                return "mismatch", None
            return "unavailable", None
    except Error:
        return "unavailable", None


def _detect_auth_blocker(vis_text):
    if any(p in vis_text for p in (
        "wrong email or password",
        "incorrect password",
        "incorrect email address or password",
        "mật khẩu không đúng",
    )):
        return "Sai email hoặc mật khẩu khi đăng nhập."
    if any(p in vis_text for p in (
        "wrong email",
        "user not found",
        "account does not exist",
        "doesn't exist",
        "couldn't find your account",
    )):
        return "Email không tồn tại hoặc không hợp lệ."
    if any(p in vis_text for p in (
        "account has been deactivated",
        "account is suspended",
        "your account has been disabled",
        "access denied",
        "oops, an error occurred",
    )):
        return "Tài khoản bị khóa hoặc gặp lỗi truy cập."
    if "verify your phone" in vis_text or "enter your phone number" in vis_text:
        return "Tài khoản yêu cầu xác minh số điện thoại."
    return None


def _fill_and_submit_totp(page, totp_input, two_fa, use_server_time=True):
    info = get_totp_info(two_fa, use_server_time=use_server_time)
    if not info.get("is_valid") or not info.get("code"):
        return False, "Khóa TOTP không hợp lệ."
    if info.get("is_totp"):
        remaining = info.get("time_remaining", 30)
        if remaining < 3:
            time.sleep(remaining + 0.8)
            info = get_totp_info(two_fa, use_server_time=use_server_time)
    code = info.get("code", "")
    if not code:
        return False, "Không tạo được mã TOTP."
    totp_input.fill("")
    totp_input.fill(code)
    time.sleep(0.2)
    _click_submit(page, totp_input)
    return True, None


def ensure_logged_in(page, context, account, timeout_sec=65):
    """
    Ensure the browser session is logged into `account['account']`.
    Returns None when logged in and verified, or a review result dict on failure.
    """
    email = (account.get("account") or "").strip()
    password = (account.get("password") or "").strip()
    two_fa = (account.get("two_fa") or "").strip()

    if not email:
        return result("review", "Thiếu email tài khoản để kiểm tra.")

    try:
        page.goto("https://chatgpt.com/", timeout=25000, wait_until="domcontentloaded")
    except Error:
        pass

    # Quick settle loop (~5s max, fast 250ms ticks)
    settle_deadline = monotonic() + 5
    while monotonic() < settle_deadline:
        url = _fast_url(page).lower()
        title = _fast_title(page)
        vis_text = _fast_visible_text(page)
        if _is_cloudflare(title, vis_text):
            break
        if urlparse(url).hostname != "chatgpt.com" or _has_profile_menu(page) is not None:
            break
        login_btn = _first_visible(
            page.locator('[data-testid="login-button"]:visible, a[href*="/auth/login"]:visible, button:has-text("Log in"):visible, a:has-text("Log in"):visible')
        )
        if login_btn is not None:
            break
        if _first_visible(page.locator('input[type="email"]:visible, input[name="email"]:visible')) is not None:
            break
        page.wait_for_timeout(250)

    # Check if an existing session is already active on chatgpt.com
    if urlparse(_fast_url(page)).hostname == "chatgpt.com" and _has_profile_menu(page) is not None:
        identity_state, _ = _verify_identity_fast(page, email, open_menu_for_upgrade=False)
        if identity_state == "matched":
            return None
        if identity_state == "mismatch":
            if not password:
                return result(
                    "review",
                    "Phiên đang đăng nhập tài khoản khác và thiếu mật khẩu để đăng nhập lại.",
                    _save_screenshot(page),
                )
            context.clear_cookies()
            try:
                page.goto("https://chatgpt.com/", timeout=25000, wait_until="domcontentloaded")
            except Error:
                pass

    # Automated login state machine
    deadline = monotonic() + timeout_sec
    cloudflare_since = None
    email_inbox_since = None
    login_clicked = False
    email_submitted_at = None
    password_submitted = False
    device_escape_clicks = 0
    totp_attempts = 0
    last_totp_at = 0.0

    while monotonic() < deadline:
        url = _fast_url(page).lower()
        parsed_url = urlparse(url)
        host = parsed_url.hostname or ""
        path = parsed_url.path.rstrip("/")
        title = _fast_title(page)
        vis_text = _fast_visible_text(page)

        if _is_cloudflare(title, vis_text):
            if cloudflare_since is None:
                cloudflare_since = monotonic()
            elif monotonic() - cloudflare_since > 12:
                return result(
                    "review",
                    "Vướng xác minh bảo mật Cloudflare khi đăng nhập.",
                    _save_screenshot(page),
                )
            page.wait_for_timeout(600)
            continue
        cloudflare_since = None

        # Back on chatgpt.com (not /auth/)
        if host == "chatgpt.com" and "/auth/" not in url:
            if _has_profile_menu(page) is not None:
                identity_state, _ = _verify_identity_fast(page, email, open_menu_for_upgrade=False)
                if identity_state == "matched":
                    return None
                if identity_state == "mismatch":
                    return result(
                        "review",
                        "Đăng nhập xong nhưng tài khoản hiển thị không khớp email.",
                        _save_screenshot(page),
                    )
            if not login_clicked:
                login_btn = _first_visible(
                    page.locator('[data-testid="login-button"]:visible, a[href*="/auth/login"]:visible, button:has-text("Log in"):visible, a:has-text("Log in"):visible')
                )
                if login_btn is not None:
                    try:
                        login_btn.click(timeout=4000)
                    except Error:
                        pass
                    login_clicked = True
                    page.wait_for_timeout(700)
                    continue
                if email_submitted_at is None and _first_visible(
                    page.locator('input[type="email"]:visible, input[name="email"]:visible, input[type="password"]:visible')
                ) is None:
                    page.wait_for_timeout(900)
                    if (
                        urlparse(_fast_url(page)).hostname == "chatgpt.com"
                        and _has_profile_menu(page) is None
                        and _first_visible(page.locator('input[type="email"]:visible, input[name="email"]:visible')) is None
                    ):
                        try:
                            page.goto("https://chatgpt.com/auth/login", timeout=25000, wait_until="domcontentloaded")
                        except Error:
                            pass
                        login_clicked = True
                        continue

        if path.startswith("/create-account"):
            return result(
                "review",
                "Email chưa đăng ký tài khoản ChatGPT (chuyển sang trang tạo tài khoản).",
                _save_screenshot(page),
            )

        blocker = _detect_auth_blocker(vis_text)
        if blocker:
            return result("review", blocker, _save_screenshot(page))

        # 0. Device push prompt ("Open ChatGPT on your iPhone/Android"): switch to email/password flow
        if any(marker in vis_text for marker in DEVICE_PROMPT_MARKERS) and device_escape_clicks < 2:
            escape_btn = _find_device_prompt_escape(page)
            if escape_btn is not None:
                try:
                    escape_btn.click(timeout=4000)
                    device_escape_clicks += 1
                    page.wait_for_timeout(800)
                    continue
                except Error:
                    pass

        # 1. "Check your inbox" / Email verification screen: ALWAYS prefer "Continue with password"
        pwd_option = _find_continue_with_password(page)
        if pwd_option is not None:
            try:
                pwd_option.click(timeout=4000)
            except Error:
                pass
            email_inbox_since = None
            page.wait_for_timeout(700)
            continue

        if _is_email_verification_screen(url, vis_text):
            if email_inbox_since is None:
                email_inbox_since = monotonic()
            elif monotonic() - email_inbox_since > 4:
                return result(
                    "review",
                    "Trang yêu cầu mã xác minh qua email và không có lựa chọn Continue with password.",
                    _save_screenshot(page),
                )
            page.wait_for_timeout(400)
            continue
        email_inbox_since = None

        # 2. Password input screen
        pwd_input = _first_visible(page.locator('input[type="password"]:visible'))
        if pwd_input is not None:
            if not password_submitted:
                if not password:
                    return result(
                        "review",
                        "Trang yêu cầu mật khẩu nhưng tài khoản chưa có mật khẩu.",
                        _save_screenshot(page),
                    )
                pwd_input.fill(password)
                time.sleep(0.15)
                _click_submit(page, pwd_input)
                password_submitted = True
                page.wait_for_timeout(900)
                continue
            page.wait_for_timeout(350)
            continue

        # 3. Email input screen (handles both chatgpt.com modal and auth.openai.com step)
        email_input = _first_visible(page.locator('input[type="email"]:visible, input[name="email"]:visible'))
        if email_input is not None:
            loc_key = (host, path)
            if email_submitted_at != loc_key:
                email_input.fill(email)
                time.sleep(0.15)
                _click_submit(page, email_input)
                email_submitted_at = loc_key
                page.wait_for_timeout(900)
                continue
            page.wait_for_timeout(350)
            continue

        # 4. Post-password 2FA TOTP screen
        if password_submitted and ("auth.openai.com" in host or "auth0.openai.com" in host or "/mfa" in url):
            code_input = _first_visible(
                page.locator('input[name="code"]:visible, input[autocomplete="one-time-code"]:visible, input[inputmode="numeric"]:visible, input[type="text"]:visible')
            )
            if code_input is not None:
                if "incorrect code" in vis_text and totp_attempts >= 3:
                    return result("review", "Sai mã 2FA hoặc khóa TOTP không khớp.", _save_screenshot(page))
                if totp_attempts == 0 or ("incorrect code" in vis_text and monotonic() - last_totp_at > 1.8 and totp_attempts < 3):
                    if not two_fa:
                        return result(
                            "review",
                            "Tài khoản bật 2FA nhưng chưa có khóa TOTP.",
                            _save_screenshot(page),
                        )
                    # Attempt 1 uses server-synced clock; attempt 2 tries local clock; attempt 3 waits next 30s window.
                    use_srv = True
                    if totp_attempts == 1:
                        use_srv = False
                    elif totp_attempts >= 2:
                        info_now = get_totp_info(two_fa, use_server_time=True)
                        rem = info_now.get("time_remaining", 5)
                        time.sleep(min(rem + 1, 31))
                        use_srv = True
                    ok, err_msg = _fill_and_submit_totp(page, code_input, two_fa, use_server_time=use_srv)
                    if not ok:
                        return result("review", err_msg, _save_screenshot(page))
                    totp_attempts += 1
                    last_totp_at = monotonic()
                    page.wait_for_timeout(1100)
                    continue
            elif device_escape_clicks < 2:
                # In case MFA defaulted to passkey/SMS/push without code input, switch method if offered
                alt_mfa = _find_device_prompt_escape(page)
                if alt_mfa is not None:
                    try:
                        alt_mfa.click(timeout=3000)
                        device_escape_clicks += 1
                        page.wait_for_timeout(600)
                        continue
                    except Error:
                        pass
                auth_app_opt = _first_visible(
                    page.locator('button:visible, a:visible, [role="button"]:visible').filter(
                        has_text=re.compile(r"authenticator|one-time code|ứng dụng xác thực", re.I)
                    )
                )
                if auth_app_opt is not None:
                    try:
                        auth_app_opt.click(timeout=3000)
                        device_escape_clicks += 1
                        page.wait_for_timeout(600)
                        continue
                    except Error:
                        pass

        page.wait_for_timeout(350)

    return result(
        "review",
        "Đăng nhập quá thời gian chờ hoặc gặp bước xác minh chưa hỗ trợ.",
        _save_screenshot(page),
    )


def _dismiss_blocking_payment_dialog(page):
    """Close sub-dialogs like 'Review payment method / Go plan failed to renew' without closing pricing."""
    dlgs = page.locator('[role="dialog"]:visible, dialog:visible').filter(
        has_text=re.compile(
            r"review payment method|failed to renew|loading payment details|xem lại phương thức thanh toán|cập nhật phương thức thanh toán",
            re.I,
        )
    )
    try:
        cnt = dlgs.count()
    except Error:
        return False
    if cnt == 0:
        return False
    # Pick the innermost/topmost payment dialog (never the outer 'Upgrade your plan' modal)
    dlg = dlgs.nth(cnt - 1)
    close_btn = _first_visible(
        dlg.locator('button:visible:not([aria-label*="pricing" i])').filter(
            has_text=re.compile(r"^\s*(close dialog|close|đóng hộp thoại|đóng)\s*$", re.I)
        )
    )
    if close_btn is None:
        close_btn = _first_visible(
            dlg.locator('button[aria-label="Close"]:visible, button[aria-label="Close dialog"]:visible, button[data-testid*="close" i]:visible:not([aria-label*="pricing" i])')
        )
    if close_btn is not None:
        try:
            close_btn.click(timeout=2500)
            page.wait_for_timeout(350)
            return True
        except Error:
            pass
    return False


def _read_card_clean_text(card):
    """
    Read visible accessible text of the Business card while stripping:
    - `[aria-hidden="true"]` odometer digit wheels (`0 1 2 3 4 5 6 7 8 9`)
    - Strikethrough old prices (`<s>`, `<del>`, `line-through`)
    """
    return card.evaluate(
        """(root) => {
            const out = [];
            const walk = (node) => {
                if (!node) return;
                if (node.nodeType === Node.TEXT_NODE) {
                    const t = node.nodeValue;
                    if (t && t.trim()) out.push(t.trim());
                    return;
                }
                if (node.nodeType !== Node.ELEMENT_NODE) return;
                const el = node;
                if (el.hidden || el.getAttribute('aria-hidden') === 'true') return;
                const tag = el.tagName;
                if (tag === 'SCRIPT' || tag === 'STYLE' || tag === 'NOSCRIPT' || tag === 'S' || tag === 'DEL' || tag === 'STRIKE') {
                    return;
                }
                const style = window.getComputedStyle(el);
                if (style.display === 'none' || style.visibility === 'hidden') return;
                const deco = (style.textDecorationLine || style.textDecoration || '').toLowerCase();
                if (deco.includes('line-through')) return;
                for (const child of el.childNodes) {
                    walk(child);
                }
            };
            walk(root);
            return out.join(' ');
        }"""
    )


def _ensure_business_pricing_visible(page):
    """Click Business tab/toggle repeatedly if needed until Standard & Premium seat rows appear."""
    seat_re = re.compile(r"^(Standard seat|Suất người dùng tiêu chuẩn)$", re.I)
    biz_re = re.compile(r"^\s*business\s*$", re.I)
    navigated_direct = False
    deadline = monotonic() + 10

    while monotonic() < deadline:
        _dismiss_blocking_payment_dialog(page)

        if _first_visible(page.get_by_text(seat_re)) is not None:
            return True

        biz_ctrl = _first_visible(
            page.locator('[role="tab"]:visible, [role="radio"]:visible, button:visible, label:visible, a:visible').filter(
                has_text=biz_re
            )
        )
        if biz_ctrl is None:
            biz_ctrl = _first_visible(page.get_by_text("Business", exact=True).filter(visible=True))

        if biz_ctrl is not None:
            try:
                biz_ctrl.click(timeout=2500)
            except Error:
                pass
            page.wait_for_timeout(450)
            if _first_visible(page.get_by_text(seat_re)) is not None:
                return True

        # Fallback: navigate straight to Business pricing URL if modal still hasn't revealed seat rows
        if not navigated_direct and monotonic() + 4.5 >= deadline and urlparse(_fast_url(page)).hostname == "chatgpt.com":
            navigated_direct = True
            try:
                page.goto(BUSINESS_PRICING_URL, timeout=20000, wait_until="domcontentloaded")
            except Error:
                pass
            page.wait_for_timeout(500)
            continue

        page.wait_for_timeout(300)

    return _first_visible(page.get_by_text(seat_re)) is not None


def _locate_unique_business_card(page):
    """
    Find the innermost visible Business pricing card containing Monthly + Standard seat + Premium seat,
    ignoring outer modal wrappers that happen to contain a 'Business' tab switcher at the top.
    """
    heading = page.get_by_role("heading", name="Business", exact=True).filter(visible=True)
    if heading.count() == 0:
        heading = page.get_by_text("Business", exact=True).filter(visible=True)

    monthly_xpath = " or ".join(f".//*[normalize-space()='{m}']" for m in ("Monthly", "Hằng tháng", "Hàng tháng", "Mensuel", "Mensual", "Mensal", "Monatlich", "Mensile"))
    candidates = heading.locator(
        f"xpath=ancestor::*["
        f"({monthly_xpath})"
        f" and (.//*[normalize-space()='Standard seat'] or .//*[normalize-space()='Suất người dùng tiêu chuẩn'] or .//*[normalize-space()='Suất người dùng Tiêu chuẩn'])"
        f" and (.//*[normalize-space()='Premium seat'] or .//*[normalize-space()='Suất người dùng Cao cấp'] or .//*[normalize-space()='Suất người dùng cao cấp'])"
        f"][1]"
    )
    try:
        candidates.first.wait_for(timeout=8000)
    except Error:
        return None, "missing"

    count = candidates.count()
    if count == 1:
        return candidates.first, "ok"

    # Deduplicate and keep only innermost containers (exclude outer modal wrappers containing inner card)
    leaf_indices = page.evaluate(
        """(els) => {
            const unique = [];
            for (let i = 0; i < els.length; i++) {
                if (!unique.some(u => u.el === els[i])) unique.push({ idx: i, el: els[i] });
            }
            return unique
                .filter(u => !unique.some(other => other.el !== u.el && u.el.contains(other.el)))
                .map(u => u.idx);
        }""",
        candidates.element_handles(),
    )
    if len(leaf_indices) == 1:
        return candidates.nth(leaf_indices[0]), "ok"
    return None, "ambiguous"


def inspect_page(page, email, skip_initial_goto=False):
    if not skip_initial_goto or urlparse(_fast_url(page)).hostname != "chatgpt.com":
        page.goto("https://chatgpt.com/", timeout=25000, wait_until="domcontentloaded")

    _dismiss_blocking_payment_dialog(page)

    seat_re = re.compile(r"^(Standard seat|Suất người dùng tiêu chuẩn)$", re.I)
    already_on_pricing = _first_visible(page.get_by_text(seat_re)) is not None

    identity_state, panel = _verify_identity_fast(
        page, email, open_menu_for_upgrade=not already_on_pricing
    )
    if identity_state != "matched":
        try:
            page.keyboard.press("Escape")
        except Error:
            pass
        return result("review", "Chưa xác nhận đúng email trong menu tài khoản.", _save_screenshot(page))

    if not already_on_pricing:
        clicked_upgrade = False
        if panel is not None:
            upgrade_re = re.compile(r"^\s*(Upgrade plan|Nâng cấp gói|Upgrade|Nâng cấp)\s*$", re.I)
            upgrade_item = _first_visible(
                panel.locator('button:visible, a:visible, [role="menuitem"]:visible').filter(has_text=upgrade_re)
            ) or _first_visible(
                panel.locator('div[tabindex]:visible, span:visible').filter(has_text=upgrade_re)
            )
            if upgrade_item is not None:
                try:
                    upgrade_item.click(timeout=3500)
                    clicked_upgrade = True
                except Error:
                    pass
            else:
                try:
                    page.keyboard.press("Escape")
                except Error:
                    pass

        if not clicked_upgrade:
            # Also check standalone Upgrade button in sidebar/header before full navigation
            quick_upgrade = _first_visible(
                page.locator('button:visible, a:visible').filter(
                    has_text=re.compile(r"^\s*(Upgrade|Upgrade plan|Nâng cấp|Nâng cấp gói)\s*$", re.I)
                )
            )
            if quick_upgrade is not None:
                try:
                    quick_upgrade.click(timeout=3000)
                    clicked_upgrade = True
                except Error:
                    pass

        if not clicked_upgrade:
            page.goto(BUSINESS_PRICING_URL, timeout=25000, wait_until="domcontentloaded")

    _ensure_business_pricing_visible(page)

    card, card_state = _locate_unique_business_card(page)
    if card is None:
        msg = (
            "Trang giá Business chưa tải đầy đủ."
            if card_state == "missing"
            else "Chưa xác định được một thẻ Business duy nhất."
        )
        return result("review", msg, _save_screenshot(page))

    if urlparse(_fast_url(page)).hostname != "chatgpt.com":
        return result("review", "Chưa xác định được một thẻ Business duy nhất.", _save_screenshot(page))

    if card.get_by_text(re.compile(r"^(Plus|Pro|Enterprise|Free|Miễn phí)$")).filter(visible=True).count():
        return result("review", "Nhiều gói giá xuất hiện trong cùng vùng đọc.", _save_screenshot(card))

    monthly_re = re.compile(r"^\s*(Monthly|H[ằà]ng th[áa]ng|Mensuel|Mensual|Mensal|Monatlich|Mensile)\s*$", re.I)
    monthly = _first_visible(
        card.locator('button:visible, [role="radio"]:visible, [role="tab"]:visible, label:visible').filter(
            has_text=monthly_re
        )
    )
    if monthly is None:
        monthly = card.get_by_text(monthly_re).filter(visible=True).first

    _dismiss_blocking_payment_dialog(page)
    try:
        monthly.click(timeout=3500)
    except Error:
        _dismiss_blocking_payment_dialog(page)
        monthly.click(timeout=5000)

    deadline = monotonic() + 6
    previous = None
    while monotonic() < deadline:
        _dismiss_blocking_payment_dialog(page)
        selected = monthly.evaluate(
            """el => {
                const control = el.closest('button, [role="tab"], [role="radio"], label') || el;
                const vals = ['aria-selected', 'aria-pressed', 'aria-checked', 'data-state']
                    .map(k => control.getAttribute(k))
                    .filter(v => v !== null);
                if (!vals.length) return true;
                return vals.some(v => ['true', 'active', 'checked', 'on'].includes(v));
            }"""
        )
        if not selected:
            try:
                monthly.click(timeout=2000)
            except Error:
                pass
            page.wait_for_timeout(250)
            continue

        text = _read_card_clean_text(card)
        parsed = extract_standard_seat_price(text)
        if parsed is not None and text == previous:
            is_zero, matched_price = parsed
            state = "eligible" if is_zero else "ineligible"
            filename = f"business_{uuid.uuid4().hex}.png"
            Path(SCREENSHOTS_DIR).mkdir(parents=True, exist_ok=True)
            card.screenshot(path=str(Path(SCREENSHOTS_DIR) / filename), animations="disabled")
            if _read_card_clean_text(card) == text:
                reason = (
                    f"Business Free tháng đầu ({matched_price})."
                    if is_zero
                    else f"Không có Business Free ({matched_price})."
                )
                return result(state, reason, filename)
            (Path(SCREENSHOTS_DIR) / filename).unlink(missing_ok=True)
        previous = text
        page.wait_for_timeout(250)

    return result("review", "Không xác định được ưu đãi Business Free trên thẻ giá.", _save_screenshot(card) or _save_screenshot(page))


def _finalize_binary_outcome(res):
    """Ensure top-level Business checks always return definitive ĐẠT or KHÔNG ĐẠT (never stuck in review)."""
    if res.get("status") == "eligible":
        return res
    out = dict(
        status="ineligible",
        label=LABELS["ineligible"],
        details=res.get("details") or "Không có ưu đãi Business Free.",
        screenshot=res.get("screenshot"),
    )
    if res.get("status") == "review":
        out["needs_manual"] = True
    return out


def check_business(account, headless=False):
    profile = Path(BASE_DIR) / "profiles" / f"profile_{account['id']}"
    profile.mkdir(parents=True, exist_ok=True)
    try:
        with sync_playwright() as playwright:
            context = playwright.chromium.launch_persistent_context(
                str(profile),
                executable_path=EDGE_EXECUTABLE if Path(EDGE_EXECUTABLE).exists() else None,
                headless=headless,
                locale="en-US",
                viewport={"width": 1280, "height": 900},
                args=[
                    "--disable-blink-features=AutomationControlled",
                    "--disable-extensions",
                    "--no-first-run",
                    "--no-default-browser-check",
                ],
            )
            page = None
            try:
                page = context.pages[0] if context.pages else context.new_page()
                page.set_default_timeout(10000)
                login_error = ensure_logged_in(page, context, account)
                if login_error is not None:
                    return _finalize_binary_outcome(login_error)
                return _finalize_binary_outcome(
                    inspect_page(page, account["account"], skip_initial_goto=True)
                )
            except Error as exc:
                shot = _save_screenshot(page) if page is not None else None
                short_err = str(exc).splitlines()[0][:140]
                return _finalize_binary_outcome(
                    result("review", f"Lỗi trình duyệt khi kiểm tra: {short_err}", shot)
                )
            finally:
                context.close()
    except Error:
        return _finalize_binary_outcome(
            result("review", "Không mở được hồ sơ Edge (hãy đóng cửa sổ đang mở hồ sơ này).")
        )
