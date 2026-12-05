"""
Two computers, one customer register (no Google Drive needed — a temp folder plays it):

    python3 -m unittest discover tests
"""
import csv
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import customers as book  # noqa: E402
import sync  # noqa: E402

PASS = "same secret on both"
SCRAPE_COLS = ["name", "expiry_date", "premium", "mobile", "product_type", "sum_insured", "policy_no", "dob", "pdf_path"]


class Computer:
    def __init__(self, drive):
        self.dir = tempfile.mkdtemp(prefix="sr_pc_")
        self.db = os.path.join(self.dir, "customers.db")
        self.history = os.path.join(self.dir, "sent_history.csv")
        sync.setup(self.dir, drive, PASS, "pc-" + os.path.basename(self.dir)[-4:])

    def scrape(self, rows, members=None):
        path = os.path.join(self.dir, "scrape.csv")
        with open(path, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=SCRAPE_COLS)
            w.writeheader()
            for r in rows:
                w.writerow({c: r.get(c, "") for c in SCRAPE_COLS})
        conn = book.connect(self.db)
        book.ingest_scrape(conn, path)
        if members:
            mpath = os.path.join(self.dir, "m.csv")
            with open(mpath, "w", newline="") as f:
                w = csv.writer(f)
                w.writerow(["policy_no", "n", "label", "name", "relation", "dob"])
                w.writerows(members)
            book.ingest_members(conn, mpath)
        conn.close()

    def sent(self, mode, pno, expiry):
        new = not os.path.exists(self.history)
        with open(self.history, "a", newline="") as f:
            w = csv.writer(f)
            if new:
                w.writerow(sync.HISTORY_FIELDS)
            w.writerow(["01-10-2026 10:00", mode, pno, expiry, "X", "9000000001"])

    def sync(self):
        return sync.sync_once(self.dir, self.db, self.history)

    def policy(self, pno):
        conn = book.connect(self.db)
        row = conn.execute("SELECT * FROM policies WHERE policy_no=?", (pno,)).fetchone()
        members = conn.execute("SELECT COUNT(*) FROM members WHERE policy_no=?", (pno,)).fetchone()[0]
        count = conn.execute("SELECT COUNT(*) FROM policies").fetchone()[0]
        conn.close()
        return row, members, count


PNO = "5957112402034844"


class TwoComputers(unittest.TestCase):
    def setUp(self):
        self.drive = os.path.join(tempfile.mkdtemp(prefix="sr_drive_"), sync.FOLDER_NAME)
        self.dad, self.mac = Computer(self.drive), Computer(self.drive)

    def test_notice_on_dads_laptop_reminder_on_the_mac_one_record_nothing_lost(self):
        # day 1, dad's laptop: notice scrape (members + DOB + PDF) and the notice goes out
        self.dad.scrape([{"name": "LAKSHMI", "policy_no": PNO, "mobile": "9000000001", "expiry_date": "23-10-2026",
                          "premium": "22,680", "dob": "23/12/1998", "pdf_path": "/dad/notice.pdf"}],
                        members=[(PNO, 1, "Adult 1", "LAKSHMI", "SELF", "23/12/1998")])
        self.dad.sent("notice", PNO, "23-10-2026")
        self.dad.sync()
        # day 10, the Mac: reminder scrape of the same customer (no DOB, no PDF, no members)
        self.mac.scrape([{"name": "LAKSHMI", "policy_no": PNO, "mobile": "9000000001", "expiry_date": "23-10-2026",
                          "premium": "22,680"}])
        self.mac.sync()
        self.mac.sent("reminder", PNO, "23-10-2026")
        self.mac.sync()
        self.dad.sync()
        for pc in (self.dad, self.mac):
            row, members, count = pc.policy(PNO)
            self.assertEqual(count, 1, "one record, never a duplicate")
            self.assertEqual(row["dob"], "23/12/1998", "the reminder scrape didn't wipe the DOB")
            self.assertEqual(members, 1, "family details kept")
            sent = {(r["mode"], r["policy_no"]) for r in sync.read_history(pc.history)}
            self.assertEqual(sent, {("notice", PNO), ("reminder", PNO)}, "both computers know both sends")
        self.assertEqual(self.mac.policy(PNO)[0]["pdf_path"], "", "dad's PDF path isn't a path on the Mac")
        self.assertEqual(self.dad.policy(PNO)[0]["pdf_path"], "/dad/notice.pdf")

    def test_newer_value_wins_and_syncing_twice_changes_nothing(self):
        self.dad.scrape([{"name": "RAVI", "policy_no": PNO, "mobile": "9000000001", "premium": "10,000",
                          "expiry_date": "23-10-2026"}])
        self.dad.sync()
        self.mac.sync()
        conn = book.connect(self.mac.db)
        with conn:
            conn.execute("UPDATE policies SET premium='12,000', updated_at='2999-01-01T00:00:00' WHERE policy_no=?", (PNO,))
        conn.close()
        self.mac.sync()
        self.dad.sync()
        self.assertEqual(self.dad.policy(PNO)[0]["premium"], "12,000")
        again = self.dad.sync()
        self.assertEqual((again["added"], again["updated"], again["sent"]), (0, 0, 0))
        self.assertFalse(again["exported"], "nothing changed: nothing re-uploaded")

    def test_birthday_wishes_are_shared(self):
        self.dad.scrape([{"name": "RAVI", "policy_no": PNO, "mobile": "9000000001", "expiry_date": "23-10-2026"}])
        conn = book.connect(self.dad.db)
        book.record_wish(conn, "RAVI", "1980-10-19", "9000000001", 2026)
        conn.close()
        self.dad.sync()
        self.mac.sync()
        conn = book.connect(self.mac.db)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM wishes").fetchone()[0], 1)
        conn.close()

    def test_a_different_passphrase_is_refused_and_files_are_unreadable_without_it(self):
        self.dad.scrape([{"name": "RAVI", "policy_no": PNO, "mobile": "9000000001", "expiry_date": "23-10-2026"}])
        self.dad.sync()
        other = tempfile.mkdtemp()
        with self.assertRaises(sync.SyncError) as e:
            sync.setup(other, self.drive, "a different secret", "x")
        self.assertIn("doesn't open with this passphrase", str(e.exception))
        blob = open(os.path.join(self.drive, sync.computer_id(self.dad.dir) + sync.EXT), "rb").read()
        self.assertNotIn(b"RAVI", blob)
        self.assertNotIn(b"9000000001", blob)

    def test_a_half_downloaded_file_never_blocks_our_own_upload(self):
        self.dad.scrape([{"name": "RAVI", "policy_no": PNO, "mobile": "9000000001", "expiry_date": "23-10-2026"}])
        self.dad.sync()
        with open(os.path.join(self.drive, "zzzzzz" + sync.EXT), "wb") as f:
            f.write(b"still downloading...")
        self.mac.scrape([{"name": "ANIL", "policy_no": "6264112303047520", "mobile": "9000000002",
                          "expiry_date": "25-10-2026"}])
        result = self.mac.sync()
        self.assertEqual(len(result["problems"]), 1, "the bad file is reported")
        self.assertEqual(self.mac.policy(PNO)[2], 2, "dad's customer still came in")
        self.dad.sync()
        self.assertEqual(self.dad.policy(PNO)[2], 2, "and the Mac's still went out")

    def test_three_computers_end_up_the_same(self):
        uncle = Computer(self.drive)
        for n, pc in enumerate((self.dad, self.mac, uncle)):
            pc.scrape([{"name": f"C{n}", "policy_no": f"11110000000000{n}0", "mobile": f"900000000{n}",
                        "expiry_date": "23-10-2026"}])
            pc.sent("notice", f"11110000000000{n}0", "23-10-2026")
        for _ in range(2):
            for pc in (self.dad, self.mac, uncle):
                pc.sync()
        for pc in (self.dad, self.mac, uncle):
            self.assertEqual(pc.policy(PNO)[2], 3)
            self.assertEqual(len(sync.read_history(pc.history)), 3)

    def test_a_generated_code_typed_loosely_on_the_other_computer_still_matches(self):
        code = sync.new_code()
        self.assertRegex(code, r"^[A-Z2-9]{4}(-[A-Z2-9]{4}){3}$")
        a, b = tempfile.mkdtemp(), tempfile.mkdtemp()
        drive = os.path.join(tempfile.mkdtemp(), sync.FOLDER_NAME)
        sync.setup(a, drive, code, "A")
        sync.sync_once(a, os.path.join(a, "c.db"), os.path.join(a, "h.csv"))
        sync.setup(b, drive, code.replace("-", " ").lower(), "B")      # typed with spaces, small letters
        self.assertEqual(sync.read_code(b), code, "shown the same way on both")

    def test_short_passphrase_refused(self):
        with self.assertRaises(sync.SyncError):
            sync.setup(tempfile.mkdtemp(), self.drive, "short", "x")

    def test_manual_status_renewed_not_renewed_and_pending_sync_across_computers(self):
        # Computer 1 (dad) scrapes a policy; Computer 2 (mac) scrapes it later too
        self.dad.scrape([{"name": "LAKSHMI", "policy_no": PNO, "mobile": "9876543210", "expiry_date": "23-11-2026",
                          "premium": "22,680"}])
        self.dad.sync()
        self.mac.scrape([{"name": "LAKSHMI", "policy_no": PNO, "mobile": "9876543210", "expiry_date": "23-11-2026",
                          "premium": "22,680"}])
        self.mac.sync()

        # Dad marks it Renewed -> Mac receives 'renewed'
        conn = book.connect(self.dad.db)
        self.assertTrue(book.set_manual_status(conn, PNO, "renewed"))
        with conn:
            conn.execute("UPDATE policies SET updated_at='2099-01-01T00:00:01' WHERE policy_no=?", (PNO,))
        conn.close()
        self.dad.sync()
        self.mac.sync()
        self.assertEqual(self.mac.policy(PNO)[0]["manual_status"], "renewed")

        # Mac marks it Not Renewed -> Dad receives 'not_renewed'
        conn = book.connect(self.mac.db)
        self.assertTrue(book.set_manual_status(conn, PNO, "not_renewed"))
        with conn:
            conn.execute("UPDATE policies SET updated_at='2099-01-01T00:00:02' WHERE policy_no=?", (PNO,))
        conn.close()
        self.mac.sync()
        self.dad.sync()
        self.assertEqual(self.dad.policy(PNO)[0]["manual_status"], "not_renewed")

        # Dad clears back to '' (-> stored as 'pending') -> Mac receives 'pending'
        conn = book.connect(self.dad.db)
        self.assertTrue(book.set_manual_status(conn, PNO, ""))
        with conn:
            conn.execute("UPDATE policies SET updated_at='2099-01-01T00:00:03' WHERE policy_no=?", (PNO,))
        conn.close()
        self.dad.sync()
        self.mac.sync()
        self.assertEqual(self.mac.policy(PNO)[0]["manual_status"], "pending")

    def test_addon_premium_and_exclude_addon_sync_across_computers(self):
        self.dad.scrape([{"name": "SIDRAMAPPA", "policy_no": PNO, "mobile": "9876543210", "expiry_date": "14-12-2026",
                          "premium": "85,105"}])
        conn = book.connect(self.dad.db)
        with conn:
            conn.execute("UPDATE policies SET addon_premium='4645', updated_at='2099-01-01T00:00:01' WHERE policy_no=?", (PNO,))
        self.assertTrue(book.set_exclude_addon(conn, PNO, True))
        with conn:
            conn.execute("UPDATE policies SET updated_at='2099-01-01T00:00:02' WHERE policy_no=?", (PNO,))
        conn.close()
        self.dad.sync()
        self.mac.sync()
        row = self.mac.policy(PNO)[0]
        self.assertEqual(row["addon_premium"], "4645")
        self.assertEqual(row["exclude_addon"], "1")
        self.assertEqual(book.effective_premium(row["premium"], row["addon_premium"], row["exclude_addon"]), "80460")

        # Re-tick on Mac -> syncs back to Dad
        conn = book.connect(self.mac.db)
        self.assertTrue(book.set_exclude_addon(conn, PNO, False))
        with conn:
            conn.execute("UPDATE policies SET updated_at='2099-01-01T00:00:03' WHERE policy_no=?", (PNO,))
        conn.close()
        self.mac.sync()
        self.dad.sync()
        self.assertEqual(self.dad.policy(PNO)[0]["exclude_addon"], "0")


if __name__ == "__main__":
    unittest.main()
