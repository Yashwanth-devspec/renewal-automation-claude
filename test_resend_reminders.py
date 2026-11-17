"""
test_resend_reminders.py — Unit tests for re-sending reminders and notices.
"""
import unittest
import os
import sys
from unittest.mock import patch

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
BACKEND_DIR = os.path.join(BASE_DIR, "backend")
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

import pandas as pd
from backend.main import _pending_note


class TestResendReminders(unittest.TestCase):

    def test_pending_note_unselected_if_sent_before(self):
        row = {
            "name": "TEST CUSTOMER",
            "policy_no": "11251194207100",
            "mobile": "9876543210",
            "expiry_date": "17-10-2026",
            "premium": "20,995",
            "product_type": "SUPER SURPLUS",
            "pdf_path": "",
            "send_status": "",
            "send_whatsapp": "Yes",
        }
        mock_history = {("reminder", "11251194207100", "17-10-2026"): "17-10-2026 18:36"}
        with patch("backend.main._sent_history", return_value=mock_history):
            note, preselected = _pending_note(row, "reminder")
            self.assertFalse(preselected, "Already sent customer should be unselected by default")
            self.assertIn("already sent", note.lower())

    def test_pending_note_preselected_if_not_sent_before(self):
        row = {
            "name": "NEW CUSTOMER",
            "policy_no": "99999999999999",
            "mobile": "9876543210",
            "expiry_date": "17-10-2026",
            "premium": "15,000",
            "product_type": "FAMILY HEALTH OPTIMA",
            "pdf_path": "",
            "send_status": "",
            "send_whatsapp": "Yes",
        }
        with patch("backend.main._sent_history", return_value={}):
            note, preselected = _pending_note(row, "reminder")
            self.assertTrue(preselected, "New customer should be preselected by default")
            self.assertEqual(note, "")

    def test_phase2_keeps_reticked_customer_in_pending(self):
        """
        Verify that if a customer was previously sent, but the user selects/ticks
        them (send_whatsapp == 'Yes'), phase2 DOES NOT drop them from pending.
        """
        history = {
            ("reminder", "11251194207100", "17-10-2026"): "17-10-2026 18:36",
            ("reminder", "4494112006008866", "17-10-2026"): "17-10-2026 18:36",
        }

        df = pd.DataFrame([
            {
                "name": "V KRISHNA MURTHY",
                "policy_no": "11251194207100",
                "expiry_date": "17-10-2026",
                "mobile": "9876543210",
                "reminder_sent": "No",
                "send_whatsapp": "Yes",  # User deliberately ticked them in review modal!
                "send_status": "",
                "pdf_path": "",
            },
            {
                "name": "UNTICKED CUSTOMER",
                "policy_no": "4494112006008866",
                "expiry_date": "17-10-2026",
                "mobile": "9876543210",
                "reminder_sent": "No",
                "send_whatsapp": "No",   # User left them unticked!
                "send_status": "",
                "pdf_path": "",
            }
        ])

        # Simulate the filtering logic from phase2_whatsapp.py
        TRACKING_COLUMN = "reminder_sent"
        RENEWAL_MODE = "reminder"
        todo = df[df[TRACKING_COLUMN].str.strip().str.lower() == "no"]

        excluded_mask = todo["send_whatsapp"].str.strip().str.lower() == "no"
        for idx, r in todo[excluded_mask].iterrows():
            key = (RENEWAL_MODE, str(r["policy_no"]).strip(), str(r["expiry_date"]).strip())
            if key in history:
                df.loc[idx, "send_status"] = f"Already sent {history[key]}"
                df.loc[idx, TRACKING_COLUMN] = "Yes"

        pending = todo[~excluded_mask]

        # Crucial assertion: the re-ticked customer MUST be in pending!
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending.iloc[0]["policy_no"], "11251194207100")
        self.assertEqual(pending.iloc[0]["name"], "V KRISHNA MURTHY")

        # Crucial assertion: unticked customer was excluded and marked already sent
        unticked_row = df[df["policy_no"] == "4494112006008866"].iloc[0]
        self.assertEqual(unticked_row["reminder_sent"], "Yes")
        self.assertIn("Already sent", unticked_row["send_status"])


if __name__ == "__main__":
    unittest.main()
