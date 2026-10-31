"""
Sender rules that must never break (no Chrome, no WhatsApp — the send step is stubbed):

    python3 -m unittest discover tests
"""
import csv
import os
import sys
import tempfile
import unittest
from datetime import datetime as real_datetime

DATA = tempfile.mkdtemp(prefix="sr_sender_test_")
os.environ.setdefault("DATA_DIR", DATA)
os.environ["RENEWAL_MODE"] = "notice"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import phase2_whatsapp as w  # noqa: E402

ROW = {"name": "VENKAT REDDY .", "policy_no": "1234112501049120", "expiry_date": "20-10-2026",
       "premium": "14,775", "product_type": "SUPER SURPLUS", "sum_insured": "500000"}


class FixedDay(real_datetime):
    """datetime whose now() is a chosen day — the day the message is 'sent'."""
    day = real_datetime(2026, 10, 14)

    @classmethod
    def now(cls, tz=None):
        return cls.day


class SenderRules(unittest.TestCase):
    def setUp(self):
        self.addCleanup(setattr, w, "datetime", w.datetime)
        w.datetime = FixedDay
        self.pdf = os.path.join(DATA, "notice.pdf")
        with open(self.pdf, "wb") as f:
            f.write(b"%PDF-1.4 test")
        self.sent = []
        self.addCleanup(setattr, w, "_send_whatsapp_message", w._send_whatsapp_message)
        w._send_whatsapp_message = lambda page, phone, msg, pdf: (self.sent.append(msg), ("Sent", ""))[1]
        for name, value in (("SAFE_TEST_MODE", False), ("DRY_RUN_WHATSAPP", False), ("ADVISOR_PHONE", "9876543210"),
                            ("ADVISOR_NAME", "N Shiva"), ("IS_REMINDER", False)):
            self.addCleanup(setattr, w, name, getattr(w, name))
            setattr(w, name, value)

    def message(self, row=ROW, day=(2026, 10, 14)):
        FixedDay.day = real_datetime(*day)
        w._process_customer(None, row, "9876543210", self.pdf)
        return self.sent[-1]

    # ── countdown, counted on the day it's sent ──
    def test_due_in_follows_the_send_day(self):
        for day, words in (((2026, 10, 14), "in 6 days"), ((2026, 10, 17), "in 3 days"), ((2026, 10, 19), "tomorrow"),
                           ((2026, 10, 20), "today"), ((2026, 10, 21), "1 day ago"), ((2026, 10, 22), "2 days ago")):
            self.assertIn(f"RENEWAL DUE {words}", self.message(day=day).splitlines()[0], day)

    def test_unreadable_date_still_makes_a_sentence(self):
        self.assertEqual(w._due_in("soon"), "on soon")
        self.assertEqual(w._due_date("soon"), "soon")

    def test_due_date_written_out(self):
        self.assertEqual(w._due_date("20-10-2026"), "Tue, 20 Oct 2026")

    # ── names ──
    def test_names_in_normal_case(self):
        self.assertEqual(w._display_name("VENKAT REDDY ."), "Venkat Reddy")
        self.assertEqual(w._display_name("GOLIPERAYU -"), "Goliperayu")
        self.assertEqual(w._display_name("Anita deSouza"), "Anita deSouza", "mixed case is left alone")

    # ── message content ──
    def test_notice_has_headline_facts_and_signature(self):
        msg = self.message()
        self.assertIn("*Venkat Reddy*", msg)
        self.assertIn("Tue, 20 Oct 2026", msg)
        self.assertIn("₹5,00,000", msg)
        self.assertIn("N Shiva", msg)
        self.assertNotIn("{", msg, "every placeholder filled")
        self.assertLessEqual(len(msg), 1024, "fits a WhatsApp document caption")

    def test_unknown_cover_and_plan_lines_are_left_out(self):
        msg = self.message(row={**ROW, "sum_insured": "", "product_type": ""})
        self.assertNotIn("Cover", msg)
        self.assertNotIn("Plan", msg)
        self.assertIn("Premium", msg)

    # ── never send twice ──
    def test_already_sent_customer_is_skipped_by_the_sender_itself(self):
        csv_path, history = os.path.join(DATA, "renewals.csv"), os.path.join(DATA, "sent_history.csv")
        for name, value in (("CSV_PATH", csv_path), ("HISTORY_PATH", history)):
            self.addCleanup(setattr, w, name, getattr(w, name))
            setattr(w, name, value)
        rows = [dict(ROW, name="Old", policy_no="1111", mobile="9876543210", pdf_path=self.pdf, notice_sent="No",
                     send_whatsapp="Yes", send_status="", sent_at=""),
                dict(ROW, name="New", policy_no="2222", mobile="9876543210", pdf_path=self.pdf, notice_sent="No",
                     send_whatsapp="Yes", send_status="", sent_at="")]
        with open(csv_path, "w", newline="") as f:
            out = csv.DictWriter(f, fieldnames=rows[0])
            out.writeheader()
            out.writerows(rows)
        with open(history, "w") as f:
            f.write("sent_at,mode,policy_no,expiry_date,name,mobile\n"
                    "14-10-2026 10:30,notice,1111,20-10-2026,Old,9876543210\n")

        def no_chrome(*a, **k):
            raise RuntimeError("stop before Chrome")
        self.addCleanup(setattr, w.chrome, "launch", w.chrome.launch)
        w.chrome.launch = no_chrome
        w.run_whatsapp_sender()

        result = {r["policy_no"]: r for r in csv.DictReader(open(csv_path))}
        self.assertEqual(result["1111"]["send_status"], "Already sent 14-10-2026 10:30")
        self.assertEqual(result["1111"]["notice_sent"], "Yes")
        self.assertEqual(result["2222"]["send_status"], "", "the new customer is still to send")
        self.assertEqual(result["2222"]["notice_sent"], "No")



class OpeningTheRightChat(unittest.TestCase):
    """The previous customer's chat stays on screen for a moment after the click (slow laptops)."""
    class Page:
        def __init__(self):
            self.clicks = 0
        def wait_for_selector(self, *a, **k):
            pass

    class Row:
        def __init__(self, page):
            self.page = page
        def click(self, **k):
            self.page.clicks += 1

    def setUp(self):
        for name in ("_search_new_chat", "_opened_chat", "_reset_ui", "_send_pdf_with_caption", "CHAT_SWITCH_SECONDS"):
            self.addCleanup(setattr, w, name, getattr(w, name))
        self.page = self.Page()
        w._search_new_chat = lambda page, phone: ("found", self.Row(page), "Ravi (STAR C)")
        w._reset_ui = lambda page: None
        w._send_pdf_with_caption = lambda page, pdf, msg: ("Sent", "")
        w.CHAT_SWITCH_SECONDS = 1

    def showing(self, *answers):
        """_opened_chat answers in turn (None = the right chat), then keeps the last one."""
        answers = list(answers)
        w._opened_chat = lambda page, phone, title: answers.pop(0) if len(answers) > 1 else answers[0]

    def test_waits_for_the_new_chat_to_replace_the_old_one(self):
        self.showing("Previous Customer", "Previous Customer", None)
        self.assertEqual(w._send_whatsapp_message(self.page, "919876543210", "hi", "x.pdf"), ("Sent", ""))
        self.assertEqual(self.page.clicks, 1)

    def test_searches_again_once_then_sends(self):
        def opened(page, phone, title):
            return None if page.clicks == 2 else "Previous Customer"
        w._opened_chat = opened
        self.assertEqual(w._send_whatsapp_message(self.page, "919876543210", "hi", "x.pdf"), ("Sent", ""))
        self.assertEqual(self.page.clicks, 2)

    def test_never_sends_into_the_wrong_chat(self):
        self.showing("Previous Customer")
        status, reason = w._send_whatsapp_message(self.page, "919876543210", "hi", "x.pdf")
        self.assertEqual(status, "Failed")
        self.assertIn("Previous Customer", reason)
        self.assertEqual(self.page.clicks, 2)


if __name__ == "__main__":
    unittest.main()
