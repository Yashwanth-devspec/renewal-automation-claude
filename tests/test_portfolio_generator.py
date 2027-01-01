"""
test_portfolio_generator.py — Unit tests for the portfolio HTML generator.
"""
import unittest
from portfolio_generator import generate_portfolio_html, _fmt_currency, _parse_premium, _parse_sum, _initials, _get_plan_meta

class TestPortfolioGenerator(unittest.TestCase):

    def test_plan_meta(self):
        self.assertEqual(_get_plan_meta("SUPER SURPLUS")["color"], "purple")
        self.assertEqual(_get_plan_meta("SS")["color"], "purple")
        self.assertEqual(_get_plan_meta("FAMILY HEALTH OPTIMA")["color"], "indigo")
        self.assertEqual(_get_plan_meta("COMP")["color"], "indigo")
        self.assertEqual(_get_plan_meta("ASSURE INSURANCE")["full_name"], "Star Health Assure Insurance")

    def test_currency_formatting(self):
        self.assertEqual(_fmt_currency("1000"), "1,000")
        self.assertEqual(_fmt_currency("100000"), "1,00,000")
        self.assertEqual(_fmt_currency("18000000"), "1,80,00,000")
        self.assertEqual(_fmt_currency("44,432"), "44,432")

    def test_parsers(self):
        self.assertEqual(_parse_premium("₹44,432"), 44432)
        self.assertEqual(_parse_premium("7,560"), 7560)
        self.assertEqual(_parse_sum("10,00,000"), 1000000)
        self.assertEqual(_parse_sum(""), 0)

    def test_initials(self):
        self.assertEqual(_initials("Krishna Pilli"), "KP")
        self.assertEqual(_initials("MR. P. VENKATA RAO"), "PR")
        self.assertEqual(_initials("MS. P. SUNITHA"), "PS")
        self.assertEqual(_initials("P. ANANTA LAXMI"), "PL")

    def test_generate_portfolio_html_structure(self):
        rows = [
            {"name": "Krishna Pilli", "policy_no": "5955111808052980", "expiry_date": "08-11-2026", "mobile": "9876543210", "premium": "44,432", "sum_insured": "10,00,000", "product_type": "COMP", "dob": "01-08-1977"},
            {"name": "Krishna Pilli", "policy_no": "8985111808056000", "expiry_date": "08-11-2026", "mobile": "9876543210", "premium": "7,560", "sum_insured": "25,00,000", "product_type": "SS", "dob": "01-08-1977"},
        ]
        html = generate_portfolio_html(rows, "Pilli Family")
        self.assertIn("Pilli Family", html)
        self.assertIn("Krishna Pilli", html)
        self.assertIn("5955111808052980", html)
        self.assertIn("8985111808056000", html)
        self.assertIn("Star Comprehensive Health Insurance", html)
        self.assertIn("Super Surplus Insurance (Top-Up)", html)
        self.assertIn("Total Premium Due", html)
        self.assertIn("51,992", html)
        self.assertIn("Confirm Renewal on WhatsApp", html)
        self.assertIn("Active · Protected", html)
        self.assertIn("Licensed Insurance Advisory", html)
        self.assertIn("LIC Life &amp; Wealth Plans", html)
        self.assertIn("Vehicle &amp; Motor Insurance", html)
        self.assertNotIn("quick-renew", html)
        self.assertNotIn("Pay Online — Star Health Portal", html)
        # Verify no emojis
        for emoji in ["📋", "🚀", "💬", "📞", "🏥", "🧾", "🛡️"]:
            self.assertNotIn(emoji, html)

    def test_member_grouping_merges_same_mobile_honorific_and_separates_different_mobiles(self):
        rows = [
            {"name": "ALIPASHA", "policy_no": "9417162204085960", "expiry_date": "28-11-2026", "mobile": "9876543210", "premium": "700", "sum_insured": "10,00,000", "product_type": "ACCIDENT CARE", "dob": ""},
            {"name": "MR.ALIPASHA", "policy_no": "8122112105049411", "expiry_date": "29-11-2026", "mobile": "9876543210", "premium": "8,113", "sum_insured": "5,00,000", "product_type": "ASSURE INSURANCE", "dob": ""},
            {"name": "SURESH", "policy_no": "1260112105079499", "expiry_date": "29-11-2026", "mobile": "9999999999", "premium": "10,126", "sum_insured": "5,00,000", "product_type": "ASSURE INSURANCE", "dob": ""},
            {"name": "SURESH", "policy_no": "8851112402023379", "expiry_date": "29-11-2026", "mobile": "5551234567", "premium": "8,113", "sum_insured": "5,00,000", "product_type": "ASSURE INSURANCE", "dob": ""},
        ]
        html = generate_portfolio_html(rows, "workers health and PA NOV 2026")
        self.assertIn("3 Proposers", html)
        self.assertIn("Due 28-Nov – 29-Nov-2026", html)
        self.assertIn("+91 9999999999", html)
        self.assertIn("+91 5551234567", html)
        self.assertIn("Personal Accident Cover", html)
        self.assertIn("Sum Assured", html)
        self.assertNotIn("18% GST", html)
        self.assertNotIn("Sum Insured", html)

    def test_renewed_portfolio_shows_new_validity_members_scheme_16k_and_doc_links(self):
        rows = [
            {
                "name": "RAVI KUMAR",
                "policy_no": "2831000000000001",
                "prev_policy_no": "1128000000000001",
                "from_date": "16-12-2026",
                "to_date": "15-12-2027",
                "expiry_date": "15-12-2026",
                "mobile": "9876543210",
                "premium": "32,262",
                "sum_insured": "20,00,000",
                "cumulative_bonus": "5,00,000",
                "product_type": "STAR HEALTH ASSURE INSURANCE POLICY",
                "scheme": "2A+2C",
                "zone": "ZONE D",
                "inception_date": "15-Dec-2014",
                "policy_year": "Twelveth Year",
                "nominee": "Lakshmi (Spouse · 100%)",
                "members": [
                    {"name": "Ravi Kumar", "relation": "Self", "age": "44", "id_card": "3946785-1"},
                    {"name": "Lakshmi", "relation": "Spouse", "age": "39", "id_card": "3946785-2"},
                    {"name": "Bhaavani", "relation": "Daughter", "age": "16", "id_card": "3946785-3"},
                    {"name": "Tanush", "relation": "Son", "age": "13", "id_card": "3946785-4"},
                ],
                "has_schedule_pdf": True,
                "sec80d_page": 5,
            }
        ]
        html = generate_portfolio_html(rows, "Ravi Kumar", portfolio_mode="renewed")
        self.assertIn("15-Dec-2027", html)
        self.assertIn("16-12-2026 → 15-12-2027", html)
        self.assertIn("4 Members", html)
        self.assertIn("2A+2C", html)
        self.assertIn("16,000+", html)
        self.assertNotIn("14,000+", html)
        self.assertNotIn("Policy Bond (Attached)", html)
        self.assertNotIn("Sec 80D Certificate", html)
        self.assertNotIn("Renewed From:", html)
        self.assertNotIn("ZONE D", html)
        self.assertNotIn("3946785-4", html)
        self.assertIn("Lakshmi (Spouse · 100%)", html)

if __name__ == "__main__":
    unittest.main()
