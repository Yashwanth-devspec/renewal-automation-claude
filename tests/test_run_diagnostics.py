"""Recovery regression tests using fake downloads and local data only."""
import json
import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="sr_diagnostics_"))
sys.path[:0] = [str(ROOT / "backend"), str(ROOT)]

import main
import run_diagnostics as d
import phase4_schedules as p4
from fastapi import HTTPException


class DiagnosticTests(unittest.TestCase):
    def test_portal_evidence_is_allowlisted_and_bounded(self):
        diag = d.RunDiagnostic()
        for _ in range(5):
            self.assertTrue(diag.observe("SR_PORTAL_EVIDENCE " + json.dumps({
                "stage": "locate date option", "requested": "last15Days",
                "applied_period": "last7Days", "option_count": 0, "radio_count": 0,
                "apply_count": 1, "selected": None, "drawer_visible": False,
                "url": "https://example.invalid/private", "applied_tab": "SECRET",
                "category_count": -1, "phone": "9999999999",
            })))
        issue = diag.issue("scrape", "schedules", "failed", "v1", {})
        self.assertEqual(len(issue["portal_evidence"]), 3)
        self.assertEqual(issue["portal_evidence"][-1]["apply_count"], 1)
        for banned in ("SECRET", "private", "9999999999", "category_count"):
            self.assertNotIn(banned, json.dumps(issue))

    def test_filter_option_stage_is_distinct_from_open(self):
        diag = d.RunDiagnostic()
        diag.observe("Renewed filter stage: open right-side date control")
        diag.observe("Renewed filter stage: locate date option")
        diag.observe("Portal date filter attempt 1/2 failed at 'open right-side date control' (TimeoutError).")
        self.assertEqual(diag.stage, "filter_option")
        self.assertEqual(diag.reason, "portal_filter")

    def test_only_safe_structured_fields_are_retained(self):
        diag = d.RunDiagnostic()
        diag.observe('File "/Users/private-name/customers.py", line 42, in customer')
        diag.observe('TimeoutError: private-name 9876543210 bearer SECRET')
        diag.observe('SR_RESULT ' + json.dumps({"kind": "schedule_fetch", "inspected": 3,
                    "ready": 2, "missing": 1, "downloaded": 1, "scan_complete": True,
                    "secret": "SECRET", "name": "private-name"}))
        issue = diag.issue("scrape", "schedules", "partial", "v1", {"count": 3, "name": "private-name"})
        raw = json.dumps(issue)
        for secret in ("private-name", "9876543210", "SECRET", "/Users/"):
            self.assertNotIn(secret, raw)
        self.assertEqual(issue["locations"], ["customers.py:42"])
        self.assertEqual(issue["exception"], "TimeoutError")
        self.assertEqual(issue["result"]["missing"], 1)

    def test_retry_uses_original_dates_and_no_force(self):
        saved = d.schedule_retry("last7Days", "", "", date(2026, 12, 21))
        self.assertEqual(d.retry_request(saved, date(2026, 12, 21))["filter_range"], "last7Days")
        self.assertEqual(d.retry_request(saved, date(2026, 12, 22)),
                         {"filter_range": "custom", "from_date": "2026-12-14",
                          "to_date": "2026-12-21", "force": False})
        with self.assertRaises(ValueError):
            d.schedule_retry("custom", "2026-12-21", "2026-12-20")

    def test_filter_failure_records_precise_safe_stage(self):
        diag = d.RunDiagnostic()
        diag.observe("Renewed filter stage: select date option")
        diag.observe("Portal date filter attempt 1/2 failed at 'select date option' (TimeoutError)")
        self.assertEqual(diag.reason, "portal_filter")
        self.assertEqual(diag.stage, "filter_select")
        self.assertEqual(diag.exception, "TimeoutError")
        diag.observe("Selected Renewed filter: Last 15 days")
        self.assertEqual(diag.reason, "")
        self.assertEqual(diag.exception, "")

    def test_recovered_login_not_reported_as_expired(self):
        diag = d.RunDiagnostic()
        diag.observe("ACTION REQUIRED — Please log in to Star Health portal")
        diag.observe("Login detected")
        self.assertEqual(diag.reason, "")


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(patch.stopall)
        patch.object(main, "ADVISORS_DIR", self.tmp.name).start()
        patch.object(main, "LAPTOP_MODE", False).start()
        patch.object(main, "run_sync").start()
        patch.object(main, "voice_sync_quietly").start()
        patch.object(main, "launch_worker", side_effect=lambda ws, worker: worker()).start()
        self.ws = main.Workspace("test")

    def result(self, inspected, ready, complete):
        def fake(ws, script, env):
            ws.run_diagnostic.observe("SR_RESULT " + json.dumps({"kind": "schedule_fetch",
                "inspected": inspected, "ready": ready, "downloaded": ready,
                "missing": inspected - ready, "scan_complete": complete}))
            return complete and ready == inspected
        return fake

    def test_partial_fetch_persists_and_retry_success_clears_report(self):
        with patch.object(main, "run_script", side_effect=self.result(3, 2, True)):
            main.fetch_schedules_endpoint(main.ScheduleFetchRequest(filter_range="custom",
                from_date="2026-12-15", to_date="2026-12-21"), self.ws)
        self.assertFalse(self.ws.running)
        self.assertEqual(self.ws.last_event["type"], "partial")
        restarted = main.Workspace("test")
        self.assertEqual(len(restarted.issues), 1)
        issue = restarted.issues[0]
        self.assertEqual(issue["result"]["missing"], 1)
        with patch.object(main, "run_script", side_effect=self.result(3, 3, True)) as script:
            self.assertEqual(main.retry_run_issue(issue["id"], restarted)["status"], "started")
            self.assertEqual(script.call_args.args[2]["FORCE_REDOWNLOAD"], "0")
            self.assertEqual(script.call_args.args[2]["SCHEDULE_FROM"], "2026-12-15")
        self.assertEqual(restarted.last_event["type"], "schedules_done")
        self.assertEqual(main.Workspace("test").issues, [])

    def test_empty_unverified_list_is_failure(self):
        with patch.object(main, "run_script", side_effect=self.result(0, 0, False)):
            main.fetch_schedules_endpoint(main.ScheduleFetchRequest(), self.ws)
        self.assertEqual(self.ws.last_event["type"], "failed")

    def test_filter_assistance_does_not_mark_portal_logged_out(self):
        main.begin(self.ws, "scrape", "schedules")
        self.ws.retry_info = {"from_date": "2026-12-06", "to_date": "2026-12-21"}
        with patch.object(self.ws, "set_connection") as conn:
            main.track_progress(self.ws, "ACTION REQUIRED — Please select the Renewed date filter.")
            self.assertEqual(self.ws.attention["screen"], "portal")
            self.assertIn("2026-12-06", self.ws.attention["reason"])
            conn.assert_not_called()
            main.track_progress(self.ws, "Selected Renewed filter: Last 15 days")
            self.assertIsNone(self.ws.attention)

    def test_send_failure_never_retryable(self):
        main.begin(self.ws, "send", "reminder")
        main.finish(self.ws, "failed", "private data")
        issue = self.ws.issues[0]
        with self.assertRaises(HTTPException) as cm:
            main.retry_run_issue(issue["id"], self.ws)
        self.assertEqual(cm.exception.status_code, 409)
        main.dismiss_run_issue(issue["id"], self.ws)
        self.assertEqual(main.Workspace("test").issues, [])

    def test_valid_date_range_required_before_start(self):
        with self.assertRaises(HTTPException):
            main.fetch_schedules_endpoint(main.ScheduleFetchRequest(filter_range="custom"), self.ws)
        self.assertFalse(self.ws.running)


class WorkerGuardTests(unittest.TestCase):
    def test_unexpected_worker_exception_releases_running_state(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(main, "ADVISORS_DIR", tmp), \
             patch.object(main, "LAPTOP_MODE", False):
            ws = main.Workspace("test")
            main.begin(ws, "scrape", "schedules")
            def crash():
                raise RuntimeError("customer-name must never enter report")
            with patch.object(main.threading, "Thread") as thread:
                thread.side_effect = lambda **kw: MagicMock(start=kw["target"])
                main.launch_worker(ws, crash)
            self.assertFalse(ws.running)
            self.assertEqual(ws.last_event["type"], "failed")
            self.assertNotIn("customer-name", json.dumps(ws.issues))


class PdfRecoveryTests(unittest.TestCase):
    def test_bounded_retry_and_stop(self):
        page = MagicMock()
        download = MagicMock(side_effect=[(False, ""), (True, "mobile")])
        with patch.object(p4, "_stop_requested", return_value=False), \
             patch.object(p4, "_is_login_page", return_value=False), \
             patch.object(p4.time, "sleep"):
            self.assertEqual(p4._retry_pdf_download(page, download), (True, "mobile"))
            self.assertEqual(download.call_count, 2)
            download = MagicMock(return_value=(False, ""))
            self.assertFalse(p4._retry_pdf_download(page, download)[0])
            self.assertEqual(download.call_count, 2)
        with patch.object(p4, "_stop_requested", return_value=True):
            download = MagicMock()
            self.assertFalse(p4._retry_pdf_download(page, download)[0])
            download.assert_not_called()

    def test_expired_login_never_retried(self):
        download = MagicMock(return_value=(False, ""))
        with patch.object(p4, "_stop_requested", return_value=False), \
             patch.object(p4, "_is_login_page", return_value=True):
            with self.assertRaises(p4.PortalLoginRequired):
                p4._retry_pdf_download(MagicMock(), download)
            download.assert_called_once()

    def test_incomplete_download_never_overwrites_saved_pdf(self):
        with tempfile.TemporaryDirectory() as tmp:
            final = Path(tmp) / "schedule.pdf"
            good = b"%PDF-1.7\n" + b"x" * 600 + b"\n%%EOF"
            final.write_bytes(good)
            download = MagicMock(url="https://example.invalid/document")
            download.save_as.side_effect = lambda path: Path(path).write_bytes(b"%PDF-1.7\n" + b"y" * 600)
            with self.assertRaises(RuntimeError):
                p4._save_download_to_pdf(download, str(final))
            self.assertEqual(final.read_bytes(), good)
            self.assertFalse(Path(str(final) + ".download").exists())
            download.save_as.side_effect = lambda path: Path(path).write_bytes(good + b"\n")
            p4._save_download_to_pdf(download, str(final))
            self.assertEqual(final.read_bytes(), good + b"\n")


if __name__ == "__main__":
    unittest.main()
