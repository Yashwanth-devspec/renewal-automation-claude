"""Regression tests for Renewed-tab navigation. No real portal or messages."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="sr_renewed_nav_"))
sys.path.insert(0, str(ROOT))

import phase4_schedules as p4
from playwright.sync_api import Error, TimeoutError, sync_playwright


class TestRenewedNavigation(unittest.TestCase):
    def setUp(self):
        self.page = MagicMock()
        self.page.url = p4.PORTAL_URL + p4.PORTAL_RENEWAL_PATH
        for name in ("_wait_for_portal_ready", "_dismiss_renewal_popups",
                     "_visible_control", "_wait_for_renewed_view", "_is_login_page",
                     "_stop_requested", "_open_renewals_from_sidebar"):
            patcher = patch.object(p4, name)
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)
        self._is_login_page.return_value = False
        self._stop_requested.return_value = False
        self.tab = self._visible_control.return_value

    def test_direct_navigation_uses_visible_tab_and_confirms_view(self):
        p4._open_renewed_tab(self.page)
        self.page.goto.assert_called_once()
        self._open_renewals_from_sidebar.assert_not_called()
        self.tab.click.assert_called_once()
        self._wait_for_renewed_view.assert_called_once_with(self.page)

    def test_spa_redirect_even_when_goto_raises(self):
        def redirect(*args, **kwargs):
            self.page.url = p4.PORTAL_URL + "/home"
            raise Error("net::ERR_ABORTED")
        def sidebar(page):
            page.url = p4.PORTAL_URL + p4.PORTAL_RENEWAL_PATH
        self.page.goto.side_effect = redirect
        self._open_renewals_from_sidebar.side_effect = sidebar
        p4._open_renewed_tab(self.page)
        self.page.goto.assert_called_once()
        self._open_renewals_from_sidebar.assert_called_once_with(self.page)
        self.tab.click.assert_called_once()

    def test_tab_missing_on_direct_page_uses_sidebar(self):
        self._visible_control.side_effect = [TimeoutError("not rendered"), self.tab]
        p4._open_renewed_tab(self.page)
        self._open_renewals_from_sidebar.assert_called_once_with(self.page)
        self.tab.click.assert_called_once()

    def test_failed_selection_retries_then_saves_local_snapshot(self):
        self._wait_for_renewed_view.side_effect = TimeoutError("not selected")
        with patch.object(p4.chrome, "save_snapshot", return_value="test-snapshot") as snap:
            with self.assertRaisesRegex(RuntimeError, "after 2 attempts.*test-snapshot"):
                p4._open_renewed_tab(self.page)
        self.assertEqual(self.page.goto.call_count, 2)
        self.assertEqual(self.tab.click.call_count, 2)
        snap.assert_called_once_with(self.page, "renewed schedule navigation failed")

    def test_login_timeout_is_not_retried(self):
        self._wait_for_portal_ready.side_effect = p4.PortalLoginRequired("sign in")
        with patch.object(p4.chrome, "save_snapshot"):
            with self.assertRaises(p4.PortalLoginRequired):
                p4._open_renewed_tab(self.page)
        self.page.goto.assert_called_once()
        self.tab.click.assert_not_called()

    def test_stop_prevents_navigation(self):
        self._stop_requested.return_value = True
        with self.assertRaisesRegex(RuntimeError, "Stop requested"):
            p4._open_renewed_tab(self.page)
        self.page.goto.assert_not_called()

    def test_wrong_origin_is_rejected(self):
        self.page.url = "https://unrelated.example/renewal"
        with patch.object(p4.chrome, "save_snapshot"):
            with self.assertRaisesRegex(RuntimeError, "after 2 attempts"):
                p4._open_renewed_tab(self.page)
        self.tab.click.assert_not_called()


class TestRenewedSelectors(unittest.TestCase):
    def test_tab_name_supports_count_but_not_other_controls(self):
        for label in ("Renewed", "Renewed 12", "Renewed (1,200)"):
            self.assertTrue(p4._RENEWED_TAB_NAME.fullmatch(label), label)
        for label in ("Not Renewed", "Renewed In", "Policy Renewed Date", "Upcoming"):
            self.assertFalse(p4._RENEWED_TAB_NAME.fullmatch(label), label)

    def test_visible_filter_precedes_first_match(self):
        page = MagicMock()
        text = page.get_by_text.return_value
        result = p4._visible_control(page, p4._RENEWED_TAB_NAME, 123)
        text.filter.assert_called_with(visible=True)
        text.filter.return_value.first.wait_for.assert_called_once_with(state="visible", timeout=123)
        self.assertIs(result, text.filter.return_value.first)

    def test_stop_flag_matches_dashboard(self):
        from config import STOP_FLAG
        self.assertEqual(p4.STOP_FLAG, STOP_FLAG)
        with tempfile.TemporaryDirectory() as tmp:
            flag = Path(tmp) / ".stop_requested"
            with patch.object(p4, "STOP_FLAG", str(flag)):
                self.assertFalse(p4._stop_requested())
                flag.touch()
                self.assertTrue(p4._stop_requested())

    def test_filter_redirect_prevents_extraction(self):
        page = MagicMock()
        with patch.object(p4, "_open_renewed_tab"), \
             patch.object(p4, "_visible_control"), \
             patch.object(p4.time, "sleep"), \
             patch.object(p4, "_wait_for_renewed_view", side_effect=TimeoutError("gone")), \
             patch.object(p4.chrome, "save_snapshot") as snap:
            with self.assertRaisesRegex(RuntimeError, "no schedules will be read"):
                p4._apply_renewed_filter(page)
        snap.assert_called_once()


class TestRenewedPortalFixture(unittest.TestCase):
    """Exercise actual Playwright matching against synthetic HTML, if installed."""
    def setUp(self):
        pw = sync_playwright().start()
        self.addCleanup(pw.stop)
        if not Path(pw.chromium.executable_path).exists():
            self.skipTest("Playwright Chromium not installed")
        browser = pw.chromium.launch()
        self.addCleanup(browser.close)
        self.page = browser.new_page()
        self.page.route("**/*", lambda route: route.abort())

    def test_hidden_duplicate_and_badge(self):
        self.page.set_content("""
            <div style="display:none">Renewed</div>
            <button role="tab" aria-selected="false"
                onclick="this.setAttribute('aria-selected','true')">Renewed (23)</button>
            <button role="tab">Upcoming</button>
        """)
        p4._visible_control(self.page, p4._RENEWED_TAB_NAME, 1000, ("tab",)).click()
        self.assertEqual(self.page.get_by_role("tab", selected=True).inner_text(), "Renewed (23)")

    def test_home_redirect_sidebar_and_empty_renewed_list(self):
        def handle(route):
            url = route.request.url
            if url == p4.PORTAL_URL + p4.PORTAL_RENEWAL_PATH:
                route.fulfill(status=302, headers={"Location": p4.PORTAL_URL + "/home"})
            elif url == p4.PORTAL_URL + "/home":
                route.fulfill(content_type="text/html", body='<a href="/renewal?from=sidebar">Renewals</a>')
            else:
                route.fulfill(content_type="text/html", body="""
                    <div style="display:none">Renewed</div>
                    <button role="tab" aria-selected="true">Upcoming</button>
                    <button role="tab" aria-selected="false" onclick="
                        document.querySelector('[aria-selected=true]').setAttribute('aria-selected','false');
                        this.setAttribute('aria-selected','true')">Renewed 0</button>
                """)
        self.page.route(p4.PORTAL_URL + "/**", handle)
        with patch.object(p4.time, "sleep"), patch.object(p4, "_stop_requested", return_value=False):
            p4._open_renewed_tab(self.page)
        self.assertEqual(self.page.get_by_role("tab", selected=True).inner_text(), "Renewed 0")


if __name__ == "__main__":
    unittest.main()
