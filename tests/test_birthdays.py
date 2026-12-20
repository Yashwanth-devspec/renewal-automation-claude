"""
Birthday wishes: who has a birthday, once a year, and varied captions (no browser needed):

    python3 -m unittest discover tests
"""
import csv
import os
import sys
import tempfile
import unittest
from datetime import date

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import birthday_card as card  # noqa: E402
import customers as book  # noqa: E402

TODAY = date(2026, 12, 14)
SIGN = ("N Shiva", "Star Health")


class Birthdays(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="sr_bday_")
        self.conn = book.connect(os.path.join(self.dir, "customers.db"))
        self.addCleanup(self.conn.close)

    def policy(self, pno, mobile, members, to_date="2027-03-01", proposer="RAVI KUMAR"):
        with self.conn:
            book._upsert(self.conn, pno, {"proposer_name": proposer, "to_date": to_date}, "scrape", mobile, "portal")
        path = os.path.join(self.dir, "m.csv")
        with open(path, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["policy_no", "n", "label", "name", "relation", "dob"])
            for n, (name, rel, dob) in enumerate(members, 1):
                w.writerow([pno, n, f"Adult {n}", name, rel, dob])
        book.ingest_members(self.conn, path)

    def test_todays_birthdays_grouped_by_number(self):
        self.policy("1111000000000001", "9000000001", [("RAVI KUMAR", "SELF", "14/12/1980"), ("ARJUN", "SON", "14/12/2012"),
                                         ("LAKSHMI", "SPOUSE", "02/03/1984")])
        self.policy("1111000000000002", "9000000002", [("ANIL", "SELF", "13/12/1970")])        # yesterday: belated
        self.policy("1111000000000003", "9000000003", [("OLD", "SELF", "10/12/1970")])         # too long ago
        groups = book.birthdays(self.conn, TODAY)
        self.assertEqual([(g["mobile"], g["days_ago"]) for g in groups], [("9000000001", 0), ("9000000002", 1)])
        self.assertEqual([p["name"] for p in groups[0]["people"]], ["Ravi Kumar", "Arjun"], "one card for both")
        self.assertEqual(groups[0]["people"][1]["age"], 14)

    def test_base_policy_and_top_up_wish_once(self):
        for pno in ("1111000000000004", "1111000000000005"):
            self.policy(pno, "9000000001", [("RAVI KUMAR", "SELF", "14/12/1980")])
        self.assertEqual(len(book.birthdays(self.conn, TODAY)[0]["people"]), 1)

    def test_someone_on_two_policies_is_wished_once_on_their_own_number(self):
        self.policy("1111000000000007", "9000000001", [("RAVI KUMAR", "SELF", "14/12/1960"),
                                                      ("ARJUN", "SON", "14/12/1992")])            # father's policy
        self.policy("1111000000000008", "9000000009", [("ARJUN", "SELF", "14/12/1992")])          # Arjun's own
        groups = book.birthdays(self.conn, TODAY)
        arjun = [g["mobile"] for g in groups for p in g["people"] if p["name"] == "Arjun"]
        self.assertEqual(arjun, ["9000000009"], "once, on his own number")

    def test_wished_once_a_year(self):
        self.policy("1111000000000001", "9000000001", [("RAVI KUMAR", "SELF", "14/12/1980")], to_date="2028-03-01")
        book.record_wish(self.conn, "RAVI KUMAR", "1980-12-14", "9000000001", 2026)
        g = book.birthdays(self.conn, TODAY)[0]
        self.assertTrue(g["wished"])
        self.assertFalse(book.birthdays(self.conn, date(2027, 12, 14))[0]["wished"], "next year it's due again")

    def test_new_years_eve_birthday_is_still_belated_on_new_years_day(self):
        self.policy("1111000000000010", "9000000001", [("EVE", "SELF", "31/12/1980")], to_date="2027-06-01")
        g = book.birthdays(self.conn, date(2027, 1, 1))
        self.assertEqual([(x["days_ago"], x["year"]) for x in g], [(1, 2026)])
        book.record_wish(self.conn, "EVE", "1980-12-31", "9000000001", 2026)
        self.assertTrue(book.birthdays(self.conn, date(2027, 1, 1))[0]["wished"])

    def test_29_february_is_wished_on_28_february(self):
        self.policy("1111000000000001", "9000000001", [("LEAP", "SELF", "29/02/1984")])
        self.assertEqual(len(book.birthdays(self.conn, date(2027, 2, 28))), 1)

    def test_long_lapsed_and_renewed_terms_are_left_out(self):
        self.policy("1111000000000006", "9000000001", [("GONE", "SELF", "14/12/1980")], to_date="2025-01-01")
        self.assertEqual(book.birthdays(self.conn, TODAY), [])


class Captions(unittest.TestCase):
    def test_policyholder_family_member_and_several(self):
        ravi = [{"name": "Ravi Kumar", "relation": "SELF", "dob": "1980-12-14"}]
        self.assertIn("Ravi Kumar", card.caption(ravi, 0, *SIGN))
        son = card.caption([{"name": "Arjun", "relation": "SON", "dob": "2012-12-14"}], 0, *SIGN)
        self.assertIn("Arjun", son)
        two = card.caption([{"name": "Lakshmi", "relation": "SPOUSE"}, {"name": "Arjun", "relation": "SON"}], 0, *SIGN)
        self.assertIn("Lakshmi and Arjun", two)
        self.assertIn("Belated", card.caption(ravi, 1, *SIGN) + card.caption(ravi, 2, *SIGN, year=2031))
        for text in (son, two):
            self.assertTrue(text.endswith("*N Shiva*"))
            self.assertNotIn("{", text)

    def test_same_person_gets_a_new_caption_some_year(self):
        ravi = [{"name": "Ravi Kumar", "relation": "SELF", "dob": "1980-12-14"}]
        caption = card.caption(ravi, 0, *SIGN, year=2026)
        self.assertIn("Ravi Kumar", caption)
        self.assertIn("*N Shiva*", caption)

    def test_nobody_shares_a_caption_on_the_same_day(self):
        used, seen = set(), []
        for n in range(6):
            name = f"Person {n}"
            text = card.caption([{"name": name, "relation": "SELF", "dob": "1980-01-01"}], 0, *SIGN, year=2026, used=used)
            self.assertIn(name, text)
            seen.append(text)
        self.assertEqual(len(set(seen)), 6, "six people today, six different personalised captions")

    def test_every_caption_fills_in(self):
        for kind, options in card.CAPTIONS.items():
            for text in options:
                filled = text.format(name="A", who="your son A", names="A and B")
                self.assertNotIn("{", filled, kind)
                self.assertNotIn("renew", filled.lower(), "no sales in a birthday wish")


class Card(unittest.TestCase):
    def test_designs_rotate_by_year_and_differ_on_one_day(self):
        ravi = [{"name": "Ravi Kumar", "dob": "1980-12-14"}]
        self.assertGreater(len({card.pick_design(ravi, y) for y in range(2026, 2034)}), 2)
        used = set()
        today = [card.pick_design([{"name": f"P{n}", "dob": "1980-01-01"}], 2026, used) for n in range(5)]
        self.assertEqual(sorted(today), sorted(card.ROTATION), "five people today, five different designs")
        self.assertTrue(set(card.ROTATION) <= set(card.DESIGNS) | set(card.THEMES))

    def test_every_design_makes_a_page_with_the_name(self):
        people = [{"name": "D'Souza & Sons <Test>", "relation": "SELF"}]
        for design in list(card.DESIGNS) + list(card.THEMES):
            page = card.card_html(people, 0, *SIGN, theme=design)
            self.assertIn("D&#x27;Souza &amp; Sons &lt;Test&gt;", page, design)
            self.assertNotIn("<Test>", page, "names are escaped")


if __name__ == "__main__":
    unittest.main()
