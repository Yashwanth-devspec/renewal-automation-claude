"""
Customer book rules that must never break — merging scrapes and the premium report:

    python3 -m unittest discover tests

Made-up customers and policy numbers only.
"""
import csv
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="sr_book_test_"))

import pandas as pd  # noqa: E402
import customers as book  # noqa: E402

IN_10_DAYS = (date.today() + timedelta(days=10)).strftime("%d-%m-%Y")
IN_40_DAYS = (date.today() + timedelta(days=40)).strftime("%d-%m-%Y")
SCRAPE_COLS = ["sl_no", "name", "expiry_date", "grace_expiry", "premium", "addon_premium", "cumulative_bonus",
               "mobile", "product_type", "sum_insured", "policy_no", "dob", "pdf_path", "notice_sent", "reminder_sent", "send_whatsapp"]
REPORT_COLS = ["product", "policy_number", "policy_category", "previous_policy_number", "proposer_name",
               "intermediary_code", "intermediary_name", "premium", "sum_insured", "policy_issue_date",
               "policy_from_date", "policy_to_date", "payment_type", "payment_term", "payment_mode",
               "endorsement_policy_no", "claims_paid", "endorsement_type", "endorsement_date"]


class CustomerBook(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="sr_book_")
        self.conn = book.connect(os.path.join(self.dir, "customers.db"))
        self.addCleanup(self.conn.close)

    def scrape(self, rows):
        path = os.path.join(self.dir, "scrape.csv")
        with open(path, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=SCRAPE_COLS)
            w.writeheader()
            for r in rows:
                w.writerow({c: r.get(c, "") for c in SCRAPE_COLS})
        return book.ingest_scrape(self.conn, path)

    def report(self, rows, ext=".xlsx"):
        path = os.path.join(self.dir, "report" + ext)
        df = pd.DataFrame([{c: r.get(c, "") for c in REPORT_COLS} for r in rows], columns=REPORT_COLS)
        df.to_excel(path, index=False) if ext == ".xlsx" else df.to_csv(path, index=False)
        return book.ingest_report(self.conn, path)

    # ── scrapes ──
    def test_family_on_one_number_is_one_card_with_both_names(self):
        self.scrape([{"name": "RAVI KUMAR .", "policy_no": "1111000000000001", "mobile": "9000000001",
                      "expiry_date": IN_10_DAYS, "premium": "14,775", "sum_insured": "500000", "dob": "01/02/1970"},
                     {"name": "LAKSHMI DEVI", "policy_no": "1111000000000002", "mobile": "+91 90000 00001",
                      "expiry_date": IN_40_DAYS, "premium": "9000"}])
        cards = book.customers(self.conn)
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]["mobile"], "9000000001")
        self.assertEqual(cards[0]["names"], ["Ravi Kumar", "Lakshmi Devi"])
        self.assertEqual(cards[0]["policies"], 2)
        self.assertEqual(cards[0]["next_status"]["key"], "due", "the sooner policy decides the card")

    def test_every_insured_member_is_kept_for_birthdays(self):
        self.scrape([{"name": "G N V RAVI KUMAR", "policy_no": "1111000000000009", "mobile": "9000000001",
                      "expiry_date": IN_10_DAYS, "dob": "27/05/1983"}])
        path = os.path.join(self.dir, "scrape_members.csv")
        rows = [("1", "Adult 1", "RAVI HISHAL", "SON", "25/04/2015"), ("2", "Adult 2", "LAKSHMI", "SPOUSE", "01/01/1990"),
                ("3", "Adult 3", "G N V RAVI KUMAR", "SELF", "27/05/1983")]
        with open(path, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["policy_no", "n", "label", "name", "relation", "dob"])
            w.writerows([("1111000000000009", *r) for r in rows])
        self.assertEqual(book.ingest_members(self.conn, path), 3)
        self.assertEqual(book.ingest_members(self.conn, path), 3, "a second scrape replaces, never duplicates")
        members = book.customer(self.conn, "9000000001")["policies"][0]["members"]
        self.assertEqual([(m["relation"], m["dob"]) for m in members],
                         [("SON", "2015-04-25"), ("SPOUSE", "1990-01-01"), ("SELF", "1983-05-27")])
        with open(path, "w", newline="") as f:   # next year the spouse is no longer on the policy
            w = csv.writer(f)
            w.writerow(["policy_no", "n", "label", "name", "relation", "dob"])
            w.writerow(["1111000000000009", "1", "Adult 1", "G N V RAVI KUMAR", "SELF", "27/05/1983"])
        book.ingest_members(self.conn, path)
        self.assertEqual(len(book.customer(self.conn, "9000000001")["policies"][0]["members"]), 1)

    def test_initials_without_spaces_keep_their_words(self):
        self.assertEqual(book.name_key("MRS.A.SRIVIDYA"), "A SRIVIDYA")
        self.assertEqual(book.name_key("MR. RAVI KUMAR ."), "RAVI KUMAR")
        self.assertEqual(book.name_key("V.KRISHNA MURTHY"), "V KRISHNA MURTHY")
        self.assertEqual(book.name_key("SRINIVAS"), "SRINIVAS", "a name that starts like 'SRI' stays whole")

    def test_summary_counts_this_week_and_lapsed(self):
        week = (date.today() + timedelta(days=3)).strftime("%d-%m-%Y")
        lapsed = (date.today() - timedelta(days=5)).strftime("%d-%m-%Y")
        self.scrape([{"name": "A", "policy_no": "1111000000000031", "mobile": "9000000001", "expiry_date": week},
                     {"name": "B", "policy_no": "1111000000000032", "mobile": "9000000002", "expiry_date": IN_40_DAYS},
                     {"name": "C", "policy_no": "1111000000000033", "mobile": "9000000003", "expiry_date": lapsed}])
        s = book.summary(self.conn)
        self.assertEqual((s["due_7_days"], s["due_30_days"], s["lapsed_30_days"]), (1, 1, 1))

    def test_scraping_again_updates_instead_of_duplicating(self):
        row = {"name": "RAVI KUMAR", "policy_no": "1111000000000001", "mobile": "9000000001", "premium": "14775"}
        self.assertEqual(self.scrape([row])["added"], 1)
        r = self.scrape([{**row, "premium": "15100"}])
        self.assertEqual((r["added"], r["updated"]), (0, 1))
        self.assertEqual(book.customer(self.conn, "9000000001")["policies"][0]["premium"], "15100")

    # ── premium report ──
    def test_renewal_links_and_carries_the_mobile_forward(self):
        self.scrape([{"name": "RAVI KUMAR", "policy_no": "1111000000000001", "mobile": "9000000001",
                      "expiry_date": IN_10_DAYS, "dob": "01/02/1970"}])
        r = self.report([{"product": "Family Health Optima", "policy_number": "2222000000000001",
                          "policy_category": "SAME BRANCH RENEWAL", "previous_policy_number": "1111000000000001",
                          "proposer_name": "RAVI KUMAR", "premium": "15100", "sum_insured": "500000",
                          "policy_issue_date": date.today().strftime("%d/%m/%Y"),
                          "policy_to_date": (date.today() + timedelta(days=375)).strftime("%d/%m/%Y")}])
        self.assertEqual(r["renewals_linked"], 1)
        self.assertEqual(r["mobiles_carried"], 1)
        c = book.customer(self.conn, "9000000001")
        self.assertEqual(len(c["policies"]), 1, "only the current term is listed")
        cur = c["policies"][0]
        self.assertEqual(cur["policy_no"], "2222000000000001")
        self.assertEqual(cur["dob"], "01/02/1970", "date of birth carried forward too")
        self.assertEqual(cur["status"]["key"], "active")
        self.assertEqual(cur["history"][0]["policy_no"], "1111000000000001")
        self.assertEqual(cur["history"][0]["status"]["key"], "renewed")
        self.assertEqual(book.summary(self.conn)["renewed_30_days"], 1)

    def test_endorsements_and_repeated_rows_are_not_extra_policies(self):
        base = {"product": "Assure Insurance-2021", "policy_number": "3333000000000001", "policy_category": "FRESH",
                "proposer_name": "NEW CUSTOMER", "sum_insured": "1000000", "policy_to_date": "06/10/2028"}
        r = self.report([{**base, "premium": "0"}, {**base, "premium": "26631"},
                         {**base, "premium": "0", "endorsement_policy_no": "E1", "endorsement_type": "Member addition",
                          "endorsement_date": "07/11/2026"}], ext=".csv")
        self.assertEqual((r["added"], r["endorsements"]), (1, 1))
        p = book.customer(self.conn, "policy:3333000000000001")["policies"][0]
        self.assertEqual(p["premium"], "26631", "the real premium, not the 0 of a repeated row")
        self.assertEqual(p["endorsements"][0]["type"], "Member addition")

    def test_fresh_policy_without_mobile_gets_its_own_card_until_a_number_is_set(self):
        self.report([{"policy_number": "3333000000000001", "policy_category": "FRESH", "proposer_name": "NEW CUSTOMER",
                      "premium": "26631", "policy_to_date": "06/10/2027"}])
        self.assertEqual(book.summary(self.conn)["no_mobile"], 1)
        self.assertEqual(book.customers(self.conn)[0]["key"], "policy:3333000000000001")
        book.set_mobile(self.conn, "3333000000000001", "90000 00009")
        self.assertEqual(book.customers(self.conn)[0]["mobile"], "9000000009")
        self.assertEqual(book.summary(self.conn)["no_mobile"], 0)
        with self.assertRaises(ValueError):
            book.set_mobile(self.conn, "3333000000000001", "12345")

    def test_uploading_the_same_report_twice_changes_nothing(self):
        rows = [{"policy_number": "4444000000000001", "proposer_name": "A", "premium": "100"},
                {"policy_number": "4444000000000002", "proposer_name": "B", "premium": "200"}]
        self.assertEqual(self.report(rows)["added"], 2)
        again = self.report(rows)
        self.assertEqual((again["added"], again["updated"]), (0, 2))
        self.assertEqual(book.summary(self.conn)["policies"], 2)

    def test_portal_number_beats_a_typed_one_but_not_the_reverse(self):
        self.report([{"policy_number": "5555000000000001", "proposer_name": "X"}])
        book.set_mobile(self.conn, "5555000000000001", "9000000002")
        self.scrape([{"name": "X", "policy_no": "5555000000000001", "mobile": "9000000003"}])
        self.assertEqual(book.customers(self.conn)[0]["mobile"], "9000000003", "the portal's registered number wins")

    def test_report_that_is_not_the_premium_report_is_refused(self):
        path = os.path.join(self.dir, "other.csv")
        pd.DataFrame([{"foo": 1}]).to_csv(path, index=False)
        with self.assertRaises(ValueError):
            book.ingest_report(self.conn, path)

    # ── safety flags and search ──
    def test_advisor_own_number_and_many_surnames_are_flagged(self):
        self.scrape([{"name": n, "policy_no": f"666600000000000{i}", "mobile": "9876543210"}
                     for i, n in enumerate(("RAVI KUMAR", "SITA RAO", "ABDUL KHAN"))])
        flags = book.customers(self.conn, advisor_phone="+91 98765 43210")[0]["flags"]
        self.assertEqual(len(flags), 2)

    def test_search_by_name_number_or_policy(self):
        self.scrape([{"name": "RAVI KUMAR", "policy_no": "7777000000000001", "mobile": "9000000001"},
                     {"name": "SITA RAO", "policy_no": "7777000000000002", "mobile": "9000000002"}])
        self.assertEqual([c["mobile"] for c in book.customers(self.conn, "sita")], ["9000000002"])
        self.assertEqual([c["mobile"] for c in book.customers(self.conn, "00001")], ["9000000001"])
        self.assertEqual([c["mobile"] for c in book.customers(self.conn, "7777000000000002")], ["9000000002"])

    def test_bot_lookup_returns_only_that_numbers_current_policies(self):
        self.scrape([{"name": "RAVI KUMAR", "policy_no": "8888000000000001", "mobile": "9000000001"},
                     {"name": "SITA RAO", "policy_no": "8888000000000002", "mobile": "9000000002"}])
        found = book.policies_for_mobile(self.conn, "919000000001")
        self.assertEqual([p["policy_no"] for p in found], ["8888000000000001"])

    def test_title_case(self):
        self.assertEqual(book.title_case("G RAMA KRISHNA REDDY"), "G Rama Krishna Reddy")
        self.assertEqual(book.title_case(""), "")

    def test_term_change_clears_stale_bonus_and_preserves_confirmed_zero(self):
        self.scrape([{"name": "RAVI KUMAR", "policy_no": "9999000000000001", "mobile": "9000000001",
                      "expiry_date": "20-12-2026", "cumulative_bonus": "50,000", "addon_premium": "1,200"}])
        # Renewed next-year scrape without new bonus/addon clears stale prior-term values
        self.scrape([{"name": "RAVI KUMAR", "policy_no": "9999000000000001", "mobile": "9000000001",
                      "expiry_date": "20-12-2027"}])
        row = self.conn.execute("SELECT cumulative_bonus, addon_premium FROM policies WHERE policy_no='9999000000000001'").fetchone()
        self.assertEqual(row["cumulative_bonus"], "")
        self.assertEqual(row["addon_premium"], "")

        # Confirmed zero bonus ("0") is preserved as "0", distinct from unknown ""
        self.scrape([{"name": "RAVI KUMAR", "policy_no": "9999000000000001", "mobile": "9000000001",
                      "expiry_date": "20-12-2027", "cumulative_bonus": "0"}])
        row2 = self.conn.execute("SELECT cumulative_bonus FROM policies WHERE policy_no='9999000000000001'").fetchone()
        self.assertEqual(row2["cumulative_bonus"], "0")


if __name__ == "__main__":
    unittest.main()
