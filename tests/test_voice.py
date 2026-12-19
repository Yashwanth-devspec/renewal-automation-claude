"""
Laptop side of voice calling: what is sent to the cloud helper, and how (no network needed):

    python3 -m unittest tests.test_voice -v
"""
import csv
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from datetime import date, datetime, timezone
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import customers as book  # noqa: E402
import voice  # noqa: E402

TODAY = date(2026, 12, 19)
KEYS = {"policy_no", "mobile", "name", "product", "premium", "sum_insured", "cumulative_bonus", "addon_premium",
        "members", "to_date", "renewed", "checked_at"}


def PN(n: int) -> str:
    return f"111100000000000{n}"


def fake_mobile(n: int) -> str:
    """Distinct made-up numbers, built at runtime so none sits in the repo."""
    return f"90000{n:05d}"


class Payload(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="sr_voice_")
        self.conn = book.connect(os.path.join(self.dir, "customers.db"))
        self.addCleanup(self.conn.close)

    def policy(self, pno, mobile, to_date, members=(), **values):
        with self.conn:
            book._upsert(self.conn, pno, {"proposer_name": "RAVI KUMAR", "to_date": to_date, "product": "FAMILY HEALTH OPTIMA",
                                          "premium": "25000", "sum_insured": "500000", "dob": "14/12/1980", **values},
                         "scrape", mobile, "portal")
        if members:
            path = os.path.join(self.dir, "m.csv")
            with open(path, "w", newline="") as f:
                w = csv.writer(f)
                w.writerow(["policy_no", "n", "label", "name", "relation", "dob"])
                for n, (name, rel) in enumerate(members, 1):
                    w.writerow([pno, n, f"Adult {n}", name, rel, "14/12/1980"])
            book.ingest_members(self.conn, path)

    def test_window_and_mobile(self):
        self.policy(PN(1), fake_mobile(1), "2026-12-29")
        self.policy(PN(2), fake_mobile(2), "2026-11-20")      # 29 days ago: still in
        self.policy(PN(3), fake_mobile(3), "2026-11-18")      # 31 days ago: out
        self.policy(PN(4), fake_mobile(4), "2027-01-19")      # 31 days ahead: out
        self.policy(PN(5), "", "2026-12-25")                  # no mobile: out
        self.assertEqual([p["policy_no"] for p in voice.policies_payload(self.conn, TODAY)], [PN(2), PN(1)])

    def test_only_the_agreed_fields_leave_the_laptop(self):
        self.policy(PN(1), fake_mobile(1), "2026-12-29", members=[("RAVI KUMAR", "SELF"), ("LAKSHMI", "Spouse")],
                    cumulative_bonus="100000", addon_premium="1200")
        [p] = voice.policies_payload(self.conn, TODAY)
        self.assertEqual(set(p), KEYS)
        self.assertEqual(p["members"], ["SELF", "SPOUSE"])
        self.assertEqual(p["mobile"], fake_mobile(1))
        self.assertEqual(p["addon_premium"], "1200")
        self.assertIs(p["renewed"], False)
        text = json.dumps(p)
        for secret in ("LAKSHMI", "1980"):
            self.assertNotIn(secret, text)

    def test_checked_at_is_when_the_portal_last_showed_the_policy(self):
        """Data age must come from the last scrape that saw the policy, not from when the dashboard pushed."""
        self.policy(PN(1), fake_mobile(1), "2026-12-29")
        with self.conn:
            self.conn.execute("UPDATE policies SET updated_at = ? WHERE policy_no = ?", ("2026-12-10T09:30:00", PN(1)))
        [p] = voice.policies_payload(self.conn, TODAY)
        local = datetime(2026, 12, 10, 9, 30).astimezone(timezone.utc)
        self.assertEqual(p["checked_at"], local.strftime("%Y-%m-%dT%H:%M:%SZ"))

    def test_checked_at_unknown_reads_as_very_old(self):
        self.policy(PN(1), fake_mobile(1), "2026-12-29")
        with self.conn:
            self.conn.execute("UPDATE policies SET updated_at = '', first_seen = '' WHERE policy_no = ?", (PN(1),))
        [p] = voice.policies_payload(self.conn, TODAY)
        self.assertEqual(p["checked_at"], "1970-01-01T00:00:00Z")

    def test_excluded_addon_is_not_sent(self):
        self.policy(PN(1), fake_mobile(1), "2026-12-29", addon_premium="1200", premium="25000")
        book.set_exclude_addon(self.conn, PN(1), True)
        [p] = voice.policies_payload(self.conn, TODAY)
        self.assertEqual(p["addon_premium"], "")
        self.assertEqual(p["premium"], "23800")

    def test_renewed(self):
        self.policy(PN(1), fake_mobile(1), "2026-12-29")
        self.policy(PN(2), fake_mobile(2), "2026-12-29")
        self.policy(PN(3), fake_mobile(3), "2026-12-29")
        with self.conn:
            self.conn.execute("UPDATE policies SET renewed_by = 'NEW1' WHERE policy_no = ?", (PN(1),))
            self.conn.execute("UPDATE policies SET manual_status = 'renewed' WHERE policy_no = ?", (PN(2),))
        got = {p["policy_no"]: p["renewed"] for p in voice.policies_payload(self.conn, TODAY)}
        self.assertEqual(got, {PN(1): True, PN(2): True, PN(3): False})


class FakeResponse(io.BytesIO):
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


SETTINGS = {"VOICE_WORKER_URL": "https://voice.example/", "VOICE_TOKEN": "tok", "CALL_TEST_MODE": True,
            "TEST_NUMBER": "9876543210", "CONSENT_REQUIRED": True, "DAD_PHONE": "", "DAD_LANG": "te",
            "ADVISOR_PHONE": "9999999999", "OPERATOR_PHONE": "", "NO_SUNDAY_CALLS": True, "CALL_BUDGET_INR": 2500,
            "CALL_BENEFIT_LINES": "Cashless at 14,000+ hospitals\n\nTax benefit under 80D\nLine three\nLine four"}


class WorkerCall(unittest.TestCase):
    def test_sends_the_token_and_json(self):
        seen = {}

        def fake(req, timeout):
            seen.update(url=req.full_url, auth=req.get_header("Authorization"), method=req.get_method(),
                        body=json.loads(req.data), timeout=timeout)
            return FakeResponse(b'{"upserted": 1}')
        with mock.patch("urllib.request.urlopen", fake):
            out = voice.worker_call(SETTINGS, "POST", "/api/sync", {"policies": []})
        self.assertEqual(out, {"upserted": 1})
        self.assertEqual(seen, {"url": "https://voice.example/api/sync", "auth": "Bearer tok", "method": "POST",
                                "body": {"policies": []}, "timeout": 15})

    def test_errors_become_voice_errors(self):
        def http_error(req, timeout):
            raise urllib.error.HTTPError(req.full_url, 409, "Conflict", {}, io.BytesIO(b'{"error": "stale_data"}'))
        with mock.patch("urllib.request.urlopen", http_error):
            with self.assertRaises(voice.VoiceError) as e:
                voice.worker_call(SETTINGS, "POST", "/api/batches", {})
        self.assertEqual(e.exception.status, 409)
        self.assertEqual(e.exception.payload, {"error": "stale_data"})

        def down(req, timeout):
            raise urllib.error.URLError("no route")
        with mock.patch("urllib.request.urlopen", down):
            with self.assertRaises(voice.VoiceError) as e:
                voice.worker_call(SETTINGS, "GET", "/api/candidates")
        self.assertEqual(e.exception.status, 503)

    def test_not_set_up(self):
        with self.assertRaises(voice.VoiceError) as e:
            voice.worker_call({**SETTINGS, "VOICE_WORKER_URL": ""}, "GET", "/api/candidates")
        self.assertEqual((e.exception.status, str(e.exception)), (503, "Voice calling is not set up"))


class SettingsAndSync(unittest.TestCase):
    def setUp(self):
        voice._LAST_PUSH.clear()   # every test starts as if the app had just started
    def test_settings_payload(self):
        p = voice.settings_payload({**SETTINGS, "OPERATOR_PHONE": "+91 98765 43210"})
        self.assertEqual(p["ownNumbers"], ["9999999999", "9876543210"])
        self.assertEqual(voice.settings_payload(SETTINGS)["ownNumbers"], ["9999999999"])
        self.assertEqual(p["testNumber"], "9876543210")
        self.assertIs(p["callTestMode"], True)
        self.assertIs(p["consentRequired"], True)
        self.assertIs(p["noSundayCalls"], True)
        self.assertEqual(p["budgetInr"], 2500)
        self.assertEqual(p["dadLang"], "te")
        self.assertEqual(p["dadPhone"], "9999999999", "Dad's phone defaults to the advisor's phone")
        self.assertEqual(p["benefitLines"], ["Cashless at 14,000+ hospitals", "Tax benefit under 80D", "Line three"])

    def test_settings_payload_sends_the_sarvam_connection(self):
        p = voice.settings_payload({**SETTINGS, "SARVAM_CUSTOMER_AGENT": " agent-c ", "SARVAM_DAD_AGENT": "agent-d",
                                    "SARVAM_CUSTOMER_VERSION": "v9", "SARVAM_DAD_VERSION": 2,
                                    "SARVAM_CONNECTION_ID": " conn-1 ", "SARVAM_AGENT_NUMBER": "080 0000 0123"})
        self.assertEqual((p["customerAgentId"], p["dadAgentId"]), ("agent-c", "agent-d"))
        self.assertEqual((p["customerAgentVersion"], p["dadAgentVersion"]), (9, 2))
        self.assertEqual((p["connectionId"], p["agentNumber"]), ("conn-1", "080 0000 0123"))
        blank = voice.settings_payload({**SETTINGS, "SARVAM_CUSTOMER_VERSION": "latest", "SARVAM_DAD_VERSION": ""})
        for key in ("customerAgentVersion", "dadAgentVersion", "connectionId", "agentNumber"):
            self.assertNotIn(key, blank, "a blank or unreadable value must not wipe what the cloud helper has")

    def test_sync_sends_settings_then_policies(self):
        calls = []

        def fake(s, method, path, body=None):
            calls.append((method, path, body))
            return {"upserted": 0, "renewed_now": 0}
        conn = book.connect(os.path.join(tempfile.mkdtemp(prefix="sr_voice_"), "customers.db"))
        self.addCleanup(conn.close)
        with mock.patch.object(voice, "worker_call", fake):
            out = voice.sync(SETTINGS, conn, TODAY)
        self.assertEqual([(m, p) for m, p, _ in calls], [("PUT", "/api/settings"), ("POST", "/api/sync")])
        self.assertEqual(calls[1][2]["policies"], [])
        self.assertTrue(calls[1][2]["synced_at"].endswith("Z"))
        self.assertEqual(out, {"upserted": 0, "renewed_now": 0})


    def test_sync_sends_policies_in_small_groups(self):
        """The cloud helper saves each group in well under the 15-second limit (one big push timed out)."""
        calls = []

        def fake(s, method, path, body=None):
            calls.append((method, path, body))
            n = len((body or {}).get("policies") or [])
            return {"upserted": n, "renewed_now": 1 if n else 0}
        conn = book.connect(os.path.join(tempfile.mkdtemp(prefix="sr_voice_"), "customers.db"))
        self.addCleanup(conn.close)
        with conn:
            for i in range(45):
                book._upsert(conn, f"P/{i:03d}", {"proposer_name": "RAVI KUMAR", "to_date": "2026-12-25"},
                             "scrape", f"90000{i:05d}", "portal")
        with mock.patch.object(voice, "worker_call", fake):
            out = voice.sync(SETTINGS, conn, TODAY)
        pushes = [b for m, p, b in calls if p == "/api/sync"]
        self.assertEqual([len(b["policies"]) for b in pushes], [20, 20, 5])
        self.assertEqual(len({b["synced_at"] for b in pushes}), 1, "one sync, one time stamp")
        self.assertEqual(sorted(x["policy_no"] for b in pushes for x in b["policies"]), [f"P/{i:03d}" for i in range(45)])
        self.assertEqual(out, {"upserted": 45, "renewed_now": 3})

    def _counting_sync(self, conn, s=SETTINGS):
        calls = []

        def fake(_s, method, path, body=None):
            calls.append((method, path))
            return {"upserted": len((body or {}).get("policies") or []), "renewed_now": 0}
        with mock.patch.object(voice, "worker_call", fake):
            out = voice.sync(s, conn, TODAY)
        return calls, out

    def _book(self, n=3):
        conn = book.connect(os.path.join(tempfile.mkdtemp(prefix="sr_voice_"), "customers.db"))
        self.addCleanup(conn.close)
        with conn:
            for i in range(n):
                book._upsert(conn, f"P/{i:03d}", {"proposer_name": "RAVI KUMAR", "to_date": "2026-12-25"},
                             "scrape", f"90000{i:05d}", "portal")
        return conn

    def test_opening_the_page_again_skips_the_upload_when_nothing_changed(self):
        """Opening Calls re-sent every policy each time (slow); now only when something changed."""
        conn = self._book()
        first, _ = self._counting_sync(conn)
        again, out = self._counting_sync(conn)
        self.assertEqual(len(first), 2)
        self.assertEqual(again, [], "nothing changed: nothing sent")
        self.assertEqual(out, {"upserted": 0, "renewed_now": 0, "unchanged": True})

    def test_a_change_in_the_book_or_settings_is_sent(self):
        conn = self._book()
        self._counting_sync(conn)
        with conn:
            conn.execute("UPDATE policies SET manual_status = 'renewed' WHERE policy_no = 'P/001'")
        calls, _ = self._counting_sync(conn)
        self.assertIn(("POST", "/api/sync"), calls)
        calls, _ = self._counting_sync(conn, {**SETTINGS, "CALL_TEST_MODE": False})
        self.assertIn(("PUT", "/api/settings"), calls)

    def test_unchanged_data_is_still_sent_again_after_a_few_hours(self):
        """The cloud helper judges freshness by the last upload: keep it fresh even when nothing changes."""
        conn = self._book()
        self._counting_sync(conn)
        url = SETTINGS["VOICE_WORKER_URL"].rstrip("/")
        voice._LAST_PUSH[url] = (voice._LAST_PUSH[url][0], voice._LAST_PUSH[url][1] - voice.SYNC_MAX_AGE - 1)
        calls, _ = self._counting_sync(conn)
        self.assertIn(("POST", "/api/sync"), calls)

    def test_refresh_sends_everything_even_when_unchanged(self):
        """If the cloud helper lost its copy (database reset), pressing Refresh must restore it."""
        conn = self._book()
        self._counting_sync(conn)
        calls = []
        with mock.patch.object(voice, "worker_call", lambda s, m, path, body=None: calls.append(path) or {}):
            voice.sync(SETTINGS, conn, TODAY, force=True)
        self.assertEqual(calls, ["/api/settings", "/api/sync"])

    def test_a_failed_upload_is_tried_again_next_time(self):
        conn = self._book()

        def down(*a, **k):
            raise voice.VoiceError("Can't reach the voice service")
        with mock.patch.object(voice, "worker_call", down):
            with self.assertRaises(voice.VoiceError):
                voice.sync(SETTINGS, conn, TODAY)
        calls, _ = self._counting_sync(conn)
        self.assertIn(("POST", "/api/sync"), calls)


if __name__ == "__main__":
    unittest.main()
