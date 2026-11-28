"""
test_scraper_multicard.py — Regression tests for multi-policy / duplicate-name card scraping.

Ensures customers holding multiple policies (identical name, mobile, DOB, expiry date)
never get skipped, merged, or overwritten across cards, and customer names like SUMAN /
SUMATHI are never filtered out by card header heuristics.
"""
import os
import tempfile
import unittest
from unittest.mock import patch

import pandas as pd

import phase1_scraper as scraper


def _find_chrome() -> str:
    candidates = [
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
    ]
    for path in candidates:
        if os.path.exists(path):
            return path
    return ""


DUPLICATE_CUSTOMER_DOM = """
<div id="scroller" style="height: 280px; overflow-y: auto;">
  <div class="list-wrap">
    <div class="card">
      <div>ARJUN SHARMA .</div>
      <div>ASSURE INSURANCE</div>
      <div><p>Policy Number</p><p>1126112500001001</p></div>
      <div><p>Expiry Date</p><p>16-11-2026</p></div>
      <div><p>Sum Insured</p><p>10 Lakh</p></div>
      <div><p>Total Premium</p><p>&#8377;24,500</p></div>
    </div>
    <div class="card">
      <div>ARJUN SHARMA .</div>
      <div>ACCIDENT CARE</div>
      <div><p>Policy Number</p><p>1126112500001002</p></div>
      <div><p>Expiry Date</p><p>16-11-2026</p></div>
      <div><p>Sum Insured</p><p>15 Lakh</p></div>
      <div><p>Renewal Premium</p><p>&#8377;3,420</p></div>
    </div>
    <div class="card">
      <div>SUMATHI DEVI</div>
      <div>SUPER SURPLUS</div>
      <div><p>Policy Number</p><p>P/141115/01/2026/009876</p></div>
      <div><p>Expiry Date</p><p>29-11-2026</p></div>
      <div><p>Sum Insured</p><p>25 Lakh</p></div>
      <div><p>Total Premium</p><p>&#8377;8,910.00</p></div>
    </div>
  </div>
</div>
"""


@unittest.skipUnless(_find_chrome(), "no Chrome/Chromium installed")
class TestMultiCardDOM(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch(executable_path=_find_chrome(), headless=True)
        cls.page = cls.browser.new_page()
        cls.page.set_content(DUPLICATE_CUSTOMER_DOM)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()

    def test_same_customer_multiple_cards_all_visible(self):
        policies = scraper._get_visible_policy_numbers(self.page)
        self.assertEqual(
            policies,
            ["1126112500001001", "1126112500001002", "P/141115/01/2026/009876"],
        )

    def test_same_customer_cards_extract_independently(self):
        c1 = scraper._extract_single_card(self.page, "1126112500001001")
        c2 = scraper._extract_single_card(self.page, "1126112500001002")

        self.assertIsNotNone(c1)
        self.assertIsNotNone(c2)
        self.assertEqual(c1["name"], "ARJUN SHARMA .")
        self.assertEqual(c2["name"], "ARJUN SHARMA .")
        self.assertEqual(c1["product_type"], "ASSURE INSURANCE")
        self.assertEqual(c2["product_type"], "ACCIDENT CARE")
        self.assertEqual(c1["premium"], "24,500")
        self.assertEqual(c2["premium"], "3,420")

    def test_sum_prefix_customer_name_not_filtered(self):
        c3 = scraper._extract_single_card(self.page, "P/141115/01/2026/009876")
        self.assertIsNotNone(c3)
        self.assertEqual(c3["name"], "SUMATHI DEVI")
        self.assertEqual(c3["product_type"], "SUPER SURPLUS")
        self.assertEqual(c3["premium"], "8,910")

    def test_scroll_cards_down_moves_container_incrementally(self):
        before = self.page.evaluate("() => document.getElementById('scroller').scrollTop")
        moved = scraper._scroll_cards_down(self.page, step_px=120)
        after = self.page.evaluate("() => document.getElementById('scroller').scrollTop")
        self.assertTrue(moved)
        self.assertGreater(after, before)


class TestMultiPolicyPersistenceAndPDFGuard(unittest.TestCase):
    def test_upsert_row_keeps_multiple_policies_for_same_customer(self):
        df = pd.DataFrame(columns=scraper.COLUMNS)
        base = {
            "name": "ARJUN SHARMA",
            "mobile": "9876543210",
            "dob": "15/08/1980",
            "expiry_date": "16-11-2026",
            "notice_sent": "No",
            "send_whatsapp": "Yes",
        }
        df = scraper.upsert_row(df, {**base, "policy_no": "1126112500001001", "product_type": "ASSURE", "premium": "24,500"})
        df = scraper.upsert_row(df, {**base, "policy_no": "1126112500001002", "product_type": "ACCIDENT CARE", "premium": "3,420"})
        self.assertEqual(len(df), 2)
        self.assertEqual(list(df["policy_no"]), ["1126112500001001", "1126112500001002"])

    def test_mismatched_pdf_does_not_overwrite_card_policy_no(self):
        customer = {
            "name": "ARJUN SHARMA",
            "policy_no": "1126112500001002",
            "premium": "3,420",
            "product_type": "ACCIDENT CARE",
            "dob": "",
        }
        wrong_gt = {
            "policy_no": "1126112500001001",
            "premium": "24,500",
            "product_type": "ASSURE",
            "dob": "15/08/1980",
        }
        with self.assertRaises(ValueError):
            scraper._apply_verified_pdf_ground_truth(customer, wrong_gt, "1126112500001002")
        self.assertEqual(customer["policy_no"], "1126112500001002")
        self.assertEqual(customer["premium"], "3,420")

    def test_matching_pdf_updates_ground_truth(self):
        customer = {
            "name": "ARJUN SHARMA",
            "policy_no": "1126112500001002",
            "premium": "3,400",
            "product_type": "ACCIDENT CARE",
            "dob": "",
        }
        good_gt = {
            "policy_no": "1126112500001002",
            "premium": "3,420",
            "product_type": "Star Health Accident Care",
            "dob": "15/08/1980",
        }
        scraper._apply_verified_pdf_ground_truth(customer, good_gt, "1126112500001002", log_premium=True)
        self.assertEqual(customer["policy_no"], "1126112500001002")
        self.assertEqual(customer["premium"], "3,420")
        self.assertEqual(customer["dob"], "15/08/1980")

    def test_extract_pdf_ground_truth_preserves_slash_policy_no(self):
        fake_page = unittest.mock.MagicMock()
        fake_page.extract_text.return_value = "Policy No : P/141115/01/2026/009876\nTotal 8,910 Applicable Tax"
        fake_reader = unittest.mock.MagicMock(pages=[fake_page])
        with tempfile.NamedTemporaryFile(suffix=".pdf") as tmp:
            with patch("pypdf.PdfReader", return_value=fake_reader):
                gt = scraper._extract_pdf_ground_truth(tmp.name)
        self.assertEqual(gt["policy_no"], "P/141115/01/2026/009876")
        self.assertEqual(gt["premium"], "8,910")


if __name__ == "__main__":
    unittest.main()
