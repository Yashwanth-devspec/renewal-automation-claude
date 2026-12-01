"""
test_portfolio_endpoint.py — End-to-end checks for Monthly Renewals, PDF viewer, and VIP Portfolio.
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

import customers  # noqa: E402
import main  # noqa: E402


class TestPortfolioAndMonthlyRenewals(unittest.TestCase):
    def _seed_workspace(self, name: str):
        ws = main.get_workspace(name)
        os.makedirs(os.path.join(ws.dir, "downloads", "December 2026"), exist_ok=True)
        pdf_p = os.path.join(ws.dir, "downloads", "December 2026", "ALIPASHA (AC) 9417162204085960.pdf")
        with open(pdf_p, "wb") as f:
            f.write(b"%PDF-1.4\n%fake\n%%EOF\n")

        conn = customers.connect(ws.book_db)
        with conn:
            customers._upsert(
                conn,
                "9417162204085960",
                {
                    "proposer_name": "ALIPASHA",
                    "product": "ACCIDENT CARE",
                    "to_date": "2026-12-05",
                    "premium": "700",
                    "sum_insured": "1000000",
                    "pdf_path": "",
                },
                "scrape",
                "9876543210",
                "portal",
            )
            customers._upsert(
                conn,
                "8122112105049411",
                {
                    "proposer_name": "MR.ALIPASHA",
                    "product": "ASSURE INSURANCE",
                    "to_date": "2026-12-06",
                    "premium": "8113",
                    "sum_insured": "500000",
                    "pdf_path": pdf_p,
                },
                "scrape",
                "9876543210",
                "portal",
            )
            customers._upsert(
                conn,
                "1260112105079499",
                {
                    "proposer_name": "SURESH",
                    "product": "ASSURE INSURANCE",
                    "to_date": "2026-11-29",
                    "premium": "10126",
                    "sum_insured": "500000",
                },
                "scrape",
                "9999999999",
                "portal",
            )
        conn.close()

        with open(ws.history, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["sent_at", "mode", "policy_no", "expiry_date", "name", "mobile"])
            w.writerow(["30-11-2026 10:15", "notice", "9417162204085960", "05-12-2026", "ALIPASHA", "9876543210"])

        # Simulate a later unrelated run wiping renewals.csv
        with open(ws.csv, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=["name", "policy_no", "expiry_date", "mobile", "premium", "product_type"])
            w.writeheader()
            w.writerow({
                "name": "SURESH",
                "policy_no": "1260112105079499",
                "expiry_date": "29-11-2026",
                "mobile": "9999999999",
                "premium": "10,126",
                "product_type": "ASSURE INSURANCE",
            })
        return ws

    def test_monthly_register_persists_across_csv_wipe_and_rolls_back_months(self):
        ws = self._seed_workspace("monthly_test")
        months_resp = main.get_renewal_months(ws)
        month_ids = [m["month"] for m in months_resp["months"]]
        self.assertEqual(month_ids, ["2026-12", "2026-11"])

        dec = main.get_monthly_renewals("2026-12", ws)
        self.assertEqual(dec["label"], "December 2026")
        self.assertEqual(len(dec["rows"]), 2)
        self.assertTrue(dec["rows"][0]["has_pdf"], "Resolves PDF from downloads/ even when db.pdf_path was blank")
        self.assertIn("Notice sent", dec["rows"][0]["send_status"])

        nov = main.get_monthly_renewals("2026-11", ws)
        self.assertEqual(nov["label"], "November 2026")
        self.assertEqual([r["policy_no"] for r in nov["rows"]], ["1260112105079499"])

    def test_view_policy_pdf_streams_inline_and_404_when_missing(self):
        ws = self._seed_workspace("pdf_view_test")
        resp = main.view_policy_pdf("9417162204085960", ws)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.media_type, "application/pdf")
        self.assertTrue(resp.body.startswith(b"%PDF-1.4"))
        self.assertIn("inline;", resp.headers["Content-Disposition"])

        with self.assertRaises(main.HTTPException) as ctx:
            main.view_policy_pdf("9999999999999999", ws)
        self.assertEqual(ctx.exception.status_code, 404)

    def test_generate_portfolio_falls_back_to_customer_book_and_merges_alipasha(self):
        ws = self._seed_workspace("portfolio_fallback_test")
        # HTML format
        req_html = main.GeneratePortfolioRequest(
            policy_nos=["9417162204085960", "8122112105049411"],
            title="workers health and PA DEC 2026",
            format="html",
        )
        resp_html = main.generate_portfolio_endpoint(req_html, ws)
        self.assertEqual(resp_html.status_code, 200)
        self.assertIn("text/html", resp_html.media_type)
        body = resp_html.body.decode("utf-8")
        self.assertIn("1 Member", body)
        self.assertIn("9417162204085960", body)
        self.assertIn("8122112105049411", body)

        # Default single-scroll PDF format for WhatsApp
        req_pdf = main.GeneratePortfolioRequest(
            policy_nos=["9417162204085960", "8122112105049411"],
            title="workers health and PA DEC 2026",
        )
        resp_pdf = main.generate_portfolio_endpoint(req_pdf, ws)
        self.assertEqual(resp_pdf.status_code, 200)
        self.assertEqual(resp_pdf.media_type, "application/pdf")
        self.assertTrue(resp_pdf.body.startswith(b"%PDF-"))
        self.assertIn('.pdf"', resp_pdf.headers["Content-Disposition"])

        # Excel Breakdown format (.xlsx)
        import io
        import openpyxl
        req_xlsx = main.GeneratePortfolioRequest(
            policy_nos=["9417162204085960", "8122112105049411"],
            title="workers health and PA DEC 2026",
            format="xlsx",
        )
        resp_xlsx = main.generate_portfolio_endpoint(req_xlsx, ws)
        self.assertEqual(resp_xlsx.status_code, 200)
        self.assertIn("spreadsheetml.sheet", resp_xlsx.media_type)
        self.assertIn('.xlsx"', resp_xlsx.headers["Content-Disposition"])
        wb = openpyxl.load_workbook(io.BytesIO(resp_xlsx.body), data_only=False)
        self.assertEqual(wb.sheetnames, ["Policy Breakdown", "Member Summary"])
        ws1 = wb["Policy Breakdown"]
        self.assertEqual(ws1["G6"].value, "9417162204085960")
        self.assertEqual(ws1["G7"].value, "8122112105049411")
        self.assertEqual(ws1["H5"].value, "Sum Assured (₹)")
        self.assertEqual(ws1["H6"].number_format, '[$-en-IN]"₹"#,##,##0')
        self.assertEqual(ws1["I8"].value, "=SUM(I6:I7)")
        ws2 = wb["Member Summary"]
        self.assertEqual(ws2["D6"].value, 2)  # Alipasha + Mr.Alipasha grouped into 1 row with 2 policies!
        self.assertEqual(ws2["E5"].value, "Total Sum Assured (₹)")
        wb_vals = openpyxl.load_workbook(io.BytesIO(resp_xlsx.body), data_only=True)
        self.assertEqual(wb_vals["Policy Breakdown"]["H8"].value, 1500000)
        self.assertEqual(wb_vals["Policy Breakdown"]["I8"].value, 8813)
        self.assertEqual(wb_vals["Member Summary"]["D7"].value, 2)
        self.assertEqual(wb_vals["Member Summary"]["E7"].value, 1500000)
        self.assertEqual(wb_vals["Member Summary"]["F7"].value, 8813)

    def test_export_monthly_csv(self):
        ws = self._seed_workspace("export_month_test")
        resp = main.export_renewals_clean("2026-12", ws)
        text = resp.body.decode("utf-8")
        self.assertIn("9417162204085960", text)
        self.assertIn("8122112105049411", text)
        self.assertIn("Renewals_2026-12.csv", resp.headers["Content-Disposition"])

    def test_manual_status_toggle_renewed_not_renewed_and_pending(self):
        ws = self._seed_workspace("manual_status_test")
        r1 = main.set_policy_manual_status("9417162204085960", main.ManualStatusRequest(manual_status="renewed"), ws)
        self.assertEqual(r1["manual_status"], "renewed")
        r2 = main.set_policy_manual_status("8122112105049411", main.ManualStatusRequest(manual_status="not_renewed"), ws)
        self.assertEqual(r2["manual_status"], "not_renewed")

        dec = main.get_monthly_renewals("2026-12", ws)
        by_p = {r["policy_no"]: r["manual_status"] for r in dec["rows"]}
        self.assertEqual(by_p["9417162204085960"], "renewed")
        self.assertEqual(by_p["8122112105049411"], "not_renewed")

        main.set_policy_manual_status("9417162204085960", main.ManualStatusRequest(manual_status="pending"), ws)
        dec2 = main.get_monthly_renewals("2026-12", ws)
        by_p2 = {r["policy_no"]: r["manual_status"] for r in dec2["rows"]}
        self.assertEqual(by_p2["9417162204085960"], "pending")

        with self.assertRaises(main.HTTPException) as ctx:
            main.set_policy_manual_status("9417162204085960", main.ManualStatusRequest(manual_status="bogus"), ws)
        self.assertEqual(ctx.exception.status_code, 400)


if __name__ == "__main__":
    unittest.main()
