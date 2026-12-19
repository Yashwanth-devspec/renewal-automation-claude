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

# The View Insured Details panel as the portal shows it: label above value, two columns,
# Adult 1 is NOT the proposer here (SELF is the 4th), empty Height/Weight/Occupation.
def _member(n, first, relation, dob):
    cell = lambda label, value: f"<div><p>{label}</p><p>{value}</p></div>"
    return (f"<div class='member'><h6>Adult {n}</h6><div class='grid'>"
            + cell("Title", "-") + cell("First Name", first) + cell("Middle Name", "-") + cell("Last Name", "-")
            + cell("Relation With Proposer", relation) + cell("Date Of Birth", dob)
            + "<div><p>Height</p><p></p></div><div><p>Weight</p><p></p></div><div><p>Occupation</p></div>"
            + "</div></div>")


PANEL = ("<div class='card'><div>SOMEONE ELSE</div><div><p>Policy Number</p><p>5555</p></div></div>"
         "<div class='ant-drawer' style='position:fixed;right:0;top:0;width:400px;height:300px;overflow:auto'>"
         "<h5>MEMBERS</h5>"
         + _member(1, "RAVI HISHAL", "SON", "2015-04-25") + _member(2, "RAVI DEVARSH", "SON", "2020-07-02")
         + _member(3, "LAKSHMI PRAVALLIKA", "SPOUSE", "1990-01-01") + _member(4, "G N V RAVI KUMAR", "SELF", "1983-05-27")
         + "</div>")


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

    def test_duplicate_customer_multiple_policies_and_sum_prefix_name(self):
        dom = """
        <div id="scroller" style="height: 260px; overflow-y: auto;">
          <div class="list-wrap">
            <div class="card"><div>ARJUN SHARMA .</div><div>ASSURE INSURANCE</div>
              <div><p>Policy Number</p><p>1126112500001001</p></div>
              <div><p>Expiry Date</p><p>16-11-2026</p></div>
              <div><p>Sum Insured</p><p>10 Lakh</p></div>
              <div><p>Total Premium</p><p>&#8377;24,500</p></div></div>
            <div class="card"><div>ARJUN SHARMA .</div><div>ACCIDENT CARE</div>
              <div><p>Policy Number</p><p>1126112500001002</p></div>
              <div><p>Expiry Date</p><p>16-11-2026</p></div>
              <div><p>Sum Insured</p><p>15 Lakh</p></div>
              <div><p>Renewal Premium</p><p>&#8377;3,420</p></div></div>
            <div class="card"><div>SUMATHI DEVI</div><div>SUPER SURPLUS</div>
              <div><p>Policy Number</p><p>P/141115/01/2026/009876</p></div>
              <div><p>Expiry Date</p><p>29-11-2026</p></div>
              <div><p>Sum Insured</p><p>25 Lakh</p></div>
              <div><p>Total Premium</p><p>&#8377;8,910</p></div></div>
          </div>
        </div>
        """
        page = self.browser.new_page()
        page.set_content(dom)
        try:
            self.assertEqual(
                scraper._get_visible_policy_numbers(page),
                ["1126112500001001", "1126112500001002", "P/141115/01/2026/009876"],
            )
            c1 = scraper._extract_single_card(page, "1126112500001001")
            c2 = scraper._extract_single_card(page, "1126112500001002")
            c3 = scraper._extract_single_card(page, "P/141115/01/2026/009876")
            self.assertEqual((c1["name"], c1["product_type"], c1["premium"]), ("ARJUN SHARMA", "ASSURE INSURANCE", "24,500"))
            self.assertEqual((c2["name"], c2["product_type"], c2["premium"]), ("ARJUN SHARMA", "ACCIDENT CARE", "3,420"))
            self.assertEqual((c3["name"], c3["product_type"], c3["premium"]), ("SUMATHI DEVI", "SUPER SURPLUS", "8,910"))
            self.assertTrue(scraper._scroll_cards_down(page, step_px=120))
        finally:
            page.close()

    def test_mismatched_pdf_ground_truth_rejected(self):
        customer = {"name": "ARJUN SHARMA", "policy_no": "1126112500001002", "premium": "3,420", "product_type": "ACCIDENT CARE", "dob": ""}
        wrong_gt = {"policy_no": "1126112500001001", "premium": "24,500", "product_type": "ASSURE", "dob": "15/08/1980"}
        with self.assertRaises(ValueError):
            scraper._apply_verified_pdf_ground_truth(customer, wrong_gt, "1126112500001002")
        self.assertEqual(customer["policy_no"], "1126112500001002")

    def test_split_renewal_same_policy_no_both_cards_extracted_and_formatted(self):
        dom = """
        <div>
          <div class="card">
            <div>BALEGAR SANNAMARESHAPPA</div><div>FAMILY HEALTH OPTIMA</div>
            <div><span>Full Payment</span><span>Split Renewal</span><span>Payment Pending</span></div>
            <div><p>Policy Number</p><p>3930112006000336</p></div>
            <div><p>Expiry Date</p><p>14-12-2026</p></div>
            <div><p>Sum Insured</p><p>10 Lakh</p></div>
            <div><p>Total Premium</p><p>&#8377;8,843</p></div>
          </div>
          <div class="card">
            <div>BALEGAR SANNAMARESHAPPA</div><div>FAMILY HEALTH OPTIMA</div>
            <div><span>Full Payment</span><span>Payment Pending</span></div>
            <div><p>Policy Number</p><p>3930112006000336</p></div>
            <div><p>Expiry Date</p><p>14-12-2026</p></div>
            <div><p>Sum Insured</p><p>10 Lakh</p></div>
            <div><p>Total Premium</p><p>&#8377;48,921</p></div>
          </div>
        </div>
        """
        page = self.browser.new_page()
        page.set_content(dom)
        try:
            keys = scraper._get_visible_policy_numbers(page)
            self.assertEqual(keys, ["3930112006000336_split", "3930112006000336"])
            c_split = scraper._extract_single_card(page, "3930112006000336_split")
            c_parent = scraper._extract_single_card(page, "3930112006000336")
            self.assertEqual(c_split["premium"], "8,843")
            self.assertEqual(c_parent["premium"], "48,921")
            self.assertEqual(c_split["policy_no"], "3930112006000336_split")
            self.assertEqual(c_parent["policy_no"], "3930112006000336")
        finally:
            page.close()

        import phase2_whatsapp as wa
        msg_single = wa._fill("Dear {name}, Policy {policy_no} due {expiry_date}, Premium Rs {premium}.", {
            "name": "BALEGAR SANNAMARESHAPPA",
            "policy_no": "3930112006000336_split",
            "expiry_date": "14-12-2026",
            "premium": "8,843",
            "product_type": "FAMILY HEALTH OPTIMA",
            "sum_insured": "10,00,000",
        })
        self.assertIn("3930112006000336", msg_single)
        self.assertNotIn("_split", msg_single)
        self.assertNotIn("split", msg_single.lower())

        msg_combined = wa._family_message([
            {"name": "BALEGAR SANNAMARESHAPPA", "policy_no": "3930112006000336_split", "expiry_date": "14-12-2026", "premium": "8,843", "product_type": "FAMILY HEALTH OPTIMA"},
            {"name": "BALEGAR SANNAMARESHAPPA", "policy_no": "3930112006000336", "expiry_date": "14-12-2026", "premium": "48,921", "product_type": "FAMILY HEALTH OPTIMA"},
        ])
        self.assertIn("3930112006000336", msg_combined)
        self.assertNotIn("_split", msg_combined)
        self.assertNotIn("split", msg_combined.lower())

        import customers
        self.assertEqual(customers.policy_number("3930112006000336_split"), "3930112006000336_split")


    def test_insured_members_panel_is_read_and_self_is_found_anywhere(self):
        page = self.browser.new_page()
        page.set_content(PANEL)
        text = page.evaluate(scraper._MEMBERS_TEXT_JS, scraper.MEMBERS_RELATION_LABEL)
        page.close()
        self.assertNotIn("SOMEONE ELSE", text, "only the panel, not the cards behind it")
        members = scraper.parse_members(text)
        self.assertEqual([(m["label"], m["relation"], m["dob"]) for m in members],
                         [("Adult 1", "SON", "25/04/2015"), ("Adult 2", "SON", "02/07/2020"),
                          ("Adult 3", "SPOUSE", "01/01/1990"), ("Adult 4", "SELF", "27/05/1983")])
        self.assertEqual(members[3]["name"], "G N V RAVI KUMAR")
        self.assertEqual(scraper.self_dob(members), "27/05/1983", "the SELF member's DOB, not Adult 1's")


    def test_whatsapp_tooltip_pinned_to_the_screen_is_closed(self):
        from sites import WHATSAPP_DISMISS_POPUP_JS
        page = self.browser.new_page()
        page.set_content("<div id='main'><button aria-label='Attach'>+</button></div>"
                         "<div role='dialog' data-testid='voip-calling-nux-tooltip' style='position:fixed;top:72px;left:80px'>"
                         "<span>Now you can make voice and video calls on WhatsApp Web.</span>"
                         "<button role='button' aria-label='Close' onclick='this.parentNode.remove()'><svg width=10 height=10></svg></button>"
                         "</div>")
        self.assertEqual(page.evaluate(WHATSAPP_DISMISS_POPUP_JS), "Close")
        self.assertEqual(page.locator("[role=dialog]").count(), 0)
        page.close()

    def test_infinite_scroll_resume_past_seen_batches(self):
        from unittest.mock import patch
        import pandas as pd

        page = self.browser.new_page()
        page.set_viewport_size({"width": 1200, "height": 760})
        page.set_content("""
        <div class="app-content" style="height: 600px; overflow-y: auto;">
          <div class="infinite-scroll-container" id="list"></div>
        </div>
        <script>
          const list = document.getElementById('list');
          const sc = document.querySelector('.app-content');
          let nextIdx = 0;
          function appendBatch(n) {
            for (let i = 0; i < n; i++) {
              nextIdx += 1;
              const pno = '70000000000000' + String(nextIdx).padStart(2, '0');
              const d = document.createElement('div');
              d.className = 'card';
              d.style.cssText = 'height: 310px; border: 1px solid #ccc; margin-bottom: 10px;';
              d.innerHTML = `<div>CUSTOMER ${nextIdx}</div><div>ASSURE INSURANCE</div>` +
                `<div><p>Policy Number</p><p>${pno}</p></div>` +
                `<div><p>Expiry Date</p><p>15-12-2026</p></div>` +
                `<div><p>Sum Insured</p><p>5,00,000</p></div>` +
                `<div><p>Total Premium</p><p>&#8377;10,000</p></div>`;
              list.appendChild(d);
            }
          }
          appendBatch(10);
          sc.addEventListener('scroll', () => {
            if (sc.scrollTop + sc.clientHeight >= sc.scrollHeight - 50) {
              if (nextIdx === 10) appendBatch(9);
              else if (nextIdx === 19) appendBatch(6);
            }
          });
        </script>
        """)
        pre_seen = {f"70000000000000{i:02d}" for i in range(1, 16)}
        df = pd.DataFrame(columns=scraper.COLUMNS)
        with patch.dict(os.environ, PORTAL_RUN_AT="2026-12-19T00:00:00.000Z"), patch.object(scraper, "SKIP_DOWNLOAD", True), \
             patch.object(scraper, "SKIP_DOB", True), \
             patch.object(scraper, "_get_mobile_number", return_value="9876543210"), \
             patch.object(scraper, "save_csv"):
            out = scraper._process_all_cards(page, None, df, seen_ids=pre_seen)
        self.assertEqual(len(out), 10)
        self.assertEqual(set(out["portal_run_at"]), {"2026-12-19T00:00:00.000Z"})
        self.assertTrue(all(stamp.endswith("Z") for stamp in out["portal_seen_at"]))
        self.assertEqual(out["policy_no"].tolist(), [f"70000000000000{i:02d}" for i in range(16, 26)])
        page.close()

class MembersText(unittest.TestCase):
    """The panel's text without a browser — the shapes the portal may use."""
    def test_empty_values_do_not_steal_the_next_label(self):
        text = ("MEMBERS\nAdult 1\nTitle\n-\nFirst Name\nASHA\nMiddle Name\n-\nLast Name\nRAO\n"
                "Relation With Proposer\nSELF\nDate Of Birth\n1970-02-01\nHeight\nWeight\nOccupation\n"
                "Child 1\nFirst Name\nARJUN\nRelation With Proposer\nSON\nDate Of Birth\n2012-12-14\nHeight\n")
        members = scraper.parse_members(text)
        self.assertEqual([(m["label"], m["name"], m["relation"], m["dob"]) for m in members],
                         [("Adult 1", "ASHA RAO", "SELF", "01/02/1970"), ("Child 1", "ARJUN", "SON", "14/12/2012")])

    def test_proposer_not_insured_gives_no_dob(self):
        members = scraper.parse_members("Adult 1\nFirst Name\nFATHER\nRelation With Proposer\nFATHER\n"
                                        "Date Of Birth\n1950-01-01\nAdult 2\nFirst Name\nMOTHER\n"
                                        "Relation With Proposer\nMOTHER\nDate Of Birth\n1955-03-03\n")
        self.assertEqual(len(members), 2)
        self.assertEqual(scraper.self_dob(members), "", "the son pays but isn't insured: no DOB rather than a wrong one")

    def test_nothing_readable_gives_no_members(self):
        self.assertEqual(scraper.parse_members(""), [])
        self.assertEqual(scraper.parse_members("Loading..."), [])


if __name__ == "__main__":
    unittest.main()
