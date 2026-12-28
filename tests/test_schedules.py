"""
test_schedules.py — Unit tests for the additive Post-Payment Renewed Schedules feature.
"""
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="sr_sched_test_"))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "backend"))

import customers
import phase4_schedules as p4
import main


class TestRenewedSchedules(unittest.TestCase):

    def test_record_renewed_policy_links_existing_and_marks_sent(self):
        ws = main.get_workspace("test_sched")
        os.makedirs(os.path.join(ws.dir, "downloads", "schedules"), exist_ok=True)
        conn = customers.connect(ws.book_db)
        with conn:
            customers._upsert(
                conn,
                "6103112105081747",
                {
                    "proposer_name": "K SOMESHWARRAO",
                    "product": "STAR COMPREHENSIVE",
                    "to_date": "2026-12-13",
                    "premium": "49433",
                    "cumulative_bonus": "500000",
                    "sum_insured": "500000",
                },
                "scrape",
                "9876543210",
                "portal",
            )

        sched_pdf = os.path.join(ws.dir, "downloads", "schedules", "K Someshwarrao (comp) 4750112106015071_schedule.pdf")
        with open(sched_pdf, "wb") as f:
            f.write(b"%PDF-1.4\n%test-schedule\n%%EOF\n")

        key = customers.record_renewed_policy(
            conn,
            prev_policy_no="6103112105081747",
            current_policy_no="4750112106015071",
            renewed_date="12-12-2026",
            name="K SOMESHWARRAO",
            product="STAR COMPREHENSIVE",
            sum_insured="500000",
            premium="49433",
            schedule_pdf_path=sched_pdf,
            from_date="2026-12-14",
            to_date="2027-12-13",
        )
        self.assertEqual(key, "6103112105081747")

        rows = main.get_schedules(ws)["rows"]
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual(r["policy_no"], "6103112105081747")
        self.assertEqual(r["current_policy_no"], "4750112106015071")
        self.assertEqual(r["renewed_date"], "12-12-2026")
        self.assertEqual(r["from_date"], "14-12-2026")
        self.assertEqual(r["to_date"], "13-12-2027")
        self.assertEqual(r["cumulative_bonus"], "5,00,000")
        self.assertTrue(r["has_schedule_pdf"])
        self.assertEqual(r["schedule_sent_at"], "")
        self.assertIn("✅ *Star Health | Renewal Successful*", r["preview_message"])
        self.assertIn("Star Comprehensive", r["preview_message"])
        self.assertNotIn("4750112106015071", r["preview_message"])
        self.assertIn("10,00,000", r["preview_message"])
        self.assertIn("49,433", r["preview_message"])
        self.assertIn("Premium paid:", r["preview_message"])

        # Mark sent and verify timestamp propagates
        customers.mark_schedule_sent(conn, "6103112105081747", "2026-12-15 20:50")
        conn.close()
        rows_after = main.get_schedules(ws)["rows"]
        self.assertEqual(rows_after[0]["schedule_sent_at"], "2026-12-15 20:50")

        # Verify PDF endpoint locates the file
        resp = main.view_schedule_pdf("6103112105081747", download=False, ws=ws)
        self.assertEqual(resp.path, sched_pdf)

        # Verify Renewed VIP Portfolio highlights paid status, new policy no, bonus, and plan benefits
        html = main.generate_portfolio_endpoint(
            main.GeneratePortfolioRequest(
                policy_nos=["6103112105081747"],
                title="Someshwarrao Family",
                format="html",
                portfolio_mode="renewed",
            ),
            ws,
        ).body.decode("utf-8")
        self.assertIn("RENEWED &amp; ACTIVE PROTECTION PORTFOLIO", html)
        self.assertIn("Annual Premium Paid", html)
        self.assertIn("4750112106015071", html)
        self.assertNotIn("6103112105081747", html)  # customer portfolio only shows the current number
        self.assertIn("Key Benefits Included In Your Plan", html)
        self.assertIn("Zero room rent capping", html)
        self.assertIn("10,00,000", html)
        self.assertNotIn("Total Premium Due", html)

        xlsx_bytes = main.generate_portfolio_endpoint(
            main.GeneratePortfolioRequest(
                policy_nos=["6103112105081747"],
                title="Someshwarrao Family",
                format="xlsx",
                portfolio_mode="renewed",
            ),
            ws,
        ).body
        self.assertGreater(len(xlsx_bytes), 2000)

    def test_renewed_tab_dom_card_extraction(self):
        from playwright.sync_api import sync_playwright
        dom = """
        <div>
          <div class="card">
            <div>HM</div><div>HASINA BEGAM MULLA</div><div>STAR COMPREHENSIVE</div>
            <div><span>Full Payment</span><span>Active</span></div>
            <div><p>Current Policy Number</p><p>3360111611095934</p></div>
            <div><p>Policy Renewed Date</p><p>10-12-2026</p></div>
            <div><p>Prev. Policy Number</p><p>2322111610049858</p></div>
            <div><p>Sum Insured</p><p>&#8377; 5 Lakh</p></div>
            <div><p>Total Premium</p><p>&#8377;21,985</p></div>
          </div>
          <div class="card">
            <div>KS</div><div>K SOMESHWARRAO</div><div>STAR COMPREHENSIVE</div>
            <div><span>Full Payment</span><span>Active</span></div>
            <div><p>Current Policy Number</p><p>4750112106015071</p></div>
            <div><p>Policy Renewed Date</p><p>12-12-2026</p></div>
            <div><p>Prev. Policy Number</p><p>6103112105081747</p></div>
            <div><p>Sum Insured</p><p>&#8377; 5 Lakh</p></div>
            <div><p>Total Premium</p><p>&#8377;49,433</p></div>
          </div>
        </div>
        """
        with sync_playwright() as pw:
            b = pw.chromium.launch()
            page = b.new_page()
            page.set_content(dom)
            cards = p4._extract_visible_renewed_cards(page)
            b.close()

        self.assertEqual(len(cards), 2)
        self.assertEqual(cards[0]["current_policy_no"], "3360111611095934")
        self.assertEqual(cards[0]["prev_policy_no"], "2322111610049858")
        self.assertEqual(cards[0]["renewed_date"], "10-12-2026")
        self.assertEqual(cards[1]["current_policy_no"], "4750112106015071")
        self.assertEqual(cards[1]["prev_policy_no"], "6103112105081747")
        self.assertEqual(p4._parse_sum_digits(cards[0]["sum_insured_raw"]), "500000")

    def test_single_card_with_sidebar_does_not_grab_home_nav(self):
        from playwright.sync_api import sync_playwright
        dom = """
        <div class="layout">
          <aside><div>Home</div><div>New Business</div><div>Existing Customers</div></aside>
          <main>
            <div class="card">
              <div>KB</div><div>MR.CHV KISHORE BABU</div><div>STAR COMPREHENSIVE</div>
              <div><span>Full Payment</span><span>Active</span></div>
              <div><p>Current Policy Number</p><p>4568111611003242</p></div>
              <div><p>Policy Renewed Date</p><p>06-12-2026</p></div>
              <div><p>Prev. Policy Number</p><p>6053111610002720</p></div>
              <div><p>Sum Insured</p><p>&#8377; 5 Lakh</p></div>
              <div><p>Total Premium</p><p>&#8377;30,706</p></div>
            </div>
          </main>
        </div>
        """
        with sync_playwright() as pw:
            b = pw.chromium.launch()
            page = b.new_page()
            page.set_content(dom)
            cards = p4._extract_visible_renewed_cards(page)
            b.close()
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]["name"], "MR.CHV KISHORE BABU")
        self.assertEqual(cards[0]["product_type"], "STAR COMPREHENSIVE")

    def test_get_schedules_works_when_pdf_missing(self):
        ws = main.get_workspace("test_sched_missing")
        os.makedirs(os.path.join(ws.dir, "downloads", "schedules"), exist_ok=True)
        conn = customers.connect(ws.book_db)
        customers.record_renewed_policy(
            conn,
            prev_policy_no="1042112105046616",
            current_policy_no="5776112106077831",
            renewed_date="15-12-2026",
            name="J GIRIJAMMA",
            product="FAMILY HEALTH OPTIMA",
            sum_insured="1000000",
            premium="16206",
            schedule_pdf_path="",
        )
        conn.close()
        res = main.get_schedules(ws)
        self.assertEqual(len(res["rows"]), 1)
        self.assertEqual(res["rows"][0]["name"], "J GIRIJAMMA")
        self.assertFalse(res["rows"][0]["has_schedule_pdf"])

    def test_in_renewed_window_filters_out_of_range_dates(self):
        from datetime import date, timedelta
        orig_filter = p4.RENEWED_FILTER
        orig_from = p4.SCHEDULE_FROM
        orig_to = p4.SCHEDULE_TO
        try:
            today = date.today()
            p4.RENEWED_FILTER = "last15Days"
            self.assertTrue(p4._in_renewed_window(today.strftime("%d-%m-%Y")))
            self.assertTrue(p4._in_renewed_window((today - timedelta(days=10)).strftime("%d-%m-%Y")))
            self.assertFalse(p4._in_renewed_window((today - timedelta(days=25)).strftime("%d-%m-%Y")))

            p4.RENEWED_FILTER = "today"
            self.assertTrue(p4._in_renewed_window(today.strftime("%d-%m-%Y")))
            self.assertFalse(p4._in_renewed_window((today - timedelta(days=1)).strftime("%d-%m-%Y")))

            p4.RENEWED_FILTER = "custom"
            p4.SCHEDULE_FROM = "2026-12-10"
            p4.SCHEDULE_TO = "2026-12-15"
            self.assertTrue(p4._in_renewed_window("12-12-2026"))
            self.assertFalse(p4._in_renewed_window("08-12-2026"))
            self.assertFalse(p4._in_renewed_window("16-12-2026"))
        finally:
            p4.RENEWED_FILTER = orig_filter
            p4.SCHEDULE_FROM = orig_from
            p4.SCHEDULE_TO = orig_to

    def test_multi_policy_grouping_and_family_schedule_message(self):
        jobs = [
            {
                "policy_no": "3844112105068358",
                "current_policy_no": "7920112106013369",
                "name": "J SIDDALINGESHWARA",
                "product_type": "FAMILY HEALTH OPTIMA",
                "mobile": "9876543210",
                "premium": "24,500",
                "sum_insured": "1000000",
                "cumulative_bonus": "0",
                "renewed_date": "15-12-2026",
            },
            {
                "policy_no": "6604112105033223",
                "current_policy_no": "9652112106037330",
                "name": "J SIDDALINGESHWARA",
                "product_type": "SENIOR CITIZENS RED CARPET",
                "mobile": "9876543210",
                "premium": "19,200",
                "sum_insured": "500000",
                "cumulative_bonus": "0",
                "renewed_date": "15-12-2026",
            },
            {
                "policy_no": "1042112105046616",
                "current_policy_no": "5776112106077831",
                "name": "J GIRIJAMMA",
                "product_type": "FAMILY HEALTH OPTIMA",
                "mobile": "+91 9876543210",
                "premium": "16,206",
                "sum_insured": "1000000",
                "cumulative_bonus": "0",
                "renewed_date": "15-12-2026",
            },
            {
                "policy_no": "6103112105081747",
                "current_policy_no": "4750112106015071",
                "name": "K SOMESHWARRAO",
                "product_type": "STAR COMPREHENSIVE",
                "mobile": "9999999999",
                "premium": "49,433",
                "sum_insured": "500000",
                "cumulative_bonus": "500000",
                "renewed_date": "12-12-2026",
            },
        ]
        groups = p4.group_schedule_jobs(jobs, max_per_message=5)
        self.assertEqual(len(groups), 2)
        self.assertEqual(len(groups[0][0]), 3)
        self.assertEqual(len(groups[1][0]), 1)

        fam_msg = p4.build_family_schedule_message(groups[0][0], "N Shiva", "LIC & Star Health")
        self.assertLessEqual(len(fam_msg), 1024)
        self.assertIn("7920112106013369", fam_msg)
        self.assertIn("9652112106037330", fam_msg)
        self.assertIn("5776112106077831", fam_msg)
        self.assertIn("24,500", fam_msg)
        self.assertIn("16,206", fam_msg)

        cap2 = p4.build_schedule_attachment_label(2, 3, groups[0][0][1], one_person=False)
        self.assertIn("Policy Schedule 2 of 3", cap2)
        self.assertIn(groups[0][0][1]["current_policy_no"], cap2)

        # Verify preview endpoint computes grouped summary & counts cleanly
        ws = main.get_workspace("test_sched_preview")
        os.makedirs(os.path.join(ws.dir, "downloads", "schedules"), exist_ok=True)
        conn = customers.connect(ws.book_db)
        for j in jobs[:3]:
            pdf_p = os.path.join(ws.dir, "downloads", "schedules", f"{j['current_policy_no']}_schedule.pdf")
            with open(pdf_p, "wb") as f:
                f.write(b"%PDF-1.4\n%%EOF\n")
            customers.record_renewed_policy(
                conn,
                prev_policy_no=j["policy_no"],
                current_policy_no=j["current_policy_no"],
                renewed_date=j["renewed_date"],
                name=j["name"],
                product=j["product_type"],
                sum_insured=j["sum_insured"],
                premium=j["premium"],
                mobile=j["mobile"],
                schedule_pdf_path=pdf_p,
            )
        conn.close()
        prev = main.preview_schedules_endpoint(
            main.ScheduleSendRequest(policy_nos=[j["policy_no"] for j in jobs[:3]]),
            ws,
        )
        self.assertEqual(prev["policy_count"], 3)
        self.assertEqual(prev["group_count"], 1)
        self.assertTrue(prev["has_grouped"])
        self.assertEqual(prev["already_sent"], [])
        self.assertIn("5776112106077831", prev["preview_message"])

        # Mark one policy sent and verify duplicate protection skips it unless force_resend=True
        conn = customers.connect(ws.book_db)
        customers.mark_schedule_sent(conn, jobs[0]["policy_no"], "2026-12-16 13:10")
        conn.close()
        prev_dup = main.preview_schedules_endpoint(
            main.ScheduleSendRequest(policy_nos=[j["policy_no"] for j in jobs[:3]], force_resend=False),
            ws,
        )
        self.assertEqual(prev_dup["policy_count"], 2)
        self.assertEqual(len(prev_dup["already_sent"]), 1)
        self.assertEqual(prev_dup["already_sent"][0]["schedule_sent_at"], "2026-12-16 13:10")

        prev_force = main.preview_schedules_endpoint(
            main.ScheduleSendRequest(policy_nos=[j["policy_no"] for j in jobs[:3]], force_resend=True),
            ws,
        )
        self.assertEqual(prev_force["policy_count"], 3)

        # Attempting to send ONLY already-sent policy without force_resend raises HTTPException 400
        with self.assertRaises(main.HTTPException) as ctx:
            main.send_schedules_endpoint(
                main.ScheduleSendRequest(policy_nos=[jobs[0]["policy_no"]], force_resend=False),
                ws,
            )
        self.assertEqual(ctx.exception.status_code, 400)


if __name__ == "__main__":
    unittest.main()
