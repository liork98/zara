"""An ordinary Chrome window used to open product pages."""
import os
import time

from selenium import webdriver
from selenium.common.exceptions import TimeoutException, WebDriverException

from .zara import CheckFailed, Page

READ_PAGE = """
const payload = (window.zara && window.zara.viewPayload) || null;
// Akamai's bot check is served with HTTP 200, and must not count as a redesign
const challenge = !payload && !!document.querySelector(
  '#sec-if-cpt-container, #sec-cpt-if, meta[content*="bm-verify"]'
);
const navigation = performance.getEntriesByType('navigation')[0];
return {
  url: location.href,
  status: (navigation && navigation.responseStatus) || 0,
  ready: document.readyState !== 'loading',
  title: document.title,
  payload,
  challenge,
};
"""

FROM_CACHE = "return performance.getEntriesByType('navigation')[0]?.deliveryType === 'cache';"


class Browser:
    def __init__(self):
        self.driver = None

    def _start(self):
        # Don't use an outdated chromedriver from PATH: get the one matching Chrome
        os.environ["SE_SKIP_DRIVER_IN_PATH"] = "true"
        options = webdriver.ChromeOptions()
        options.page_load_strategy = "eager"
        options.add_argument("--disable-notifications")
        self.driver = webdriver.Chrome(options=options)
        self.driver.set_page_load_timeout(45)
        try:
            self.driver.minimize_window()
        except WebDriverException:
            pass  # a virtual screen on a server has nothing to minimize into

    def fetch(self, url):
        try:
            if not self.driver:
                self._start()
            # Clear the last page, so a failed load can't be read as this item's stock
            self.driver.get("about:blank")
            try:
                self.driver.get(url)
                # Zara lets Chrome cache pages for 10+ minutes, which would hide a restock
                if self.driver.execute_script(FROM_CACHE):
                    self.driver.refresh()
            except TimeoutException as error:
                raise CheckFailed("The page timed out") from error
            for attempt in range(10):
                page = Page(**self.driver.execute_script(READ_PAGE))
                if page.payload or page.status >= 400:
                    break
                time.sleep(1)
            if "-p" not in page.url:
                # Redirected away: don't let a cached redirect hide the product's return
                self.driver.execute_cdp_cmd("Network.clearBrowserCache", {})
            return page
        except CheckFailed:
            self.close()
            raise
        except Exception as error:  # a dead Chrome raises urllib3 errors as well as Selenium's
            self.close()
            reason = str(error).partition("\n")[0][:200]
            raise CheckFailed(f"Chrome error: {type(error).__name__}: {reason}") from error

    def close(self):
        if self.driver:
            try:
                self.driver.quit()
            except Exception:
                pass  # Chrome was already closed or has crashed
            self.driver = None
