import unittest
import asyncio
import datetime
import json
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

import pyotp
from playwright.sync_api import sync_playwright
import app
import business_checker
import sheerid_checker

from business_checker import classify_card


class BusinessCardTests(unittest.TestCase):
    def test_reference_and_ordinary_price(self):
        base = "Business\nAnnual Monthly\nFor growing teams\n"
        promo = "5 free Standard seats for your first month\nClaim special offer\n"
        seats = "Standard seat\nBest for everyday work\n{} / month\nPremium seat\n₫3,245,000 / month"
        self.assertEqual(classify_card(base + promo + seats.format("₫649,000 ₫0")), "eligible")
        self.assertEqual(classify_card(base + "Get Business\n" + seats.format("$25")), "ineligible")

    def test_vietnamese_business_card_and_browser_capture(self):
        vi_eligible = (
            "Mua ngay để nhận hạn mức sử dụng gấp đôi đến hết 31/12\n"
            "Business\nHằng năm\nHằng tháng\nDành cho các nhóm đang phát triển\n"
            "Miễn phí 5 suất người dùng Tiêu chuẩn trong tháng đầu tiên\n"
            "Nhận ưu đãi đặc biệt\n"
            "Suất người dùng tiêu chuẩn\nPhù hợp nhất cho công việc hằng ngày\n649.000 ₫ 0 ₫ / tháng\n"
            "Suất người dùng Cao cấp\n3.245.000 ₫ / tháng"
        )
        vi_ineligible = (
            "Business\nHằng năm\nHằng tháng\n"
            "Mua ngay\n"
            "Suất người dùng tiêu chuẩn\n649.000 ₫ / tháng\n"
            "Suất người dùng Cao cấp\n3.245.000 ₫ / tháng"
        )
        self.assertEqual(classify_card(vi_eligible), "eligible")
        self.assertEqual(classify_card(vi_ineligible), "ineligible")

        base_profile = """<button data-testid="accounts-profile-button">Profile</button>
        <div role="menu">demo@example.test</div>"""
        pricing_card = """<article>
          <div>Mua ngay để nhận hạn mức sử dụng gấp đôi đến hết 31/12</div>
          <h2>Business</h2><button>Hằng năm</button><button aria-pressed="true">Hằng tháng</button>
          <p>Miễn phí 5 suất người dùng Tiêu chuẩn trong tháng đầu tiên</p>
          <button>Nhận ưu đãi đặc biệt</button>
          <p>Suất người dùng tiêu chuẩn</p><p>649.000 ₫ 0 ₫ / tháng</p>
          <p>Suất người dùng Cao cấp</p><p>3.245.000 ₫ / tháng</p>
        </article>"""
        with tempfile.TemporaryDirectory() as folder, patch.object(business_checker, "SCREENSHOTS_DIR", folder), sync_playwright() as playwright:
            edge = business_checker.EDGE_EXECUTABLE
            browser = playwright.chromium.launch(executable_path=edge if Path(edge).exists() else None)
            page = browser.new_page()
            page.route(
                "**/*",
                lambda route: route.fulfill(
                    content_type="text/html; charset=utf-8",
                    body=base_profile + (pricing_card if "cta_tab=business" in route.request.url else ""),
                ),
            )
            checked = business_checker.inspect_page(page, "demo@example.test")
            self.assertEqual(checked["status"], "eligible")
            self.assertEqual(checked["label"], "ĐẠT")
            self.assertTrue((Path(folder) / checked["screenshot"]).is_file())
            self.assertEqual(page.url, business_checker.BUSINESS_PRICING_URL)
            browser.close()

    def test_upgrade_plan_menu_to_business_tab_flow(self):
        events = []

        def handle_route(route):
            url = route.request.url
            if url == "https://chatgpt.com/api/auth/session":
                route.fulfill(
                    content_type="application/json",
                    body=json.dumps({"user": {"name": "Truong Kim Ngan", "email": "demo@example.test"}}),
                )
                return
            if url.startswith("https://chatgpt.com/"):
                body = """
                <button data-testid="accounts-profile-button" onclick="document.getElementById('profile-menu').hidden = false;">Truong Kim Ngan</button>
                <div id="profile-menu" role="menu" hidden>
                  <div>Truong Kim Ngan</div>
                  <div>Free</div>
                  <button onclick="document.getElementById('profile-menu').hidden = true; document.getElementById('upgrade-modal').hidden = false;">Upgrade plan</button>
                  <button>Log out</button>
                </div>
                <div id="upgrade-modal" hidden>
                  <h1>Upgrade your plan</h1>
                  <button role="tab" aria-selected="true" onclick="window.__selectTab('personal')">Personal</button>
                  <button role="tab" aria-selected="false" onclick="window.__selectTab('business')">Business</button>
                  <div id="personal-plans">
                    <article><h2>Free</h2><p>$0 / month</p></article>
                    <article><h2>Plus</h2><p>$20 / month</p></article>
                  </div>
                  <div id="business-plans" hidden>
                    <article>
                      <h2>Business</h2>
                      <button aria-pressed="true">Monthly</button>
                      <p>5 free Standard seats for your first month</p>
                      <button>Claim special offer</button>
                      <p>Standard seat</p><p>₫0 / month</p>
                      <p>Premium seat</p><p>$125 / month</p>
                    </article>
                  </div>
                </div>
                <script>
                  window.__selectTab = (tab) => {
                    document.getElementById('personal-plans').hidden = (tab !== 'personal');
                    document.getElementById('business-plans').hidden = (tab !== 'business');
                  };
                </script>
                """
                route.fulfill(content_type="text/html; charset=utf-8", body=body)
                return
            route.fulfill(status=404, body="")

        with tempfile.TemporaryDirectory() as folder, patch.object(business_checker, "SCREENSHOTS_DIR", folder), sync_playwright() as playwright:
            edge = business_checker.EDGE_EXECUTABLE
            browser = playwright.chromium.launch(executable_path=edge if Path(edge).exists() else None)
            page = browser.new_page()
            page.route("**/*", handle_route)
            checked = business_checker.inspect_page(page, "demo@example.test")
            self.assertEqual(checked["status"], "eligible")
            self.assertEqual(checked["label"], "ĐẠT")
            self.assertTrue((Path(folder) / checked["screenshot"]).is_file())
            self.assertEqual(business_checker.inspect_page(page, "other@example.test")["status"], "review")
            browser.close()

    def test_universal_zero_and_nonzero_currency_rules(self):
        for card in [
            "Business Monthly Buy now for 2× usage through Dec 31",
            "Business Monthly Standard seat Premium seat $25 / month",
        ]:
            with self.subTest(card=card):
                self.assertEqual(classify_card(card), "review")

        for zero_price in [
            "₫0 / month",
            "0 ₫ / tháng",
            "0 đồng / tháng",
            "0đ / tháng",
            "$0 / month",
            "$0.00 / month",
            "0 € / tháng",
            "0,00 € / tháng",
            "€0 / month",
            "£0 / month",
            "¥0 / month",
            "₩0 / month",
            "₹0 / month",
            "US$0 / month",
            "CA$0 / month",
            "R$0,00 / month",
            "0 USD / month",
            "PLN 0 / month",
            "0 kr / month",
        ]:
            card = f"Business Monthly Standard seat {zero_price} Premium seat $125 / month"
            with self.subTest(zero_price=zero_price):
                self.assertEqual(classify_card(card), "eligible")

        for paid_price in [
            "26 € / tháng",
            "€26 / month",
            "$25 / month",
            "$10 / month",
            "649.000 ₫ / tháng",
            "¥3,800 / month",
            "30 USD / month",
            "R$150 / month",
        ]:
            card = f"Business Hằng tháng Suất người dùng tiêu chuẩn {paid_price} Suất người dùng Cao cấp 130 € / tháng"
            with self.subTest(paid_price=paid_price):
                self.assertEqual(classify_card(card), "ineligible")

    def test_radix_open_dialog_and_side_by_side_plus_card(self):
        """Regression test for <div role='dialog' data-state='open'> + plain Monthly button + Plus card alongside Business."""
        html = """
        <button data-testid="accounts-profile-button" onclick="document.getElementById('m').hidden=false">P</button>
        <div id="m" role="menu" hidden>
          <div>demo@example.test</div>
          <button onclick="document.getElementById('m').hidden=true; document.getElementById('dlg').hidden=false;">Upgrade plan</button>
        </div>
        <div id="dlg" role="dialog" data-state="open" hidden>
          <div>
            <label onclick="document.getElementById('biz-wrap').hidden=true">Personal</label>
            <label onclick="document.getElementById('biz-wrap').hidden=false">Business</label>
          </div>
          <div id="biz-wrap" hidden>
            <article>
              <h2>Plus</h2>
              <p>Gói đang dùng</p>
              <p>€23 / tháng</p>
            </article>
            <article>
              <div>Business</div>
              <button>Hằng năm</button>
              <button>Hằng tháng</button>
              <button>Nâng cấp lên gói Business</button>
              <p>Suất người dùng tiêu chuẩn</p><p>26 € / tháng</p>
              <p>Suất người dùng Cao cấp</p><p>130 € / tháng</p>
            </article>
          </div>
        </div>
        """
        with tempfile.TemporaryDirectory() as folder, patch.object(business_checker, "SCREENSHOTS_DIR", folder), sync_playwright() as playwright:
            edge = business_checker.EDGE_EXECUTABLE
            browser = playwright.chromium.launch(executable_path=edge if Path(edge).exists() else None)
            page = browser.new_page()
            page.route("**/*", lambda route: route.fulfill(content_type="text/html; charset=utf-8", body=html))
            checked = business_checker.inspect_page(page, "demo@example.test")
            self.assertEqual(checked["status"], "ineligible")
            self.assertEqual(checked["label"], "KHÔNG ĐẠT")
            self.assertIn("26 € / tháng", checked["details"])
            self.assertTrue((Path(folder) / checked["screenshot"]).is_file())
            browser.close()

    def test_odometer_digits_strikethrough_and_payment_dialog(self):
        """Regression test for live ChatGPT aria-hidden odometer wheels, strikethrough old prices, and Review payment method dialog."""
        html = """
        <button data-testid="accounts-profile-button">P</button>
        <div role="menu">demo@example.test</div>
        <div role="dialog" data-state="open">
          <h1>Upgrade your plan</h1>
          <button aria-label="Close pricing">X</button>
          <article>
            <h3>Business</h3>
            <div role="radiogroup" aria-label="Billing period">
              <div data-state="closed"><button type="button" role="radio" data-state="on" aria-checked="true" onclick="window.__setPeriod('annual')">Annual</button></div>
              <div data-state="closed"><button type="button" role="radio" data-state="off" aria-checked="false" id="m-btn" onclick="window.__setPeriod('monthly')">Monthly</button></div>
            </div>
            <p>5 free Standard seats for your first month</p>
            <button>Claim special offer</button>
            <p>Standard seat</p>
            <div id="std-price">
              <span style="text-decoration: line-through">₫649,000</span>
              <span>₫519,000</span>
              <span aria-hidden="true">₫<span>0\n1\n2\n3\n4\n5\n6\n7\n8\n9</span></span>
              <span>/ month</span>
            </div>
            <p>Premium seat</p>
            <div><span>₫2,595,000</span><span aria-hidden="true">0\n1\n2\n3\n4\n5\n6\n7\n8\n9</span><span>/ month</span></div>
          </article>
        </div>
        <div id="pay-dlg" role="dialog" data-state="open" style="position:fixed;inset:0;z-index:99;">
          <h2>Review payment method</h2>
          <p>Go plan failed to renew</p>
          <button type="button" onclick="document.getElementById('pay-dlg').hidden=true"><span>Close dialog</span></button>
          <button type="button">Pay now</button>
        </div>
        <script>
          window.__setPeriod = (p) => {
            const m = document.getElementById('m-btn');
            if (p === 'monthly') {
              m.setAttribute('data-state', 'on');
              m.setAttribute('aria-checked', 'true');
              document.getElementById('std-price').innerHTML =
                '<span style="text-decoration: line-through">₫649,000</span> <span>₫0</span> <span aria-hidden="true">₫0123456789</span> <span>/ month</span>';
            }
          };
        </script>
        """
        with tempfile.TemporaryDirectory() as folder, patch.object(business_checker, "SCREENSHOTS_DIR", folder), sync_playwright() as playwright:
            edge = business_checker.EDGE_EXECUTABLE
            browser = playwright.chromium.launch(executable_path=edge if Path(edge).exists() else None)
            page = browser.new_page()
            page.route("**/*", lambda route: route.fulfill(content_type="text/html; charset=utf-8", body=html))
            checked = business_checker._finalize_binary_outcome(
                business_checker.inspect_page(page, "demo@example.test")
            )
            self.assertEqual(checked["status"], "eligible")
            self.assertEqual(checked["label"], "ĐẠT")
            self.assertIn("₫0 / month", checked["details"])
            self.assertTrue((Path(folder) / checked["screenshot"]).is_file())
            # Also verify binary outcome converts review -> KHÔNG ĐẠT with reason preserved
            non_match = business_checker._finalize_binary_outcome(
                business_checker.inspect_page(page, "wrong@example.test")
            )
            self.assertEqual(non_match["status"], "ineligible")
            self.assertEqual(non_match["label"], "KHÔNG ĐẠT")
            browser.close()

    def test_server_clock_skew_totp_sync_and_iphone_prompt_escape(self):
        secret = "JBSWY3DPEHPK3PXP"
        fake_offset = 65.0  # Simulate PC clock 65s behind OpenAI server
        events = []

        def handle_route(route):
            url = route.request.url
            if url.startswith("https://chatgpt.com/"):
                if "done=1" in url:
                    body = '<button data-testid="accounts-profile-button">P</button><div role="menu">demo@example.test</div>'
                else:
                    body = '<button data-testid="login-button" onclick="location.href=\'https://auth.openai.com/device\'">Log in</button>'
                route.fulfill(content_type="text/html; charset=utf-8", body=body)
                return
            if url == "https://auth.openai.com/device":
                body = """
                <h1>Open ChatGPT on your iPhone</h1>
                <p>Open the app where you're already signed in, then approve this request to continue.</p>
                <button>Resend prompt</button>
                <button onclick="location.href='https://auth.openai.com/email-verification'">Try with email</button>
                """
                route.fulfill(content_type="text/html; charset=utf-8", body=body)
                return
            if url == "https://auth.openai.com/email-verification":
                body = """
                <h1>Check your inbox</h1>
                <button onclick="location.href='https://auth.openai.com/log-in/password'">Continue with password</button>
                """
                route.fulfill(content_type="text/html; charset=utf-8", body=body)
                return
            if url == "https://auth.openai.com/log-in/password":
                body = """
                <form onsubmit="event.preventDefault(); location.href='https://auth.openai.com/mfa-challenge';">
                  <input type="password" />
                  <button type="submit">Continue</button>
                </form>
                """
                route.fulfill(content_type="text/html; charset=utf-8", body=body)
                return
            if url == "https://auth.openai.com/mfa-challenge":
                body = """
                <form onsubmit="event.preventDefault(); fetch('/api/mfa', {method:'POST', body:document.getElementById('c').value}).then(() => location.href='https://chatgpt.com/?done=1');">
                  <input name="code" id="c" />
                  <button type="submit">Continue</button>
                </form>
                """
                route.fulfill(content_type="text/html; charset=utf-8", body=body)
                return
            if url == "https://auth.openai.com/api/mfa":
                events.append(route.request.post_data)
                route.fulfill(status=200, body="ok")
                return
            route.fulfill(status=404, body="")

        with tempfile.TemporaryDirectory() as folder, patch.object(business_checker, "SCREENSHOTS_DIR", folder), patch.object(sheerid_checker, "get_server_time_offset", return_value=fake_offset), sync_playwright() as playwright:
            edge = business_checker.EDGE_EXECUTABLE
            browser = playwright.chromium.launch(executable_path=edge if Path(edge).exists() else None)
            context = browser.new_context()
            page = context.new_page()
            page.route("**/*", handle_route)
            err = business_checker.ensure_logged_in(
                page,
                context,
                {"id": "t_skew", "account": "demo@example.test", "password": "Pass!", "two_fa": secret},
                timeout_sec=15,
            )
            self.assertIsNone(err)
            self.assertEqual(len(events), 1)
            server_dt = datetime.datetime.fromtimestamp(time.time() + fake_offset)
            self.assertTrue(pyotp.TOTP(secret).verify(events[0], for_time=server_dt, valid_window=1))
            browser.close()

    def test_selected_accounts_only_and_student_result_preserved(self):
        accounts = [{"id": "a", "account": "a@example.test", "status": "claimed"},
                    {"id": "b", "account": "b@example.test", "status": "eligible"}]
        with tempfile.TemporaryDirectory() as folder, patch.object(app, "DATA_FILE", str(Path(folder) / "accounts.json")), patch.object(app, "check_business", return_value={"label": "ĐẠT"}) as checker, patch.object(app, "check_account_sheerid", side_effect=AssertionError):
            app.save_accounts(accounts)
            async def run():
                tasks = app.BackgroundTasks()
                await app.start_business(app.BatchCheckRequest(account_ids=["b"]), tasks)
                await tasks()
            asyncio.run(run())
            first, second = app.load_accounts()
            self.assertEqual(first, accounts[0])
            self.assertEqual(second["status"], "eligible")
            self.assertEqual(second["business"]["label"], "ĐẠT")
            self.assertEqual(checker.call_args.args[0], {"id": "b", "account": "b@example.test"})

    def test_browser_evidence_and_identity(self):
        html = """<button data-testid="accounts-profile-button">Profile</button>
        <div role="menu">demo@example.test</div><p>someone@example.test</p>
        <article><h2>Business</h2><button aria-pressed="true">Monthly</button>
        <p>5 free Standard seats for your first month</p><button>Claim special offer</button>
        <p>Standard seat</p><p>₫0 / month</p><p>Premium seat</p><p>$125 / month</p></article>"""
        with tempfile.TemporaryDirectory() as folder, patch.object(business_checker, "SCREENSHOTS_DIR", folder), sync_playwright() as playwright:
            edge = business_checker.EDGE_EXECUTABLE
            browser = playwright.chromium.launch(executable_path=edge if Path(edge).exists() else None)
            page = browser.new_page()
            page.route("**/*", lambda route: route.fulfill(content_type="text/html; charset=utf-8", body=html))
            checked = business_checker.inspect_page(page, "demo@example.test")
            self.assertEqual(checked["status"], "eligible")
            self.assertTrue((Path(folder) / checked["screenshot"]).is_file())
            html = html.replace("5 free Standard seats for your first month", "").replace("Claim special offer", "Get Business").replace("₫0", "$25")
            self.assertEqual(business_checker.inspect_page(page, "demo@example.test")["status"], "ineligible")
            self.assertEqual(business_checker.inspect_page(page, "someone@example.test")["status"], "review")
            browser.close()

    def test_automated_login_continue_with_password_and_totp(self):
        secret = "JBSWY3DPEHPK3PXP"
        events = []

        def handle_route(route):
            url = route.request.url
            if url.startswith("https://chatgpt.com/auth/login"):
                route.fulfill(status=302, headers={"Location": "https://auth.openai.com/log-in"}, body="")
                return
            if url.startswith("https://chatgpt.com/"):
                if "logged_in=1" in url or events and events[-1] == "mfa_ok":
                    body = """
                    <button data-testid="accounts-profile-button">Profile</button>
                    <div role="menu">demo@example.test</div>
                    """
                else:
                    body = """<button data-testid="login-button" onclick="location.href='https://auth.openai.com/log-in'">Log in</button>"""
                route.fulfill(content_type="text/html; charset=utf-8", body=body)
                return
            if url == "https://auth.openai.com/log-in":
                body = """
                <form onsubmit="event.preventDefault(); window.__submitEmail();">
                  <input type="email" name="email" id="email" />
                  <button type="submit">Continue</button>
                </form>
                <script>
                  window.__submitEmail = () => {
                    fetch('/api/email', {method:'POST', body: document.getElementById('email').value})
                      .then(() => location.href = 'https://auth.openai.com/email-verification');
                  };
                </script>
                """
                route.fulfill(content_type="text/html; charset=utf-8", body=body)
                return
            if url == "https://auth.openai.com/api/email":
                events.append(("email", route.request.post_data))
                route.fulfill(status=200, body="ok")
                return
            if url == "https://auth.openai.com/email-verification":
                body = """
                <h1>Check your inbox</h1>
                <p>We sent a code to demo@example.test</p>
                <input name="code" autocomplete="one-time-code" oninput="window.__badEmailCode(this.value)" />
                <button type="button" onclick="location.href='https://auth.openai.com/log-in/password'">Continue with password</button>
                <script>
                  window.__badEmailCode = (v) => fetch('/api/bad-email-code', {method:'POST', body: v});
                </script>
                """
                route.fulfill(content_type="text/html; charset=utf-8", body=body)
                return
            if url == "https://auth.openai.com/api/bad-email-code":
                events.append(("bad_email_code", route.request.post_data))
                route.fulfill(status=200, body="ok")
                return
            if url == "https://auth.openai.com/log-in/password":
                body = """
                <form onsubmit="event.preventDefault(); window.__submitPwd();">
                  <input type="password" name="password" id="pwd" />
                  <button type="submit">Continue</button>
                </form>
                <script>
                  window.__submitPwd = () => {
                    fetch('/api/pwd', {method:'POST', body: document.getElementById('pwd').value})
                      .then(() => location.href = 'https://auth.openai.com/mfa-challenge');
                  };
                </script>
                """
                route.fulfill(content_type="text/html; charset=utf-8", body=body)
                return
            if url == "https://auth.openai.com/api/pwd":
                events.append(("pwd", route.request.post_data))
                route.fulfill(status=200, body="ok")
                return
            if url == "https://auth.openai.com/mfa-challenge":
                body = """
                <h1>Verify your identity</h1>
                <p>Enter the 6-digit code from your authenticator app</p>
                <form onsubmit="event.preventDefault(); window.__submitMfa();">
                  <input name="code" autocomplete="one-time-code" id="mfa" />
                  <button type="submit">Continue</button>
                </form>
                <script>
                  window.__submitMfa = () => {
                    fetch('/api/mfa', {method:'POST', body: document.getElementById('mfa').value})
                      .then(() => location.href = 'https://chatgpt.com/?logged_in=1');
                  };
                </script>
                """
                route.fulfill(content_type="text/html; charset=utf-8", body=body)
                return
            if url == "https://auth.openai.com/api/mfa":
                events.append(("mfa", route.request.post_data))
                events.append("mfa_ok")
                route.fulfill(status=200, body="ok")
                return
            route.fulfill(status=404, body="")

        with tempfile.TemporaryDirectory() as folder, patch.object(business_checker, "SCREENSHOTS_DIR", folder), sync_playwright() as playwright:
            edge = business_checker.EDGE_EXECUTABLE
            browser = playwright.chromium.launch(executable_path=edge if Path(edge).exists() else None)
            context = browser.new_context()
            page = context.new_page()
            page.route("**/*", handle_route)
            err = business_checker.ensure_logged_in(
                page,
                context,
                {"id": "t1", "account": "demo@example.test", "password": "MyPass@123", "two_fa": secret},
                timeout_sec=20,
            )
            self.assertIsNone(err)
            self.assertEqual(events[0], ("email", "demo@example.test"))
            self.assertFalse(any(isinstance(e, tuple) and e[0] == "bad_email_code" for e in events))
            self.assertIn(("pwd", "MyPass@123"), events)
            mfa_submissions = [e[1] for e in events if isinstance(e, tuple) and e[0] == "mfa"]
            self.assertEqual(len(mfa_submissions), 1)
            synced_dt = datetime.datetime.fromtimestamp(time.time() + sheerid_checker.get_server_time_offset())
            self.assertTrue(pyotp.TOTP(secret).verify(mfa_submissions[0], for_time=synced_dt, valid_window=1))
            browser.close()

    def test_cookie_consent_submit_is_ignored_in_favor_of_auth_dialog_form(self):
        events = []

        def handle_route(route):
            url = route.request.url
            if url == "https://chatgpt.com/":
                body = """
                <dialog id="cookie-consent" open>
                  <button type="submit" name="action" value="reject" onclick="fetch('/api/cookie-reject', {method:'POST'})">Reject optional</button>
                </dialog>
                <dialog id="mobile-auth-dialog" open style="position:fixed;inset:0;z-index:99;">
                  <form onsubmit="event.preventDefault(); fetch('/api/dialog-email', {method:'POST', body:document.getElementById('mobile-auth-email').value}).then(() => location.href='https://auth.openai.com/log-in/password');">
                    <button type="submit"></button>
                    <input type="email" name="login_hint" id="mobile-auth-email" />
                    <button type="submit">Continue</button>
                  </form>
                </dialog>
                """
                route.fulfill(content_type="text/html; charset=utf-8", body=body)
                return
            if url == "https://chatgpt.com/api/cookie-reject":
                events.append("cookie_reject")
                route.fulfill(status=200, body="ok")
                return
            if url == "https://chatgpt.com/api/dialog-email":
                events.append(("dialog_email", route.request.post_data))
                route.fulfill(status=200, body="ok")
                return
            if url == "https://auth.openai.com/log-in/password":
                body = """
                <form onsubmit="event.preventDefault(); fetch('/api/pwd', {method:'POST', body:document.getElementById('pwd').value}).then(() => location.href='https://chatgpt.com/?ok=1');">
                  <input type="password" id="pwd" />
                  <button type="submit">Continue</button>
                </form>
                """
                route.fulfill(content_type="text/html; charset=utf-8", body=body)
                return
            if url == "https://auth.openai.com/api/pwd":
                events.append(("pwd", route.request.post_data))
                route.fulfill(status=200, body="ok")
                return
            if url.startswith("https://chatgpt.com/?ok=1"):
                route.fulfill(content_type="text/html; charset=utf-8", body='<button data-testid="accounts-profile-button">Profile</button><div role="menu">demo@example.test</div>')
                return
            route.fulfill(status=404, body="")

        with tempfile.TemporaryDirectory() as folder, patch.object(business_checker, "SCREENSHOTS_DIR", folder), sync_playwright() as playwright:
            edge = business_checker.EDGE_EXECUTABLE
            browser = playwright.chromium.launch(executable_path=edge if Path(edge).exists() else None)
            context = browser.new_context()
            page = context.new_page()
            page.set_default_timeout(5000)
            page.route("**/*", handle_route)
            err = business_checker.ensure_logged_in(
                page,
                context,
                {"id": "t_cookie", "account": "demo@example.test", "password": "MyPass@123", "two_fa": ""},
                timeout_sec=15,
            )
            self.assertIsNone(err)
            self.assertNotIn("cookie_reject", events)
            self.assertIn(("dialog_email", "demo@example.test"), events)
            self.assertIn(("pwd", "MyPass@123"), events)
            browser.close()

    def test_email_verification_without_continue_with_password_returns_review(self):
        events = []

        def handle_route(route):
            url = route.request.url
            if url.startswith("https://chatgpt.com/"):
                route.fulfill(content_type="text/html; charset=utf-8", body='<button data-testid="login-button" onclick="location.href=\'https://auth.openai.com/email-verification\'">Log in</button>')
                return
            if url == "https://auth.openai.com/email-verification":
                body = """
                <h1>Check your inbox</h1>
                <p>We sent a code to demo@example.test</p>
                <input name="code" autocomplete="one-time-code" oninput="fetch('/api/typed', {method:'POST', body:this.value})" />
                """
                route.fulfill(content_type="text/html; charset=utf-8", body=body)
                return
            if url == "https://auth.openai.com/api/typed":
                events.append(route.request.post_data)
                route.fulfill(status=200, body="ok")
                return
            route.fulfill(status=404, body="")

        with tempfile.TemporaryDirectory() as folder, patch.object(business_checker, "SCREENSHOTS_DIR", folder), sync_playwright() as playwright:
            edge = business_checker.EDGE_EXECUTABLE
            browser = playwright.chromium.launch(executable_path=edge if Path(edge).exists() else None)
            context = browser.new_context()
            page = context.new_page()
            page.route("**/*", handle_route)
            res = business_checker.ensure_logged_in(
                page,
                context,
                {"id": "t2", "account": "demo@example.test", "password": "MyPass@123", "two_fa": "JBSWY3DPEHPK3PXP"},
                timeout_sec=15,
            )
            self.assertIsNotNone(res)
            self.assertEqual(res["status"], "review")
            self.assertIn("Continue with password", res["details"])
            self.assertEqual(events, [])
            self.assertTrue((Path(folder) / res["screenshot"]).is_file())
            browser.close()

    def test_bulk_three_field_business_import_and_batch_credentials(self):
        raw = "u1@example.test|Pass1!|JBSWY3DPEHPK3PXP\nu2@example.test|Pass2!|HXDMVJECJJWSRB3H"
        with tempfile.TemporaryDirectory() as folder, patch.object(app, "DATA_FILE", str(Path(folder) / "accounts.json")), patch.object(app, "check_business", return_value={"status": "eligible", "label": "ĐẠT", "details": "5 Standard seats miễn phí tháng đầu.", "screenshot": None}) as checker, patch.object(app, "check_account_sheerid", side_effect=AssertionError):
            async def run():
                tasks = app.BackgroundTasks()
                res = await app.bulk_import(
                    app.BulkImportRequest(raw_text=raw, check_mode="business", auto_start_check=True, headless=True),
                    tasks,
                )
                self.assertTrue(res["success"])
                await tasks()
            asyncio.run(run())
            accounts = app.load_accounts()
            self.assertEqual(len(accounts), 2)
            self.assertEqual(accounts[0]["link"], "")
            self.assertEqual(accounts[1]["link"], "")
            self.assertEqual(accounts[0]["business"]["status"], "eligible")
            self.assertEqual(accounts[1]["business"]["status"], "eligible")
            self.assertEqual(checker.call_count, 2)
            first_arg = checker.call_args_list[0].args[0]
            self.assertEqual(first_arg["account"], "u1@example.test")
            self.assertEqual(first_arg["password"], "Pass1!")
            self.assertEqual(first_arg["two_fa"], "JBSWY3DPEHPK3PXP")
