"""
Backend rules that must never break — run before every deploy:

    python3 -m unittest discover tests

Uses a throwaway data folder and fake phase scripts: no Chrome, no portal, no WhatsApp.
"""
import os
import sys
import tempfile
import textwrap
import threading
import time
import unittest

DATA = tempfile.mkdtemp(prefix="sr_test_")
os.environ.update(DATA_DIR=DATA, ADMIN_USER="boss", ADMIN_PASSWORD="boss-password-1")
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
        path = os.path.join(os.environ["DATA_DIR"], "renewals.csv")
        with open(path, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=["name", "policy_no", "expiry_date", "mobile", "notice_sent"])
            w.writeheader()
            for i in (1, 2):
                w.writerow({"name": f"C{i}", "policy_no": f"P{i}", "expiry_date": "01-11-2026",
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

    def test_bad_advisor_phone_creates_nothing(self):
        r = self.admin.post("/api/admin/advisors", json={"id": "x1", "name": "X", "password": "xxxxxxxx1", "phone": "123"})
        self.assertEqual(r.status_code, 400)
        self.assertNotIn("x1", [a["id"] for a in self.admin.get("/api/admin/advisors").json()["advisors"]])

    def test_template_typos_are_refused(self):
        r = self.cfg(WHATSAPP_MESSAGE="Dear {customer_name}")
        self.assertEqual(r["status"], "error")
        self.assertIn("customer_name", r["errors"][0])
        self.assertEqual(self.cfg(REMINDER_MESSAGE="Offer {50% off}")["status"], "error")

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


if __name__ == "__main__":
    unittest.main()
