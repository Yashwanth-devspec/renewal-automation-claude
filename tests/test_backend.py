"""
Backend rules that must never break — run before every deploy:

    python3 -m unittest discover tests

Uses a throwaway data folder and fake phase scripts: no Chrome, no portal, no WhatsApp.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest

DATA = tempfile.mkdtemp(prefix="sr_test_")
BACKUPS = tempfile.mkdtemp(prefix="sr_test_backups_")
os.environ.update(DATA_DIR=DATA, BACKUP_DIR=BACKUPS, ADMIN_USER="boss", ADMIN_PASSWORD="boss-password-1")
os.environ.pop("BACKUP_AGE_RECIPIENT", None)
os.environ.pop("BACKUP_REMOTE", None)
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "backend"), ROOT]

from fastapi.testclient import TestClient  # noqa: E402
import main  # noqa: E402

# A fake scraper: writes 2 customers into the advisor's own folder, slowly enough to overlap
FAKE_SCRAPER = os.path.join(DATA, "fake_phase1.py")
with open(FAKE_SCRAPER, "w") as f:
    f.write(textwrap.dedent('''
        import csv, os, time
        time.sleep(1.5)
        path = os.environ.get("RENEWALS_CSV") or os.path.join(os.environ["DATA_DIR"], "renewals.csv")
        with open(path, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=["name", "policy_no", "expiry_date", "mobile", "notice_sent"])
            w.writeheader()
            for i in (1, 2):
                w.writerow({"name": f"C{i}", "policy_no": f"100000000000000{i}", "expiry_date": "01-11-2026",
                            "mobile": "9876543210", "notice_sent": "No"})
        print("Processing card #2", flush=True)
    '''))
main.PHASE1_SCRIPT = FAKE_SCRAPER

# A fake health check: WhatsApp "broken", with a snapshot, like a real site change
FAKE_HEALTH = os.path.join(DATA, "fake_health.py")
with open(FAKE_HEALTH, "w") as f:
    f.write(textwrap.dedent('''
        import json, os, time
        snap = os.path.join(os.environ["DATA_DIR"], "snapshots")
        os.makedirs(snap, exist_ok=True)
        open(os.path.join(snap, "2026-11-01_080000_health-whatsapp-self-check.png"), "wb").write(b"png")
        open(os.path.join(snap, "2026-11-01_080000_health-whatsapp-self-check.html"), "w").write("<html></html>")
        time.sleep(1)
        print("HEALTH_RESULT " + json.dumps({
            "portal": {"status": "ok", "message": "fine"},
            "whatsapp": {"status": "broken", "message": "search changed"}}), flush=True)
    '''))
main.HEALTH_SCRIPT = FAKE_HEALTH

RUN = {"mode": "notice", "from_date": "2026-11-01", "to_date": "2026-11-30"}


def login(user, password):
    c = TestClient(main.app)
    r = c.post("/api/auth/login", json={"username": user, "password": password})
    assert r.status_code == 200, r.text
    return c


def wait_idle(client, advisor=None, timeout=15):
    h = {"X-Advisor": advisor} if advisor else {}
    end = time.time() + timeout
    while time.time() < end:
        if not client.get("/api/status", headers=h).json()["running"]:
            return
        time.sleep(0.2)
    raise AssertionError("run did not finish")


class BackendRules(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from unittest import mock
        import voice
        cls.real_push = staticmethod(voice.push_settings)   # tests that check the push put it back
        cls.no_push = mock.patch.object(voice, "push_settings", lambda s: {})
        cls.no_push.start()
        cls.addClassCleanup(cls.no_push.stop)
        cls.client = TestClient(main.app)
        cls.client.__enter__()                      # runs startup: creates the admin account
        cls.admin = login("boss", "boss-password-1")
        for uid, name in (("dad", "N Shiva"), ("uncle", "K Uncle")):
            r = cls.admin.post("/api/admin/advisors", json={"id": uid, "name": name, "password": f"{uid}-pass-1",
                                                            "phone": "+91 98765-43210"})
            assert r.status_code == 200, r.text
        cls.dad = login("dad", "dad-pass-1")
        cls.uncle = login("uncle", "uncle-pass-1")

    # ── logins ──
    def test_wrong_password_refused(self):
        r = TestClient(main.app).post("/api/auth/login", json={"username": "dad", "password": "nope"})
        self.assertEqual(r.status_code, 401)

    def test_api_needs_login(self):
        self.assertEqual(TestClient(main.app).get("/api/status").status_code, 401)

    def test_password_reset_signs_out_old_devices(self):
        old = login("uncle", "uncle-pass-1")
        self.assertEqual(old.get("/api/status").status_code, 200)
        self.admin.post("/api/admin/advisors/uncle/password", json={"password": "uncle-pass-2"})
        self.assertEqual(old.get("/api/status").status_code, 401, "old login should stop working")
        new = login("uncle", "uncle-pass-2")
        self.assertEqual(new.get("/api/status").status_code, 200)
        self.admin.post("/api/admin/advisors/uncle/password", json={"password": "uncle-pass-1"})
        type(self).uncle = login("uncle", "uncle-pass-1")

    # ── login protection ──
    def attempt(self, user, password, ip="203.0.113.10", **headers):
        """A sign-in from a given address (TestClient's peer address)."""
        self.addCleanup(main.auth._failures.clear)
        c = TestClient(main.app, client=(ip, 50000))
        return c.post("/api/auth/login", json={"username": user, "password": password}, headers=headers)

    def test_five_wrong_passwords_lock_that_address_out(self):
        for _ in range(5):
            self.assertEqual(self.attempt("dad", "wrong").status_code, 401)
        r = self.attempt("dad", "dad-pass-1")
        self.assertEqual(r.status_code, 429, "even the right password must wait")
        self.assertGreater(int(r.headers["Retry-After"]), 0)
        self.assertEqual(self.attempt("dad", "dad-pass-1", ip="198.51.100.20").status_code, 200,
                         "the advisor can still sign in from their own computer")

    def test_one_address_trying_many_logins_is_stopped(self):
        for i in range(20):
            self.attempt(f"guess{i}", "wrong")
        self.assertEqual(self.attempt("dad", "dad-pass-1").status_code, 429)

    def test_one_login_guessed_from_many_addresses_is_stopped(self):
        for i in range(30):
            self.attempt("dad", "wrong", ip=f"203.0.113.{100 + i}")
        self.assertEqual(self.attempt("dad", "dad-pass-1", ip="198.51.100.30").status_code, 429)

    def test_forwarded_header_cannot_dodge_the_limit(self):
        for i in range(5):
            self.attempt("dad", "wrong", **{"X-Forwarded-For": f"10.9.9.{i}"})
        r = self.attempt("dad", "dad-pass-1", **{"X-Forwarded-For": "10.9.9.99"})
        self.assertEqual(r.status_code, 429, "X-Forwarded-For from a public address must be ignored")

    def test_real_address_read_through_the_https_proxy(self):
        # Behind Caddy the peer is a private Docker address; the visitor is last in X-Forwarded-For
        for _ in range(5):
            self.attempt("dad", "wrong", ip="172.18.0.3", **{"X-Forwarded-For": "198.51.100.7"})
        self.assertEqual(self.attempt("dad", "dad-pass-1", ip="172.18.0.3",
                                      **{"X-Forwarded-For": "198.51.100.7"}).status_code, 429)
        self.assertEqual(self.attempt("dad", "dad-pass-1", ip="172.18.0.3",
                                      **{"X-Forwarded-For": "198.51.100.8"}).status_code, 200,
                         "another visitor through the same proxy isn't blocked")

    def test_overlong_login_refused(self):
        self.assertEqual(self.attempt("x" * 100, "pw").status_code, 422)

    # ── security headers ──
    def test_security_headers_on_every_response(self):
        for r in (TestClient(main.app).get("/api/status"), self.dad.get("/api/status"),
                  TestClient(main.app).get("/health")):
            self.assertIn("frame-ancestors 'none'", r.headers["Content-Security-Policy"])
            self.assertEqual(r.headers["X-Frame-Options"], "DENY")
            self.assertEqual(r.headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(self.dad.get("/api/csv").headers["Cache-Control"], "no-store")

    def test_api_docs_not_public(self):
        for path in ("/docs", "/redoc", "/openapi.json"):
            self.assertEqual(TestClient(main.app).get(path).status_code, 404, path)

    def test_other_websites_cannot_send_requests(self):
        self.assertEqual(self.dad.post("/api/stop", headers={"Origin": "https://evil.example"}).status_code, 403)
        self.assertEqual(self.dad.post("/api/stop", headers={"Origin": "http://testserver"}).status_code, 200)

    # ── isolation ──
    def test_advisor_cannot_reach_admin_pages(self):
        self.assertEqual(self.dad.get("/api/admin/advisors").status_code, 403)

    def test_advisor_cannot_open_another_workspace(self):
        r = self.dad.get("/api/status", headers={"X-Advisor": "uncle"})
        self.assertEqual(r.json()["advisor"]["id"], "dad")

    def test_admin_must_choose_an_advisor(self):
        self.assertEqual(self.admin.get("/api/status").status_code, 400)
        self.assertEqual(self.admin.get("/api/status", headers={"X-Advisor": "uncle"}).json()["advisor"]["id"], "uncle")

    # ── settings ──
    def cfg(self, **changes):
        c = self.dad.get("/api/config").json()
        c.update({"TEST_NUMBER": "9876543210", **changes})
        return self.dad.post("/api/config", json=c).json()

    def test_phone_numbers_must_be_10_digits(self):
        self.assertEqual(self.cfg(ADVISOR_PHONE="98454")["status"], "error")
        self.assertEqual(self.cfg(ADVISOR_PHONE="919876543210")["status"], "ok")
        self.assertEqual(self.dad.get("/api/config").json()["ADVISOR_PHONE"], "9876543210")

    # ── voice calling ──
    def test_saving_settings_reaches_the_cloud_helper_at_once(self):
        """Turning call test mode back on must stop real calls now, not at the next Calls-tab open (I1)."""
        from unittest import mock
        import voice
        pushed = []
        real = mock.patch.object(voice, "push_settings", self.real_push)
        real.start()
        self.addCleanup(real.stop)
        with mock.patch.object(voice, "worker_call", lambda s, m, path, body=None: pushed.append((m, path, body)) or {}):
            r = self.cfg(VOICE_WORKER_URL="https://voice.example", VOICE_TOKEN="t", CALL_TEST_MODE=True)
        try:
            self.assertEqual(r["status"], "ok")
            self.assertEqual([(m, p) for m, p, _ in pushed], [("PUT", "/api/settings")])
            self.assertIs(pushed[0][2]["callTestMode"], True)

            def down(s, m, path, body=None):
                raise voice.VoiceError("Can't reach the voice service (timed out)")
            with mock.patch.object(voice, "worker_call", down):
                r = self.cfg(CALL_TEST_MODE=True)
            self.assertEqual(r["status"], "ok", "saved locally all the same")
            self.assertIn("voice service", r["warning"])
        finally:
            with mock.patch.object(voice, "worker_call", lambda *a, **k: {}):
                self.cfg(VOICE_WORKER_URL="", VOICE_TOKEN="")

    def test_sarvam_connection_settings_are_saved_and_pushed(self):
        from unittest import mock
        import voice
        pushed = []
        real = mock.patch.object(voice, "push_settings", self.real_push)
        real.start()
        self.addCleanup(real.stop)
        self.assertEqual(self.cfg(SARVAM_CUSTOMER_VERSION="nine")["status"], "error")
        try:
            with mock.patch.object(voice, "worker_call", lambda s, m, path, body=None: pushed.append(body) or {}):
                r = self.cfg(VOICE_WORKER_URL="https://voice.example", VOICE_TOKEN="t", SARVAM_CUSTOMER_VERSION="v9",
                             SARVAM_DAD_VERSION="2", SARVAM_CONNECTION_ID="conn-1", SARVAM_AGENT_NUMBER="08000000123")
            self.assertEqual(r["status"], "ok")
            saved = self.dad.get("/api/config").json()
            self.assertEqual((saved["SARVAM_CUSTOMER_VERSION"], saved["SARVAM_CONNECTION_ID"]), ("v9", "conn-1"))
            self.assertEqual((pushed[0]["customerAgentVersion"], pushed[0]["dadAgentVersion"]), (9, 2))
            self.assertEqual((pushed[0]["connectionId"], pushed[0]["agentNumber"]), ("conn-1", "08000000123"))
        finally:
            with mock.patch.object(voice, "worker_call", lambda *a, **k: {}):
                self.cfg(VOICE_WORKER_URL="", VOICE_TOKEN="", SARVAM_CUSTOMER_VERSION="", SARVAM_DAD_VERSION="",
                         SARVAM_CONNECTION_ID="", SARVAM_AGENT_NUMBER="")

    def test_voice_refresh_forces_a_full_upload(self):
        from unittest import mock
        import voice
        seen = []
        with mock.patch.object(voice, "sync", lambda s, conn, today, force=False: seen.append(force) or {}):
            self.dad.post("/api/voice/sync")
            self.dad.post("/api/voice/sync?force=1")
        self.assertEqual(seen, [False, True])

    def test_voice_needs_the_cloud_helper(self):
        r = self.dad.get("/api/voice/candidates")
        self.assertEqual(r.status_code, 503)
        self.assertEqual(r.json(), {"error": "Voice calling is not set up"})

    def test_voice_relays_to_the_cloud_helper(self):
        from unittest import mock
        import voice
        self.assertEqual(self.cfg(VOICE_WORKER_URL="https://voice.example", VOICE_TOKEN="t")["status"], "ok")
        try:
            seen = []

            def ok(s, method, path, body=None):
                seen.append((s["VOICE_WORKER_URL"], method, path, body))
                return {"id": "b1", "state": "awaiting_dad"}
            with mock.patch.object(voice, "worker_call", ok):
                r = self.dad.post("/api/voice/batches", json={"policy_nos": ["1/2"], "skip_dad": False})
                self.assertEqual(r.json(), {"id": "b1", "state": "awaiting_dad"})
                self.dad.post("/api/voice/policies/1%2F2/cancel-retry")
                self.dad.post("/api/voice/batch/remove", json={"id": "b1", "policy_no": "1/2"})
            self.assertEqual(seen[0], ("https://voice.example", "POST", "/api/batches", {"policy_nos": ["1/2"], "skip_dad": False}))
            self.assertEqual(seen[1][1:3], ("POST", "/api/policies/1%2F2/cancel-retry"))
            self.assertEqual(seen[2][1:], ("POST", "/api/batches/b1/remove", {"policy_no": "1/2"}))

            def refused(s, method, path, body=None):
                raise voice.VoiceError("stale_data", 409, {"error": "stale_data"})
            with mock.patch.object(voice, "worker_call", refused):
                r = self.dad.post("/api/voice/batches", json={"policy_nos": ["1"], "skip_dad": True})
            self.assertEqual((r.status_code, r.json()), (409, {"error": "stale_data"}))
            self.assertEqual(self.uncle.get("/api/voice/candidates").status_code, 503, "the other advisor is not set up")
        finally:
            self.cfg(VOICE_WORKER_URL="", VOICE_TOKEN="")

    def test_marking_renewed_by_hand_tells_the_voice_helper(self):
        """A customer Dad marks as paid must not get an automatic retry call before the next scrape."""
        from unittest import mock
        import threading
        import voice
        ws = main.get_workspace("dad")
        conn = main.customers.connect(ws.book_db)
        with conn:
            main.customers._upsert(conn, "3333000000000001", {"proposer_name": "ASHA", "to_date": "2099-02-01"},
                                   "scrape", "9000000021", "portal")
        conn.close()

        def tidy():
            c = main.customers.connect(ws.book_db)
            with c:
                c.execute("DELETE FROM policies WHERE policy_no='3333000000000001'")
            c.close()
        self.addCleanup(tidy)
        synced = threading.Event()
        sent = []

        def fake_sync(s, c, today):
            sent.append({r["policy_no"]: voice.is_renewed(r) for r in c.execute("SELECT * FROM policies")})
            synced.set()
            return {"upserted": 1, "renewed_now": 1}
        url = "/api/renewals/policy/3333000000000001/status"
        with mock.patch.object(voice, "sync", fake_sync):
            self.assertEqual(self.dad.patch(url, json={"manual_status": "renewed"}).status_code, 200)
            self.assertFalse(synced.wait(1), "voice calling is not set up: nothing to tell")
            self.assertEqual(self.cfg(VOICE_WORKER_URL="https://voice.example", VOICE_TOKEN="t")["status"], "ok")
            try:
                self.assertEqual(self.dad.patch(url, json={"manual_status": "renewed"}).status_code, 200)
                self.assertTrue(synced.wait(5), "the voice helper should hear about it straight away")
            finally:
                self.cfg(VOICE_WORKER_URL="", VOICE_TOKEN="")
        self.assertTrue(sent[-1]["3333000000000001"])

    def test_dad_link_goes_from_the_operator_whatsapp(self):
        from unittest import mock
        import voice
        ws = main.get_workspace("dad")
        self.assertNotIn(ws.port("operator_whatsapp"), (ws.port("portal"), ws.port("whatsapp")))
        self.assertEqual(ws.script_env()["OPERATOR_WHATSAPP_PROFILE_DIR"], os.path.join(ws.dir, "profiles", "operator_whatsapp"))
        self.assertEqual(self.cfg(VOICE_WORKER_URL="https://voice.example", SAFE_TEST_MODE=True)["status"], "ok")
        try:
            batch = {"batch": {"id": "b1", "state": "awaiting_dad", "dad_approval": "pending",
                               "approval_url": "https://voice.example/a/T"},
                     "policies": [{"name": "Ramesh K", "dad_excluded": None}, {"name": "Anu S", "dad_excluded": None}]}
            ran = {}

            def fake_run(ws_, path, env):
                with open(env["DAD_LINK_JOB"], encoding="utf-8") as f:
                    ran.update(script=os.path.basename(path), job=json.load(f), phase=ws_.phase)
                return True
            with mock.patch.object(voice, "worker_call", lambda *a, **k: batch), mock.patch.object(main, "run_script", fake_run):
                r = self.dad.post("/api/voice/send-dad-link")
                self.assertEqual(r.json()["status"], "started", r.text)
                for _ in range(50):
                    if ran and not ws.running:
                        break
                    time.sleep(0.05)
            self.assertEqual(ran, {"script": "phase5_dad_link.py", "phase": "dadlink",
                                   "job": {"to": "9876543210", "text": voice.dad_link_text("https://voice.example/a/T", 2)}})

            done = {"batch": {"id": "b1", "state": "done", "dad_approval": "approved"}, "policies": []}
            with mock.patch.object(voice, "worker_call", lambda *a, **k: done):
                self.assertEqual(self.dad.post("/api/voice/send-dad-link").status_code, 409)
        finally:
            self.cfg(VOICE_WORKER_URL="")

    def test_bad_advisor_phone_creates_nothing(self):
        r = self.admin.post("/api/admin/advisors", json={"id": "x1", "name": "X", "password": "xxxxxxxx1", "phone": "123"})
        self.assertEqual(r.status_code, 400)
        self.assertNotIn("x1", [a["id"] for a in self.admin.get("/api/admin/advisors").json()["advisors"]])

    def test_template_typos_are_refused(self):
        r = self.cfg(WHATSAPP_MESSAGE="Dear {customer_name}")
        self.assertEqual(r["status"], "error")
        self.assertIn("customer_name", r["errors"][0])
        self.assertEqual(self.cfg(REMINDER_MESSAGE="Offer {50% off}")["status"], "error")

    def test_new_message_fields_are_accepted(self):
        r = self.cfg(WHATSAPP_MESSAGE="🔔 *RENEWAL DUE {due_in}* · {name}, due {due_date}")
        self.assertEqual(r["status"], "ok", r)

    def test_unconfirmed_send_is_not_re_ticked(self):
        note, ticked = main.pending_note(main.get_workspace("dad"), {"mobile": "9000000005", "pdf_path": "",
            "send_status": "Unconfirmed: still pending"}, "reminder")
        self.assertFalse(ticked)
        self.assertIn("Not confirmed", note)

    def test_review_warns_when_a_family_policy_is_outside_the_dates(self):
        ws = main.get_workspace("booktest")
        conn = main.customers.connect(ws.book_db)
        with conn:
            main.customers._upsert(conn, "P12", {"proposer_name": "RAVI", "to_date": "2026-10-12"}, "scrape",
                                   "9000000007", "portal")
            main.customers._upsert(conn, "P10", {"proposer_name": "RAVI", "to_date": "2026-10-10"}, "scrape",
                                   "9000000007", "portal")
            main.customers._upsert(conn, "FAR", {"proposer_name": "RAVI", "to_date": "2027-03-01"}, "scrape",
                                   "9000000007", "portal")
        conn.close()
        listed = [{"policy_no": "P10", "mobile": "9000000007", "expiry_date": "10-10-2026", "note": ""},
                  {"policy_no": "X1", "mobile": "9000000008", "expiry_date": "10-10-2026", "note": ""}]
        notes = main.missing_family_policies(ws, listed, listed, "notice")
        self.assertIn("P12 due 12-10-2026", notes[0])
        self.assertIn("widen the dates", notes[0])
        self.assertNotIn("FAR", notes[0], "a policy months away isn't a reason to widen")
        self.assertEqual(notes[1], "")
        both = listed + [{"policy_no": "P12", "mobile": "9000000007", "expiry_date": "12-10-2026", "note": ""}]
        self.assertEqual(main.missing_family_policies(ws, both, both, "notice")[0], "", "both in the list: no note")
        self.assertEqual(main.missing_family_policies(ws, listed, listed, "reminder")[0], "",
                         "in a reminder run the missing one has most likely been paid")

    def test_birthdays_today_with_card_and_caption_only_from_the_chosen_computer(self):
        import csv as _csv
        from datetime import date as _date
        ws = main.get_workspace("uncle")

        def tidy():
            c = main.customers.connect(ws.book_db)
            with c:
                c.execute("DELETE FROM policies WHERE policy_no='2222000000000001'")
                c.execute("DELETE FROM members WHERE policy_no='2222000000000001'")
            c.close()
        self.addCleanup(tidy)
        conn = main.customers.connect(ws.book_db)
        with conn:
            main.customers._upsert(conn, "2222000000000001", {"proposer_name": "RAVI KUMAR", "to_date": "2099-01-01"},
                                   "scrape", "9000000011", "portal")
        conn.close()
        today = _date.today()
        path = os.path.join(ws.dir, "bday_members.csv")
        with open(path, "w", newline="") as f:
            w = _csv.writer(f)
            w.writerow(["policy_no", "n", "label", "name", "relation", "dob"])
            w.writerow(["2222000000000001", 1, "Adult 1", "RAVI KUMAR", "SELF", f"{today.day:02d}/{today.month:02d}/1980"])
        conn = main.customers.connect(ws.book_db)
        main.customers.ingest_members(conn, path)
        conn.close()
        d = self.uncle.get("/api/birthdays").json()
        self.assertFalse(d["enabled"])
        g = d["groups"][0]
        self.assertEqual(g["mobile"], "9000000011")
        self.assertIn(g["design"], main.birthday_card.ROTATION)
        self.assertIn("Ravi Kumar", g["caption"])
        r = self.uncle.post("/api/birthdays/send", json={"keys": [g["key"]]})
        self.assertEqual(r.status_code, 400, "not the birthday computer: nothing is sent")
        self.assertIn("one computer", r.json()["detail"])

    def test_dashboard_page_is_never_served_stale_after_an_update(self):
        r = TestClient(main.app).get("/")
        self.assertEqual(r.headers.get("cache-control"), "no-cache")
        self.assertEqual(self.dad.get("/api/status").headers.get("cache-control"), "no-store")

    def test_advisor_own_number_starts_unticked(self):
        self.cfg(ADVISOR_PHONE="9000000006")
        note, ticked = main.pending_note(main.get_workspace("dad"), {"mobile": "+91 90000 00006", "pdf_path": ""},
                                         "reminder")
        self.assertFalse(ticked)
        self.assertIn("your own number", note)

    def test_notice_must_fit_a_whatsapp_caption(self):
        r = self.cfg(WHATSAPP_MESSAGE="Hi {name} " + "x" * 1100)
        self.assertIn("too long", r["errors"][0])

    def test_test_mode_needs_a_test_number(self):
        r = self.cfg(SAFE_TEST_MODE=True, TEST_NUMBER="")
        self.assertEqual(r["status"], "error")

    # ── runs ──
    def test_date_range_checked(self):
        r = self.dad.post("/api/run", json={**RUN, "from_date": "2026-12-01", "to_date": "2026-11-01"})
        self.assertEqual(r.status_code, 400)

    def test_double_start_is_refused(self):
        results = []
        go = threading.Barrier(2)

        def start(client):
            go.wait()
            results.append(client.post("/api/run", json=RUN).json()["status"])

        twin = login("dad", "dad-pass-1")
        threads = [threading.Thread(target=start, args=(c,)) for c in (self.dad, twin)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(sorted(results), ["error", "started"])
        wait_idle(self.dad)

    def test_advisors_run_in_parallel_into_their_own_folders(self):
        self.assertEqual(self.dad.post("/api/run", json=RUN).json()["status"], "started")
        self.assertEqual(self.uncle.post("/api/run", json=RUN).json()["status"], "started")
        wait_idle(self.dad)
        wait_idle(self.uncle)
        for who in ("dad", "uncle"):
            self.assertTrue(os.path.exists(os.path.join(DATA, "advisors", who, "renewals.csv")))
        self.assertEqual(self.dad.get("/api/stats").json()["total"], 2)

    def test_health_check_reports_problem_and_snapshot(self):
        ws = main.get_workspace("uncle")
        os.makedirs(os.path.join(ws.dir, "profiles", "whatsapp"), exist_ok=True)
        open(os.path.join(ws.dir, "profiles", "whatsapp", "x"), "w").close()      # looks set up
        self.assertEqual(self.uncle.post("/api/health/check").json()["status"], "started")
        time.sleep(0.3)
        self.assertEqual(self.uncle.post("/api/run", json=RUN).json()["status"], "error", "runs wait for the check")
        end = time.time() + 10
        while self.uncle.get("/api/status").json()["checking"] and time.time() < end:
            time.sleep(0.2)
        h = self.uncle.get("/api/status").json()["health"]
        self.assertEqual(h["overall"], "broken")
        self.assertEqual(h["parts"]["whatsapp"]["message"], "search changed")
        snap = h["snapshots"][0]
        r = self.uncle.get(f"/api/snapshots/{snap}")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["content-type"], "application/zip")
        self.assertEqual(self.dad.get(f"/api/snapshots/{snap}").status_code, 404, "another advisor's snapshot")
        self.assertEqual(self.uncle.get("/api/snapshots/..%2Faccounts").status_code, 404)

    def test_send_refused_without_test_number(self):
        main.save_settings(main.get_workspace("uncle"), {"SAFE_TEST_MODE": True, "TEST_NUMBER": ""})
        r = self.uncle.post("/api/run-phase2", json=RUN).json()
        self.assertEqual(r["status"], "error")
        self.assertIn("test number", r["message"])

    # ── backups ──
    def test_backups_are_off_without_a_key(self):
        before = main.backup.list_backups()
        o = self.admin.get("/api/admin/backups").json()
        self.assertFalse(o["enabled"])
        self.assertEqual(self.admin.post("/api/admin/backups/run").json()["status"], "error")
        self.assertEqual(main.backup.list_backups(), before, "nothing written without a key — never unencrypted")
        self.assertFalse([f for f in os.listdir(BACKUPS) if not f.endswith((".age", ".json"))], "no stray files")

    def test_only_the_admin_reaches_backups(self):
        self.assertEqual(self.dad.get("/api/admin/backups").status_code, 403)
        self.assertEqual(self.dad.post("/api/admin/backups/run").status_code, 403)
        self.assertEqual(self.dad.get("/api/admin/backups/renewals_2026-01-01_000000.tar.gz.age").status_code, 403)
        self.assertEqual(self.admin.get("/api/admin/backups/..%2F..%2Faccounts.json").status_code, 404)

    @unittest.skipUnless(shutil.which("age") and shutil.which("age-keygen"), "age is not installed")
    def test_backup_is_encrypted_and_restorable(self):
        key = os.path.join(tempfile.mkdtemp(prefix="sr_test_key_"), "test-backup-key.txt")
        subprocess.run(["age-keygen", "-o", key], check=True, capture_output=True)
        public = subprocess.run(["age-keygen", "-y", key], check=True, capture_output=True, text=True).stdout.strip()
        os.environ["BACKUP_AGE_RECIPIENT"] = public
        self.addCleanup(os.environ.pop, "BACKUP_AGE_RECIPIENT", None)
        dad_dir = os.path.join(DATA, "advisors", "dad")
        os.makedirs(os.path.join(dad_dir, "profiles", "whatsapp"), exist_ok=True)
        with open(os.path.join(dad_dir, "profiles", "whatsapp", "Cookies"), "w") as f:
            f.write("session")
        with open(os.path.join(dad_dir, "renewals.csv"), "w") as f:
            f.write("name,mobile\nSecret Customer,9876543210\n")

        r = self.admin.post("/api/admin/backups/run").json()
        self.assertEqual(r["status"], "ok", r)
        name = r["files"][0]["name"]
        blob = self.admin.get(f"/api/admin/backups/{name}").content
        self.assertTrue(blob.startswith(b"age-encryption.org/v1"))
        self.assertNotIn(b"Secret Customer", blob)

        plain = subprocess.run(["age", "-d", "-i", key], input=blob, check=True, capture_output=True).stdout
        import io, tarfile
        names = tarfile.open(fileobj=io.BytesIO(plain), mode="r:gz").getnames()
        self.assertIn("data/accounts.json", names)
        self.assertIn("data/advisors/dad/renewals.csv", names)
        self.assertFalse([n for n in names if "/profiles" in n], "browser sessions are left out")

    # ── customer book ──
    def test_book_run_fills_the_book_and_never_touches_the_send_list(self):
        send_list = os.path.join(DATA, "advisors", "uncle", "renewals.csv")
        with open(send_list, "w") as f:
            f.write("name,policy_no,notice_sent\nPENDING,9000000000000001,No\n")
        r = self.uncle.post("/api/run", json={**RUN, "mode": "book"}).json()
        self.assertEqual(r["status"], "started", r)
        wait_idle(self.uncle)
        st = self.uncle.get("/api/status").json()
        self.assertEqual(st["last_event"]["type"], "book_done", st["last_event"])
        with open(send_list) as f:
            self.assertIn("PENDING", f.read(), "the send list must be left alone")
        book = self.uncle.get("/api/customers").json()
        self.assertEqual(book["summary"]["policies"], 2)
        self.assertEqual(book["customers"][0]["mobile"], "9876543210")
        self.assertTrue(os.path.exists(os.path.join(DATA, "advisors", "uncle", "customers.db")),
                        "each advisor's book is a separate file in their own folder")

    def test_premium_report_upload(self):
        report = ("policy_number,previous_policy_number,policy_category,proposer_name,premium,policy_to_date\n"
                  "2000000000000001,,FRESH,NEW CUSTOMER,26631,06/10/2027\n")
        r = self.dad.post("/api/customers/report", files={"file": ("premium_report.csv", report, "text/csv")})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["added"], 1)
        bad = self.dad.post("/api/customers/report", files={"file": ("photo.png", b"x", "image/png")})
        self.assertEqual(bad.status_code, 400)
        self.assertFalse([f for f in os.listdir(os.path.join(DATA, "advisors", "dad")) if f.startswith(".report_upload")],
                         "the uploaded file isn't kept")
        card = self.dad.get("/api/customers?q=new customer").json()["customers"][0]
        self.assertEqual(card["key"], "policy:2000000000000001")
        self.assertEqual(self.dad.post("/api/customers/policy/2000000000000001/mobile",
                                       json={"mobile": "90000 00009"}).status_code, 200)
        self.assertEqual(self.dad.get("/api/customers/9000000009").json()["names"], ["New Customer"])

    # ── unlink WhatsApp ──
    def test_unlink_whatsapp_forgets_the_session(self):
        from unittest import mock
        ws = main.get_workspace("uncle")
        profile = ws.profile("whatsapp")
        os.makedirs(profile, exist_ok=True)
        with open(os.path.join(profile, "Cookies"), "w") as f:
            f.write("session")
        ws.set_connection("whatsapp", "linked")
        # WhatsApp's own Log out can't run here (no Chrome) → session still removed, phone hint given
        with mock.patch.object(main.chrome, "launch", side_effect=RuntimeError("no chrome in tests")), \
                mock.patch.object(main.chrome, "is_running", return_value=False), mock.patch.object(main.chrome, "stop"):
            r = self.uncle.post("/api/screen/whatsapp/unlink")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(r.json()["logged_out"])
        self.assertIn("Linked devices", r.json()["message"], "tells them to remove it on the phone too")
        self.assertFalse(os.path.exists(profile), "the saved session is gone")
        self.assertEqual(self.uncle.get("/api/status").json()["connections"]["whatsapp"]["state"], "not_setup")

    def test_unlink_refused_during_a_run(self):
        ws = main.get_workspace("uncle")
        ws.running = True
        self.addCleanup(setattr, ws, "running", False)
        self.assertEqual(self.uncle.post("/api/screen/whatsapp/unlink").status_code, 409)

    def test_unlink_never_deletes_a_folder_outside_the_app(self):
        from unittest import mock
        outside = tempfile.mkdtemp(prefix="sr_real_session_")
        with mock.patch.dict(os.environ, {"WHATSAPP_PROFILE_DIR_UNCLE": outside}), \
                mock.patch.object(main.chrome, "launch", side_effect=RuntimeError("no chrome")), \
                mock.patch.object(main.chrome, "is_running", return_value=False), mock.patch.object(main.chrome, "stop"):
            self.uncle.post("/api/screen/whatsapp/unlink")
        self.assertTrue(os.path.exists(outside), "a session folder pointed to from outside is left alone")



if __name__ == "__main__":
    unittest.main()
