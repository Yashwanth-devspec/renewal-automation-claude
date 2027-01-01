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

    def test_family_roles_override_age_labels(self):
        from portfolio_generator import generate_portfolio_html, roster_counts
        members = [dict(name=f"Person {i}", label=f"Adult {i}", relation=role, age=age)
                   for i, (role, age) in enumerate(zip(["SELF", "Spouse", "Son", "SON"],
                                                        [52, 47, 22, 18]), 1)]
        row = dict(name="Sample", policy_no="123", members=members, notice_counts=(4, 0))
        for mode in ("due", "renewed"):
            body = generate_portfolio_html([row], "Sample", portfolio_mode=mode)
            self.assertGreaterEqual(body.count("4 insured members · 2 adults · 2 children"), 2)
            self.assertNotIn("4 adults · 0 children", body)
        members[3]["relation"] = " Daughter "
        self.assertEqual(roster_counts(members), (2, 2))
        self.assertEqual(roster_counts([{"relation": "Self"}, {"relation": "Daughter"}]), (1, 1))
        self.assertIsNone(roster_counts([{"relation": "Unknown"}]))

    def test_extended_family_roles(self):
        from portfolio_generator import roster_counts
        for role in ("Father", "Mother", "Mother-in-law", "Father in Law", "Grand Mother",
                     "Dependent Parent", "Step-Father", "Daughter-in-law", "Son-in-law"):
            self.assertEqual(roster_counts([{"relation": "Self"}, {"relation": role}]), (2, 0), role)
        for role in ("Step Daughter", "Adopted Son", "Grandson", "Dependent Child 2"):
            self.assertEqual(roster_counts([{"relation": role}]), (0, 1), role)
        self.assertIsNone(roster_counts([{"relation": "Brother"}]))
        self.assertEqual(roster_counts([{"relation": "Sister", "label": "Child 1"}]), (0, 1))

    def test_schedule_multiword_relations(self):
        from unittest.mock import patch, Mock
        page = Mock()
        page.extract_text.return_value = (
            "1 SAMPLE ONE Female 01-Jan-1970 56 Mother in Law 12345-1\n"
            "2 SAMPLE TWO Male 01-Jan-2004 22 Dependent Son 12345-2\n"
            "3 SAMPLE THREE Female 01-Jan-2005 21 Niece 12345-3")
        with patch("pypdf.PdfReader", return_value=Mock(pages=[page])), patch.object(
                customers, "extract_schedule_period", return_value={"from_date": "", "to_date": ""}):
            members = customers.extract_schedule_details(__file__)["members"]
        self.assertEqual([m["relation"] for m in members], ["Mother In Law", "Dependent Son", "Niece"])

    def test_insured_categories(self):
        from portfolio_generator import _member_summary, notice_counts
        self.assertEqual(notice_counts("No. of Adults: 2  No. of Children: 0"), (2, 0))
        self.assertEqual(notice_counts("2 Adults + 2 Children"), (2, 2))
        self.assertIsNone(notice_counts("Adult 1 Child 1"))
        self.assertIsNone(notice_counts("2 adults + 2 children / 1 adult + 1 child"))
        self.assertEqual(_member_summary({"notice_counts": (2, 0)}), "2 insured members · 2 adults · 0 children")
        self.assertEqual(_member_summary({"members": [{"relation": "Son"}], "notice_counts": (2, 1)}),
                         "1 insured member · 0 adults · 1 child")
        self.assertEqual(_member_summary({}), "Member count unavailable")

    def test_policy_roster_and_bonus_columns(self):
        import io
        import openpyxl
        ws = self._seed_workspace("roster_test")
        pno = "9417162204085960"
        conn = main.book_conn(ws)
        try:
            with conn:
                conn.executemany("INSERT OR REPLACE INTO members(policy_no,n,name,label) VALUES (?,?,?,?)",
                                 [(pno, 1, "A", "Adult 1"), (pno, 2, "B", "Child 1")])
        finally:
            conn.close()
        req = main.GeneratePortfolioRequest(policy_nos=[pno], title="Group", format="html")
        body = main.generate_portfolio_endpoint(req, ws).body.decode()
        self.assertIn("2 insured members · 1 adult · 1 child", body)
        self.assertIn("2 Members", body)
        data = main.generate_portfolio_excel([dict(name="A", policy_no="00123", sum_insured=1000000,
                                                   cumulative_bonus=500000, premium=12345)], "Group")
        sheet = openpyxl.load_workbook(io.BytesIO(data)).active
        self.assertEqual([c.value for c in sheet[5]][:10], [
            "S.No", "Insured Member", "Mobile", "Sum Assured (₹)", "Cumulative Bonus (₹)",
            "Total Coverage (₹)", "Annual Premium (₹)", "Plan / Product", "Policy Number", "DOB"])
        self.assertEqual(sheet["I6"].value, "00123")
        self.assertEqual(sheet["F6"].value, "=D6+E6")
        book = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
        for tab, start in zip(book, (4, 5)):
            for row in (6, 7):
                cells = tab[row][start-1:start+3]
                self.assertEqual([c.value for c in cells], [1000000, 500000, 1500000, 12345])
                for cell in cells:
                    self.assertIn(r"##\,##\,##0", cell.number_format)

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
        self.assertIn("1 Proposer", body)
        self.assertIn("9417162204085960", body)
        self.assertIn("8122112105049411", body)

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
        self.assertEqual(ws1["D5"].value, "Sum Assured (₹)")
        self.assertIn(r"##\,##\,##0", ws1["D6"].number_format)
        self.assertEqual(ws1["E8"].value, "=SUM(E6:E7)")
        ws2 = wb["Member Summary"]
        self.assertEqual(ws2["D6"].value, 2)  # Alipasha + Mr.Alipasha grouped into 1 row with 2 policies!
        self.assertEqual(ws2["E5"].value, "Total Sum Assured (₹)")
        wb_vals = openpyxl.load_workbook(io.BytesIO(resp_xlsx.body), data_only=True)
        self.assertEqual(wb_vals["Policy Breakdown"]["D8"].value, 1500000)
        self.assertEqual(wb_vals["Policy Breakdown"]["E8"].value, 8813)
        self.assertEqual(wb_vals["Member Summary"]["D7"].value, 2)
        self.assertEqual(wb_vals["Member Summary"]["E7"].value, 1500000)
        self.assertEqual(wb_vals["Member Summary"]["F7"].value, 8813)

    def test_vip_pdf_render(self):
        ws = self._seed_workspace("portfolio_pdf_test")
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

    def test_addon_extraction_and_toggle_propagates_to_portfolio_csv_and_send(self):
        self.assertEqual(customers.extract_addon_premium_from_text("Add-on Premium* 1,860\nTotal Renewal Premium 24,949"), "1860")
        self.assertEqual(customers.extract_addon_premium_from_text("4,645Add-on Premium*\nTotal Renewal Premium 85,105"), "4645")

        ws = self._seed_workspace("addon_toggle_test")
        pno = "3023111906245873"
        conn = customers.connect(ws.book_db)
        with conn:
            customers._upsert(
                conn,
                pno,
                {
                    "proposer_name": "B SIDRAMAPPA MADASIRAWAR",
                    "product": "FAMILY HEALTH OPTIMA",
                    "to_date": "2026-12-14",
                    "premium": "85105",
                    "addon_premium": "4645",
                    "sum_insured": "1000000",
                },
                "scrape",
                "9876543210",
                "portal",
            )
        conn.close()

        # Put the policy into renewals.csv as if scraped
        with open(ws.csv, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=["name", "policy_no", "expiry_date", "mobile", "premium", "product_type", "notice_sent", "reminder_sent", "send_whatsapp"])
            w.writeheader()
            w.writerow({
                "name": "B SIDRAMAPPA MADASIRAWAR",
                "policy_no": pno,
                "expiry_date": "14-12-2026",
                "mobile": "9876543210",
                "premium": "85,105",
                "product_type": "FAMILY HEALTH OPTIMA",
                "notice_sent": "",
                "reminder_sent": "No",
                "send_whatsapp": "Yes",
            })

        # Untick optional add-on -> 80,460 everywhere
        res = main.set_policy_addon_toggle(pno, main.AddonToggleRequest(exclude_addon=True), ws)
        self.assertEqual(res["premium"], "80,460")
        self.assertEqual(res["total_premium"], "85,105")
        self.assertEqual(res["addon_premium"], "4,645")
        self.assertTrue(res["exclude_addon"])

        dec = main.get_monthly_renewals("2026-12", ws)
        row = next(r for r in dec["rows"] if r["policy_no"] == pno)
        self.assertEqual(row["premium"], "80,460")
        self.assertTrue(row["exclude_addon"])

        html = main.generate_portfolio_endpoint(
            main.GeneratePortfolioRequest(policy_nos=[pno], title="Test Family", format="html"),
            ws,
        ).body.decode("utf-8")
        self.assertIn("80,460", html)
        self.assertNotIn("85,105", html)

        # Simulate a later Reminder scrape overwriting renewals.csv with portal total 85,105
        with open(ws.csv, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=["name", "policy_no", "expiry_date", "mobile", "premium", "product_type", "notice_sent", "reminder_sent", "send_whatsapp"])
            w.writeheader()
            w.writerow({
                "name": "B SIDRAMAPPA MADASIRAWAR",
                "policy_no": pno,
                "expiry_date": "14-12-2026",
                "mobile": "9876543210",
                "premium": "85,105",
                "product_type": "FAMILY HEALTH OPTIMA",
                "notice_sent": "",
                "reminder_sent": "No",
                "send_whatsapp": "Yes",
            })
        main.confirm_send(main.ConfirmSendRequest(excluded=[]), ws)
        csv_rows = main.read_rows(ws)
        self.assertEqual(csv_rows[0]["premium"], "80,460")

        # Re-tick add-on -> back to 85,105
        res2 = main.set_policy_addon_toggle(pno, main.AddonToggleRequest(exclude_addon=False), ws)
        self.assertEqual(res2["premium"], "85,105")
        self.assertFalse(res2["exclude_addon"])

    def test_cumulative_bonus_portfolio_highlight_and_excel(self):
        import io
        import zipfile
        import xml.etree.ElementTree as ET
        import customers
        import backend.main as main
        import portfolio_generator as pg

        ws = self._seed_workspace("bonus_test")
        pno = "3251111610110913"
        pno_nobonus = "3363112105065053"
        conn = customers.connect(ws.book_db)
        with conn:
            conn.execute(
                """INSERT INTO policies
                   (policy_no, proposer_name, product, premium, cumulative_bonus, sum_insured, to_date, mobile, sources)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (pno, "MR.V.RAM.K.RAO", "COMPREHENSIVE", "56711", "1000000", "1000000", "2026-12-20", "9876543210", "scrape"),
            )
            conn.execute(
                """INSERT INTO policies
                   (policy_no, proposer_name, product, premium, cumulative_bonus, sum_insured, to_date, mobile, sources)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (pno_nobonus, "BASAVARAJ BALIGAR", "SUPER SURPLUS", "5815", "", "2500000", "2026-12-08", "9999999999", "scrape"),
            )
        conn.close()

        # Mixed portfolio: customer with 10L Sum + 10L Bonus = 20L, plus 25L no-bonus policy
        html = main.generate_portfolio_endpoint(
            main.GeneratePortfolioRequest(policy_nos=[pno], title="Ram Rao Family", format="html"),
            ws,
        ).body.decode("utf-8")
        self.assertIn("₹20 Lakhs", html)
        self.assertIn("20,00,000", html)
        self.assertIn("10,00,000", html)
        self.assertIn("Cumulative Bonus", html)

        # Policy with NO cumulative bonus should stay clean and not show any bonus banner
        html_no_bonus = main.generate_portfolio_endpoint(
            main.GeneratePortfolioRequest(policy_nos=[pno_nobonus], title="No Bonus Family", format="html"),
            ws,
        ).body.decode("utf-8")
        self.assertNotIn("Earned No-Claim Cumulative Bonus", html_no_bonus)
        self.assertNotIn("Total Coverage Value", html_no_bonus)
        self.assertIn("25,00,000", html_no_bonus)

        # Excel workbook with bonus should include Cumulative Bonus & Total Coverage cached formula totals
        xlsx_bytes = main.generate_portfolio_endpoint(
            main.GeneratePortfolioRequest(policy_nos=[pno, pno_nobonus], title="Combined Group", format="xlsx"),
            ws,
        ).body
        with zipfile.ZipFile(io.BytesIO(xlsx_bytes), "r") as zf:
            s2 = ET.fromstring(zf.read("xl/worksheets/sheet2.xml"))
            ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
            cell_map = {c.attrib["r"]: (c.find("m:v", ns).text if c.find("m:v", ns) is not None else "")
                        for c in s2.findall(".//m:c", ns)}
            # Row 8 is total: E8=Base(3500000), F8=Bonus(1000000), G8=Total(4500000), H8=Prem(62526)
            self.assertEqual(cell_map.get("E8"), "3500000")
            self.assertEqual(cell_map.get("F8"), "1000000")
            self.assertEqual(cell_map.get("G8"), "4500000")
            self.assertEqual(cell_map.get("H8"), "62526")

        # Real PDF regression check if present in local workspace downloads
        real_rao = "/Users/yashwanth/Library/Application Support/StarRenewals/data/advisors/me/downloads/December 2026/Mr.V.Ram.K.Rao (comp) 3251111610110913.pdf"
        if os.path.exists(real_rao):
            self.assertEqual(customers.extract_cumulative_bonus(real_rao), "1000000")


if __name__ == "__main__":
    unittest.main()
