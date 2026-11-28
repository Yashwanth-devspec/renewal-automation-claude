"""
test_portfolio_endpoint.py — End-to-end check for /api/renewals/generate-portfolio.
"""
import csv
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="sr_portfolio_ep_"))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
if os.path.join(ROOT, "backend") not in sys.path:
    sys.path.insert(0, os.path.join(ROOT, "backend"))

import main  # noqa: E402


class TestPortfolioEndpoint(unittest.TestCase):
    def test_generate_portfolio_endpoint_renders_html_for_selected_rows(self):
        ws = main.get_workspace("portfolio_ep_test")
        os.makedirs(ws.dir, exist_ok=True)
        with open(ws.csv, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(
                f,
                fieldnames=["name", "policy_no", "expiry_date", "mobile", "premium", "product_type", "sum_insured"],
            )
            writer.writeheader()
            writer.writerow({
                "name": "ARJUN SHARMA",
                "policy_no": "1126112500001001",
                "expiry_date": "16-11-2026",
                "mobile": "9876543210",
                "premium": "24,500",
                "product_type": "ASSURE INSURANCE",
                "sum_insured": "1000000",
            })
            writer.writerow({
                "name": "ARJUN SHARMA",
                "policy_no": "1126112500001002",
                "expiry_date": "16-11-2026",
                "mobile": "9876543210",
                "premium": "3,420",
                "product_type": "ACCIDENT CARE",
                "sum_insured": "1500000",
            })

        req = main.GeneratePortfolioRequest(
            policy_nos=["1126112500001001", "1126112500001002"],
            title="workers health and PA NOV 2026",
        )
        resp = main.generate_portfolio_endpoint(req, ws)
        self.assertEqual(resp.status_code, 200)
        body = resp.body.decode("utf-8")
        self.assertIn("workers health and PA NOV 2026", body)
        self.assertIn("1126112500001001", body)
        self.assertIn("1126112500001002", body)
        self.assertIn("attachment; filename=\"Portfolio_workers_health_and_PA_NOV_2026_", resp.headers["Content-Disposition"])


if __name__ == "__main__":
    unittest.main()
