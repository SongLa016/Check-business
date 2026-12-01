"""Open one interactive Business sign-in window using its saved profile."""
import sys
from pathlib import Path

from playwright.sync_api import Error, sync_playwright

from sheerid_checker import EDGE_EXECUTABLE


PASSWORD_OPTION = """
(() => {
  if (window !== window.top || location.origin !== 'https://auth.openai.com') return;
  let switched = false;
  const selectPassword = () => {
    if (switched || location.pathname.replace(/\\/$/, '') !== '/email-verification') return;
    for (const control of document.querySelectorAll('button, a, [role="button"]')) {
      if (control.innerText?.trim().toLowerCase() !== 'continue with password') continue;
      if (!control.getClientRects().length || getComputedStyle(control).visibility !== 'visible'
          || control.matches(':disabled, [aria-disabled="true"]')) continue;
      switched = true;
      control.click();
      break;
    }
  };
  new MutationObserver(selectPassword).observe(document, {
    childList: true, subtree: true, characterData: true, attributes: true
  });
  document.addEventListener('DOMContentLoaded', selectPassword);
})();
"""


def open_window(profile):
    with sync_playwright() as playwright:
        context = playwright.chromium.launch_persistent_context(
            str(profile), executable_path=EDGE_EXECUTABLE, headless=False, no_viewport=True
        )
        context.add_init_script(PASSWORD_OPTION)
        page = context.pages[0] if context.pages else context.new_page()
        try:
            page.goto("https://chatgpt.com/", wait_until="commit")
            context.wait_for_event("close", timeout=0)
        except Error:
            if context.pages:
                raise


if __name__ == "__main__":
    open_window(Path(sys.argv[1]))
