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
        w._process_customer(None, row, "9000000009", self.pdf)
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
        self.assertEqual(w._display_name("MRS.A.SRIVIDYA"), "Mrs. A. Srividya")
        self.assertEqual(w._display_name("V.KRISHNA MURTHY ."), "V. Krishna Murthy")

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

    # ── already sent vs deliberate resend ──
    def test_already_sent_unticked_skipped_and_reticked_allowed(self):
        csv_path, history = os.path.join(DATA, "renewals.csv"), os.path.join(DATA, "sent_history.csv")
        for name, value in (("CSV_PATH", csv_path), ("HISTORY_PATH", history)):
            self.addCleanup(setattr, w, name, getattr(w, name))
            setattr(w, name, value)
        rows = [dict(ROW, name="Old", policy_no="1111", mobile="9876543210", pdf_path=self.pdf, notice_sent="No",
                     send_whatsapp="No", send_status="", sent_at=""),
                dict(ROW, name="Resend", policy_no="1112", mobile="9876543210", pdf_path=self.pdf, notice_sent="No",
                     send_whatsapp="Yes", send_status="", sent_at=""),
                dict(ROW, name="New", policy_no="2222", mobile="9876543210", pdf_path=self.pdf, notice_sent="No",
                     send_whatsapp="Yes", send_status="", sent_at="")]
        with open(csv_path, "w", newline="") as f:
            out = csv.DictWriter(f, fieldnames=rows[0])
            out.writeheader()
            out.writerows(rows)
        with open(history, "w") as f:
            f.write("sent_at,mode,policy_no,expiry_date,name,mobile\n"
                    "14-10-2026 10:30,notice,1111,20-10-2026,Old,9876543210\n"
                    "14-10-2026 10:35,notice,1112,20-10-2026,Resend,9876543210\n")

        def no_chrome(*a, **k):
            raise RuntimeError("stop before Chrome")
        self.addCleanup(setattr, w.chrome, "launch", w.chrome.launch)
        w.chrome.launch = no_chrome
        w.run_whatsapp_sender()

        result = {r["policy_no"]: r for r in csv.DictReader(open(csv_path))}
        self.assertEqual(result["1111"]["send_status"], "Already sent 14-10-2026 10:30")
        self.assertEqual(result["1111"]["notice_sent"], "Yes")
        self.assertEqual(result["1112"]["notice_sent"], "No", "re-ticked customer stays pending to resend")
        self.assertEqual(result["2222"]["send_status"], "", "the new customer is still to send")
        self.assertEqual(result["2222"]["notice_sent"], "No")


class FamilySends(SenderRules):
    """Several policies on one number go together: one message, every PDF, each policy recorded."""
    def setUp(self):
        super().setUp()
        FixedDay.day = real_datetime(2026, 10, 14)
        self.pdfs = []
        self.addCleanup(setattr, w, "_send_pdf_with_caption", w._send_pdf_with_caption)
        w._send_pdf_with_caption = lambda page, pdf, caption: (self.pdfs.append((pdf, caption)), ("Sent", ""))[1]
        self.first_pdf = []
        w._send_whatsapp_message = lambda page, phone, msg, pdf: (self.sent.append(msg), self.first_pdf.append(pdf),
                                                                  ("Sent", ""))[2]

    def family(self, *names):
        import pandas as pd
        rows = []
        for n, (name, due) in enumerate(names):
            pdf = os.path.join(DATA, f"p{n}.pdf")
            with open(pdf, "wb") as f:
                f.write(b"%PDF-1.4")
            rows.append(dict(ROW, name=name, policy_no=f"55{n}", expiry_date=due, mobile="9000000001", pdf_path=pdf))
        return pd.DataFrame(rows)

    def test_policies_on_one_number_are_grouped_soonest_first(self):
        import pandas as pd
        df = pd.concat([self.family(("SON", "28-10-2026"), ("FATHER", "20-10-2026")),
                        pd.DataFrame([dict(ROW, policy_no="999", mobile="9000000002")]),
                        pd.DataFrame([dict(ROW, policy_no="998", mobile="")])], ignore_index=True)
        self.assertEqual([g for g, *_ in w._group_by_number(df)], [[1, 0], [2], [3]])

    def test_one_clear_message_then_each_pdf_labelled(self):
        df = self.family(("RAVI KUMAR", "20-10-2026"), ("LAKSHMI DEVI", "25-10-2026"), ("ANIL KUMAR", "30-10-2026"))
        results = w._process_family(None, list(df.iterrows()))
        self.assertEqual([st for _, st, _ in results], ["Sent", "Sent", "Sent"])
        msg = self.sent[0]
        self.assertEqual(len(self.sent), 1, "the long message goes once")
        self.assertIn("3 POLICIES DUE FOR RENEWAL", msg)
        for name, policy in (("Ravi Kumar", "550"), ("Lakshmi Devi", "551"), ("Anil Kumar", "552")):
            self.assertIn(name, msg)
            self.assertIn(policy, msg)
        self.assertIn("*Hello*", msg, "different names: no single name to greet")
        self.assertIn("3 renewal notices attached", msg)
        self.assertIn("This PDF is 1️⃣", msg)
        self.assertNotIn("{", msg)
        self.assertLessEqual(len(msg), 1024, "fits a WhatsApp document caption")
        self.assertEqual(self.first_pdf, [df.loc[0, "pdf_path"]])
        self.assertEqual([p for p, _ in self.pdfs], [df.loc[1, "pdf_path"], df.loc[2, "pdf_path"]])
        self.assertIn("Renewal notice 2 of 3", self.pdfs[0][1])
        self.assertIn("Lakshmi Devi", self.pdfs[0][1])
        self.assertIn("551", self.pdfs[0][1])

    def test_one_person_base_and_top_up_are_told_apart_by_plan(self):
        df = self.family(("RAVI KUMAR", "20-10-2026"), ("RAVI KUMAR", "25-10-2026"))
        df.loc[0, "product_type"] = "FAMILY HEALTH OPTIMA"
        df.loc[1, "product_type"] = "SUPER SURPLUS"
        w._process_family(None, list(df.iterrows()))
        msg = self.sent[0]
        self.assertIn("*Ravi Kumar*, 2 of your health policies are due for renewal", msg)
        self.assertIn("*1️⃣ Family Health Optima*", msg)
        self.assertIn("*2️⃣ Super Surplus (top-up)*", msg)
        self.assertEqual(msg.count("Ravi Kumar"), 1, "the name isn't repeated on every policy")
        self.assertIn("*2️⃣ Super Surplus (top-up)*", self.pdfs[0][1])

    def test_shop_owner_number_on_many_policies_goes_in_even_parts(self):
        import pandas as pd
        for count, sizes in ((4, [4]), (5, [3, 2]), (9, [3, 3, 3]), (13, [4, 3, 3, 3])):
            df = pd.DataFrame([dict(ROW, name=f"WORKER {n}", policy_no=str(n), mobile="9000000001") for n in range(count)])
            groups = w._group_by_number(df)
            self.assertEqual([len(g) for g, *_ in groups], sizes, count)
            self.assertEqual([(p, ps, t) for _, p, ps, t in groups], [(n + 1, len(sizes), count) for n in range(len(sizes))])

    def test_part_message_says_how_many_in_all(self):
        df = self.family(("A", "20-10-2026"), ("B", "21-10-2026"), ("C", "22-10-2026"))
        w._process_family(None, list(df.iterrows()), part=1, parts=2, total=5)
        self.assertIn("5 health policies on this number", self.sent[0])
        self.assertIn("Part 1 of 2", self.sent[0])
        self.assertIn("5 POLICIES (PART 1 OF 2) DUE", self.sent[0])
        self.assertIn("3 renewal notices attached", self.sent[0])

    def test_very_long_names_and_plans_still_fit_a_caption(self):
        long = "VENKATA SATYANARAYANA SUBRAHMANYESWARA RAO CHOWDARY"
        df = self.family(*[(long + f" {n}", "20-10-2026") for n in range(4)])
        df["product_type"] = "STAR COMPREHENSIVE INSURANCE POLICY WITH OPTIONAL COVERS AND ADDONS"
        df["premium"] = "1,23,456"
        msg = w._family_message([r for _, r in df.iterrows()], 1, 3, 12)
        self.assertLessEqual(len(msg), 1024)
        self.assertIn("4️⃣", msg)

    def test_whole_number_not_on_whatsapp(self):
        w._send_whatsapp_message = lambda page, phone, msg, pdf: ("Not on WhatsApp", "")
        df = self.family(("A", "20-10-2026"), ("B", "25-10-2026"))
        self.assertEqual([st for _, st, _ in w._process_family(None, list(df.iterrows()))],
                         ["Not on WhatsApp", "Not on WhatsApp"])

    def test_advisor_own_number_is_never_messaged(self):
        self.assertEqual(w._cannot_send("+91 98765 43210", self.pdf)[0], "Advisor's own number")
        self.assertIsNone(w._cannot_send("9000000001", self.pdf))

    def test_number_formats_are_the_same_number(self):
        for raw in ("9000000001", "+91 90000 00001", "09000000001", "0091-9000000001", "91 9000000001"):
            self.assertEqual(w._normalise_phone(raw), "919000000001", raw)

    def test_grouped_policies_are_marked_exactly_sent_for_the_dashboard(self):
        import pandas as pd
        df = self.family(("A", "20-10-2026"), ("B", "25-10-2026"))
        for col in ("notice_sent", "send_status", "sent_at"):
            df[col] = ""
        pending = df.copy()
        for name in ("_connect_with_retry", "_wait_for_whatsapp_ready", "_preflight_check", "_self_check",
                     "_dismiss_popups", "_save", "_record_sent"):
            self.addCleanup(setattr, w, name, getattr(w, name))
        w._connect_with_retry = lambda p, url, max_attempts=3: (type("B", (), {"close": lambda s: None})(),
                                                                 type("P", (), {"goto": lambda *a, **k: None})())
        w._wait_for_whatsapp_ready = w._preflight_check = lambda *a, **k: True
        w._self_check = lambda page: None
        w._dismiss_popups = w._save = w._record_sent = lambda *a, **k: None
        self.addCleanup(setattr, w.time, "sleep", w.time.sleep)
        w.time.sleep = lambda s: None
        w._run_sender_session(df, pending)
        self.assertEqual(list(df["send_status"]), ["Sent", "Sent"])
        self.assertEqual(list(df["notice_sent"]), ["Yes", "Yes"])

    def test_no_reply_yes_line(self):
        df = self.family(("A", "20-10-2026"), ("B", "25-10-2026"))
        w._process_family(None, list(df.iterrows()))
        self.assertNotIn("Reply", self.sent[0])

    def test_nothing_more_goes_if_the_first_notice_fails(self):
        w._send_whatsapp_message = lambda page, phone, msg, pdf: ("Unconfirmed", "pending")
        df = self.family(("A", "20-10-2026"), ("B", "25-10-2026"))
        results = w._process_family(None, list(df.iterrows()))
        self.assertEqual([st for _, st, _ in results], ["Unconfirmed", "Failed"])
        self.assertEqual(self.pdfs, [])

    def test_a_policy_without_its_pdf_does_not_block_the_others(self):
        df = self.family(("A", "20-10-2026"), ("B", "25-10-2026"), ("C", "26-10-2026"))
        df.loc[1, "pdf_path"] = ""
        results = dict((idx, st) for idx, st, _ in w._process_family(None, list(df.iterrows())))
        self.assertEqual(results, {0: "Sent", 1: "PDF missing", 2: "Sent"})
        self.assertIn("2 POLICIES", self.sent[0])

    def test_reminder_is_one_text_for_all(self):
        w.IS_REMINDER = True
        df = self.family(("A", "20-10-2026"), ("B", "25-10-2026"))
        results = w._process_family(None, list(df.iterrows()))
        self.assertEqual([st for _, st, _ in results], ["Sent", "Sent"])
        self.assertEqual(self.first_pdf, [None])
        self.assertEqual(self.pdfs, [])
        self.assertIn("2 POLICIES pending renewal", self.sent[0])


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
