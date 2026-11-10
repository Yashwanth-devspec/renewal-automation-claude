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
        self.assertNotIn("quick-renew", html)
        self.assertNotIn("Pay Online — Star Health Portal", html)
        # Verify no emojis
        for emoji in ["📋", "🚀", "💬", "📞", "🏥", "🧾", "🛡️"]:
            self.assertNotIn(emoji, html)

if __name__ == "__main__":
    unittest.main()
