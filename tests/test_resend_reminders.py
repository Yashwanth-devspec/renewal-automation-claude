"""
test_resend_reminders.py — Unit tests for re-sending reminders and notices.
"""
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="sr_resend_test_"))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
if os.path.join(ROOT, "backend") not in sys.path:
    sys.path.insert(0, os.path.join(ROOT, "backend"))

import main  # noqa: E402


class TestResendReminders(unittest.TestCase):
    def test_pending_note_unselected_if_sent_before(self):
        ws = main.get_workspace("resend_test")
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
        with patch("main.sent_history", return_value=mock_history):
            note, preselected = main.pending_note(ws, row, "reminder")
            self.assertFalse(preselected, "Already sent customer should be unselected by default")
            self.assertIn("already sent", note.lower())

    def test_pending_note_preselected_if_not_sent_before(self):
        ws = main.get_workspace("resend_test")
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
        with patch("main.sent_history", return_value={}):
            note, preselected = main.pending_note(ws, row, "reminder")
            self.assertTrue(preselected, "New customer should be preselected by default")
            self.assertEqual(note, "")


if __name__ == "__main__":
    unittest.main()
