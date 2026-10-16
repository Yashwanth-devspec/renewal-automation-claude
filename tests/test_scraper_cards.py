"""
The scraper's card reading, run in a real browser against mock Star Health cards
(made-up customers). Catches a broken card reader without the live portal:

    python3 -m unittest discover tests

Skipped when no Chrome/Chromium is installed.
"""
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="sr_cards_test_"))

import browser  # noqa: E402
import phase1_scraper as scraper  # noqa: E402

CARDS = """
<div class="card"><div>RAVI KUMAR .</div><div>FAMILY HEALTH OPTIMA</div>
  <div><p>Policy Number</p><p>1234112501049120</p></div>
  <div><p>Expiry Date</p><p>20-10-2026</p></div>
  <div><p>Sum Insured</p><p>5 Lakh</p></div>
  <div><p>Total Premium</p><p>&#8377;14,775.00</p></div></div>
<div class="card"><div>D'SOUZA ANITA</div><div>STAR COMPREHENSIVE</div>
  <div><p>Policy Number</p><p>9876112501000002</p></div>
  <div><p>Expiry Date</p><p>21-10-2026</p></div>
  <div><p>Grace Expiry</p><p>20-11-2026</p></div>
  <div><p>Sum Insured</p><p>10,00,000</p></div>
  <div><p>Total Premium</p><p>&#8377;30,276</p></div></div>
"""


def chrome_path():
    try:
        return browser.find_chrome()
    except Exception:
        return ""


@unittest.skipUnless(chrome_path(), "no Chrome/Chromium installed")
class CardReading(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch(executable_path=chrome_path(), headless=True)
        cls.page = cls.browser.new_page()
        cls.page.set_content(CARDS)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()

    def test_every_card_on_screen_is_found(self):
        self.assertEqual(scraper._get_visible_policy_numbers(self.page), ["1234112501049120", "9876112501000002"])

    def test_card_fields_are_read(self):
        card = scraper._extract_single_card(self.page, "1234112501049120")
        self.assertEqual(card["name"], "RAVI KUMAR", "trailing ' .' dropped")
        self.assertEqual(card["product_type"], "FAMILY HEALTH OPTIMA")
        self.assertEqual(card["expiry_date"], "20-10-2026")
        self.assertEqual(card["premium"], "14,775", "no ₹ and no paise")
        self.assertEqual(card["sum_insured"], 500000, "'5 Lakh' as a number")

    def test_grace_date_and_apostrophe_name(self):
        card = scraper._extract_single_card(self.page, "9876112501000002")
        self.assertEqual(card["name"], "D'SOUZA ANITA")
        self.assertEqual(card["grace_expiry"], "20-11-2026")
        self.assertEqual(card["sum_insured"], 1000000)


if __name__ == "__main__":
    unittest.main()
