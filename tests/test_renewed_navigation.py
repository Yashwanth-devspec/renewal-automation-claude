"""Regression tests for signed-in Renewed navigation and date selection."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.parse import urlsplit, quote

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="sr_renewed_nav_"))
sys.path.insert(0, str(ROOT))

import phase4_schedules as p4
from playwright.sync_api import Error, TimeoutError, sync_playwright


class TestRenewedNavigation(unittest.TestCase):
    def setUp(self):
        self.page = MagicMock()
        self.page.url = "about:blank"
        for name in ("_wait_for_portal_ready", "_dismiss_renewal_popups",
                     "_visible_control", "_wait_for_renewed_view", "_is_login_page",
                     "_stop_requested", "_open_renewals_from_sidebar",
                     "_authenticated_navigation_visible"):
            patcher = patch.object(p4, name)
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)
        self._is_login_page.return_value = False
        self._stop_requested.return_value = False
        self._authenticated_navigation_visible.return_value = False
        self.tab = self._visible_control.return_value

    def test_home_navigation_then_wait_then_sidebar(self):
        events = []
        def home(url, **kw):
            events.append("home")
            self.assertEqual(url, p4.PORTAL_URL)
            self.page.url = url + "/home"
        def ready(page):
            events.append("login completed")
        def sidebar(page):
            events.append("sidebar")
            self.page.url = p4.PORTAL_URL + p4.PORTAL_RENEWAL_PATH
        self.page.goto.side_effect = home
        self._wait_for_portal_ready.side_effect = ready
        self._open_renewals_from_sidebar.side_effect = sidebar
        self.tab.click.side_effect = lambda **kw: events.append("renewed")
        p4._open_renewed_tab(self.page)
        self.assertEqual(events, ["home", "login completed", "sidebar", "renewed"])
        self._wait_for_renewed_view.assert_called_once_with(self.page)

    def test_pending_otp_is_not_reloaded(self):
        self.page.url = p4.PORTAL_URL + "/login"
        self._is_login_page.return_value = True
        def ready(page):
            self.page.url = p4.PORTAL_URL + "/home"
            self._is_login_page.return_value = False
        self._wait_for_portal_ready.side_effect = ready
        self._open_renewals_from_sidebar.side_effect = lambda page: setattr(page, "url", p4.PORTAL_URL + "/renewal")
        p4._open_renewed_tab(self.page)
        self.page.goto.assert_not_called()
        self.tab.click.assert_called_once()

    def test_spa_home_redirect_even_when_goto_raises(self):
        def redirect(*args, **kwargs):
            self.page.url = p4.PORTAL_URL + "/home"
            raise Error("net::ERR_ABORTED")
        self.page.goto.side_effect = redirect
        self._open_renewals_from_sidebar.side_effect = lambda page: setattr(page, "url", p4.PORTAL_URL + "/renewal")
        p4._open_renewed_tab(self.page)
        self.page.goto.assert_called_once_with(p4.PORTAL_URL, wait_until="domcontentloaded", timeout=60_000)
        self.tab.click.assert_called_once()

    def test_failed_selection_retries_then_saves_local_snapshot(self):
        self.page.url = p4.PORTAL_URL + p4.PORTAL_RENEWAL_PATH
        self._authenticated_navigation_visible.return_value = True
        self._wait_for_renewed_view.side_effect = TimeoutError("not selected")
        with patch.object(p4.chrome, "save_snapshot", return_value="test-snapshot") as snap:
            with self.assertRaisesRegex(RuntimeError, "after 2 attempts.*test-snapshot"):
                p4._open_renewed_tab(self.page)
        self.page.goto.assert_not_called()
        self.assertEqual(self.tab.click.call_count, 2)
        snap.assert_called_once_with(self.page, "renewed schedule navigation failed")

    def test_login_timeout_never_navigates_to_renewals(self):
        self._wait_for_portal_ready.side_effect = p4.PortalLoginRequired("sign in")
        with patch.object(p4.chrome, "save_snapshot"):
            with self.assertRaises(p4.PortalLoginRequired):
                p4._open_renewed_tab(self.page)
        self.page.goto.assert_called_once_with(p4.PORTAL_URL, wait_until="domcontentloaded", timeout=60_000)
        self._open_renewals_from_sidebar.assert_not_called()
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

    def test_login_wait_requires_authenticated_navigation_not_blank_page(self):
        page = MagicMock()
        with patch.object(p4, "_is_login_page", side_effect=[True, True, False, False, False]), \
             patch.object(p4, "_authenticated_navigation_visible", side_effect=[False, False, False, True, True]) as auth, \
             patch.object(p4, "_stop_requested", return_value=False), patch.object(p4.time, "sleep"), \
             patch.object(p4, "log") as log:
            p4._wait_for_portal_ready(page)
        self.assertEqual(auth.call_count, 5)
        page.goto.assert_not_called()
        self.assertTrue(any("ACTION REQUIRED" in c.args[0] for c in log.call_args_list))
        self.assertTrue(any("Login detected" in c.args[0] for c in log.call_args_list))

    def test_stop_during_login_wait(self):
        with patch.object(p4, "_stop_requested", return_value=True):
            with self.assertRaisesRegex(RuntimeError, "Stop requested"):
                p4._wait_for_portal_ready(MagicMock())

    def test_selector_aliases_do_not_match_wrong_dates(self):
        name = p4._date_option_name("last15Days")
        for label in ("Last 15 Days", "Last15days", "Past 15 days", "Previous 15 DAYS"):
            self.assertTrue(name.fullmatch(label), label)
        for label in ("Last 7 days", "Next 15 days", "Last 150 days"):
            self.assertFalse(name.fullmatch(label), label)

    def test_url_readback_rejects_wrong_tab_or_wrong_date(self):
        page = MagicMock()
        with patch.object(p4, "RENEWED_FILTER", "last15Days"):
            for tab, period, ok in (("renewed", "last15Days", True), ("upcoming", "last15Days", False), ("renewed", "last7Days", False)):
                page.url = p4.PORTAL_URL + "/renewal?appliedFilter=" + quote(json.dumps({"date": period, "renewalType": tab}))
                self.assertEqual(p4._filter_url_matches(page), ok)

    def test_readback_rejects_open_drawer_even_when_url_matches(self):
        page = MagicMock()
        with patch.object(p4, "_filter_url_matches", return_value=True), \
             patch.object(p4, "_date_panel_open") as drawer:
            drawer.return_value = True
            self.assertFalse(p4._filter_readback(page))
            drawer.return_value = False
            self.assertTrue(p4._filter_readback(page))

    def test_custom_range_checks_both_applied_dates(self):
        page = MagicMock()
        with patch.object(p4, "RENEWED_FILTER", "custom"), \
             patch.object(p4, "SCHEDULE_FROM", "2026-12-06"), patch.object(p4, "SCHEDULE_TO", "2026-12-21"):
            for start, end, expected in (
                ("06-12-2026", "21-12-2026", True),
                ("2026-12-06", "2026-12-21", True),
                ("2026-12-05", "2026-12-21", False),
                ("2026-12-06", "2026-12-20", False),
            ):
                page.url = p4.PORTAL_URL + "/renewal?appliedFilter=" + quote(json.dumps(
                    {"date":"custom","renewalType":"renewed","startDate":start,"endDate":end}))
                self.assertEqual(p4._filter_url_matches(page), expected)

    def test_successful_filter_readback_no_retry(self):
        page = MagicMock()
        with patch.object(p4, "_open_renewed_tab"), \
             patch.object(p4, "_filter_url_matches", return_value=False), \
             patch.object(p4, "_open_renewed_date_options") as options, \
             patch.object(p4, "_unique_filter_control"), \
             patch.object(p4, "_select_renewed_date"), \
             patch.object(p4, "_stop_requested", return_value=False), \
             patch.object(p4, "_wait_for_renewed_view"), \
             patch.object(p4, "_filter_readback", side_effect=[False, True]):
            self.assertTrue(p4._apply_renewed_filter(page))
            options.assert_called_once()

    def test_filter_retry_waits_for_user_if_automatic_selection_fails(self):
        page = MagicMock()
        page.url = p4.PORTAL_URL + "/renewal"
        with patch.object(p4, "_open_renewed_tab"), \
             patch.object(p4, "_filter_url_matches", return_value=False), \
             patch.object(p4, "_open_renewed_date_options", side_effect=TimeoutError("not rendered")) as options, \
             patch.object(p4, "_stop_requested", return_value=False), \
             patch.object(p4, "_is_login_page", return_value=False), \
             patch.object(p4, "_wait_for_renewed_view"), \
             patch.object(p4, "_filter_readback", side_effect=[False, False, True]), \
             patch.object(p4.chrome, "save_snapshot"), patch.object(p4, "log") as log:
            self.assertTrue(p4._apply_renewed_filter(page))
        self.assertEqual(options.call_count, 2)
        self.assertTrue(any("ACTION REQUIRED — Please select" in c.args[0] for c in log.call_args_list))

    def test_live_probe_does_not_accept_manual_fallback(self):
        page = MagicMock()
        page.url = p4.PORTAL_URL + "/renewal"
        with patch.object(p4, "_open_renewed_tab"), \
             patch.object(p4, "_filter_readback", return_value=False), \
             patch.object(p4, "_open_renewed_date_options", side_effect=TimeoutError("not rendered")), \
             patch.object(p4, "_is_login_page", return_value=False), \
             patch.object(p4, "_stop_requested", return_value=False), \
             patch.object(p4.chrome, "save_snapshot"), patch.object(p4, "log") as log:
            with self.assertRaisesRegex(RuntimeError, "Automatic renewed date selection"):
                p4._apply_renewed_filter(page, allow_manual=False)
        self.assertFalse(any("ACTION REQUIRED" in str(c) for c in log.call_args_list))

    def test_filter_redirect_prevents_extraction(self):
        page = MagicMock()
        page.url = p4.PORTAL_URL + "/renewal"
        with patch.object(p4, "_open_renewed_tab"), \
             patch.object(p4, "_filter_url_matches", return_value=False), \
             patch.object(p4, "_open_renewed_date_options"), \
             patch.object(p4, "_unique_filter_control"), \
             patch.object(p4, "_select_renewed_date"), \
             patch.object(p4, "_is_login_page", return_value=False), \
             patch.object(p4, "_stop_requested", return_value=False), \
             patch.object(p4, "_wait_for_renewed_view", side_effect=TimeoutError("gone")), \
             patch.object(p4.chrome, "save_snapshot") as snap:
            with self.assertRaisesRegex(RuntimeError, "no schedules will be read"):
                p4._apply_renewed_filter(page)
        snap.assert_called_once()


class TestRenewedPortalFixture(unittest.TestCase):
    """Real Playwright against synthetic HTML. Never connects to Star Health."""
    def setUp(self):
        pw = sync_playwright().start()
        self.addCleanup(pw.stop)
        if Path(pw.chromium.executable_path).exists():
            browser = pw.chromium.launch()
        else:
            if os.environ.get("REQUIRE_BROWSER_FIXTURES"):
                self.fail("Playwright Chromium was required but not installed")
            self.skipTest("Playwright Chromium not installed")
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

    def _portal_fixture(self, compact=False, semantic=True, plain_panel=False):
        requests = []
        # A real modal drawer: both the background chip and the drawer category
        # have the SAME text. Only the drawer's radio and Apply should be clicked.
        # Compact mode opens the drawer on Sort, requiring a second category click.
        drawer_attrs = 'role="dialog" aria-modal="true" class="MuiDrawer-paper"' if semantic else ""
        controls = '<button onclick="shown(false)">Filters</button>' if compact else """
          <button onclick="shown(false)">Sort</button>
          <button onclick="shown(true)">Renewed In</button>
          <button onclick="shown(false)">Filters</button>
        """
        html = """
            <style>
              [hidden]{display:none!important}
              #shade{position:fixed;inset:0;background:#0007;z-index:5}
              #drawer{position:fixed;right:0;top:0;bottom:0;width:480px;background:white;z-index:6}
            </style>
            <nav><span>Home</span><span>New Business</span><span>Existing Customers</span><a>Renewals</a></nav>
            <h1>Renewals</h1>
            <button role="tab" aria-selected="true">Upcoming</button>
            <button role="tab" aria-selected="false" onclick="renewed()">Renewed</button>
            <aside hidden id="filters">Filters""" + controls + """</aside>
            <main id="cards">Upcoming policy list</main>
            <div id="shade" hidden></div>
            <section id="drawer" hidden """ + drawer_attrs + """>
              <h2>Filters</h2><p>Select the desired filter</p>
              <button onclick="dates.hidden=true">Sort</button>
              <button onclick="dates.hidden=false">Renewed In</button>
              <div id="dates" hidden>
                <label><input type="radio" name="period" value="today">Today</label>
                <label><input type="radio" name="period" value="last3Days">Last 3 days</label>
                <label><input type="radio" name="period" value="last7Days" checked>Last 7 days</label>
                <label><input type="radio" name="period" value="last15Days">Last 15 days</label>
                <label><input type="radio" name="period" value="last30Days">Last 30 days</label>
                <label><input type="radio" name="period" value="custom" onclick="custom.hidden=false">Custom Date</label>
                <div id="custom" hidden>
                   <input type="text" placeholder="DD-MM-YYYY">
                   <input type="text" placeholder="DD-MM-YYYY">
                </div>
              </div>
              <button onclick="throw Error('Must not clear other filters')">Clear All</button>
              <button onclick="apply()">Apply</button>
            </section>
            <script>
              function setFilter(date,extra={}) {
                history.replaceState({},'', '/renewal?appliedFilter='+encodeURIComponent(JSON.stringify(
                  {sort:'renewalDate;asc',date,renewalType:'renewed',...extra})));
              }
              function renewed() {
                document.querySelector('[aria-selected=true]').setAttribute('aria-selected','false');
                document.querySelectorAll('[role=tab]')[1].setAttribute('aria-selected','true');
                filters.hidden=false;
                cards.innerHTML='<p>Current Policy Number</p>';
                setFilter('last7Days');
              }
              function shown(openDates) {
                drawer.hidden=false; shade.hidden=false; dates.hidden=!openDates;
              }
              function apply() {
                const date=document.querySelector('input[name=period]:checked').value;
                const values=custom.querySelectorAll('input');
                let extra=date==='custom'?{startDate:values[0].value,endDate:values[1].value}:{};
                setFilter(date,extra); drawer.hidden=true;shade.hidden=true;
              }
            </script>
        """
        if plain_panel:
            # Regression: the visible drawer uses no expected class/role, its
            # subtitle differs, and the radio is visually hidden behind a label.
            html = html.replace("Select the desired filter", "Choose filters")
            html = html.replace('<input type="radio" name="period"', '<input style="position:absolute;opacity:0;pointer-events:none" type="radio" name="period"')
        def route(r):
            path = urlsplit(r.request.url).path
            requests.append(path)
            if path in ("", "/"):
                r.fulfill(content_type="text/html", body="""
                    <title>Login</title><main id="login">User ID</main>
                    <nav id="nav" hidden>
                      <span>Home</span><span>New Business</span>
                      <button onclick="document.getElementById('renewals').hidden=false">Existing Customers</button>
                      <a hidden id="renewals" href="/renewal">Renewals</a>
                    </nav>
                    <section id="quick" hidden><button onclick="location.href='/wrong'">Renewals</button></section>
                    <script>
                    setTimeout(()=>document.getElementById('login').textContent='OTP Verification',150);
                    setTimeout(()=>document.getElementById('login').textContent='Security Question',350);
                    setTimeout(()=>{document.title='ATOM Pro';
                        document.getElementById('login').hidden=true;
                        document.getElementById('nav').hidden=false;
                        document.getElementById('quick').hidden=false;
                        history.replaceState({}, '', '/v1/home/');
                    },650);
                    </script>""")
            elif path == "/renewal":
                r.fulfill(content_type="text/html", body=html)
            else:
                r.abort()
        self.page.route(p4.PORTAL_URL + "/**", route)
        return requests

    def test_full_login_sidebar_renewed_and_right_panel(self):
        requests = self._portal_fixture()
        with patch.object(p4, "RENEWED_FILTER", "last15Days"), patch.object(p4, "_stop_requested", return_value=False):
            self.assertTrue(p4._apply_renewed_filter(self.page))
            self.assertTrue(p4._filter_url_matches(self.page))
            self.assertFalse(p4._renewed_filter_drawer(self.page).is_visible())
        self.assertEqual([path for path in requests if path != "/favicon.ico"], ["/", "/renewal"])
        self.assertEqual(self.page.get_by_role("tab", selected=True).inner_text(), "Renewed")

    def test_compact_drawer_and_custom_dates(self):
        self._portal_fixture(compact=True, semantic=False)
        with patch.object(p4, "RENEWED_FILTER", "custom"), patch.object(p4,"SCHEDULE_FROM","2026-12-06"), \
             patch.object(p4,"SCHEDULE_TO","2026-12-21"), patch.object(p4, "_stop_requested", return_value=False):
            self.assertTrue(p4._apply_renewed_filter(self.page))
            self.assertTrue(p4._filter_url_matches(self.page))

    def test_nonsemantic_drawer_with_hidden_native_radio_and_visible_label(self):
        self._portal_fixture(semantic=False, plain_panel=True)
        with patch.object(p4, "RENEWED_FILTER", "last15Days"), patch.object(p4, "_stop_requested", return_value=False):
            self.assertTrue(p4._apply_renewed_filter(self.page))
            self.assertTrue(p4._filter_url_matches(self.page))
            self.assertFalse(p4._date_panel_open(self.page))

    def test_nonsemantic_compact_drawer_switches_category(self):
        self._portal_fixture(compact=True, semantic=False, plain_panel=True)
        with patch.object(p4, "RENEWED_FILTER", "last15Days"), patch.object(p4, "_stop_requested", return_value=False):
            self.assertTrue(p4._apply_renewed_filter(self.page))
            self.assertTrue(p4._filter_url_matches(self.page))

    def test_ambiguous_control_not_clicked(self):
        self.page.set_content("<button>Apply</button><button>Apply</button>")
        with self.assertRaisesRegex(RuntimeError, "ambiguous"):
            p4._unique_filter_control(self.page, p4._APPLY_FILTER_NAME, 1000, ("button",))

    def test_readback_does_not_accept_open_nonsemantic_drawer(self):
        self._portal_fixture(semantic=False, plain_panel=True)
        with patch.object(p4, "RENEWED_FILTER", "last7Days"), patch.object(p4, "_stop_requested", return_value=False):
            p4._open_renewed_tab(self.page)
            p4._open_renewed_date_options(self.page, p4._date_option_name("last7Days"))
            self.assertTrue(p4._filter_url_matches(self.page))
            self.assertFalse(p4._filter_readback(self.page))

    def test_draft_radio_is_not_applied_date(self):
        self._portal_fixture()
        with patch.object(p4, "RENEWED_FILTER", "last15Days"), patch.object(p4, "_stop_requested", return_value=False):
            p4._open_renewed_tab(self.page)
            p4._open_renewed_date_options(self.page, p4._date_option_name("last15Days")).click()
            self.assertFalse(p4._filter_readback(self.page))
            drawer = p4._renewed_filter_drawer(self.page)
            drawer.get_by_role("button", name="Apply", exact=True).click()
            self.assertTrue(p4._filter_readback(self.page))


if __name__ == "__main__":
    unittest.main()
