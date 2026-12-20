"""Synthetic WhatsApp captions only. No delivery or credentials."""
from datetime import date, timedelta
import unittest
from unittest.mock import patch
import config
import birthday_card
import phase2_whatsapp as wa
import phase4_schedules as schedules


def row(name="Asha", amount="10,735.00", days=3):
    return dict(name=name, premium=amount, expiry_date=(date.today()+timedelta(days=days)).strftime("%d-%m-%Y"),
                product_type="Demo Plan", mobile="9999999999", policy_no=name, sum_insured="500000.00")


class Messages(unittest.TestCase):
    def test_standard_and_custom(self):
        for key in ("WHATSAPP_MESSAGE", "REMINDER_MESSAGE"):
            old = getattr(config, "_LEGACY_" + key)
            self.assertEqual(config.upgrade_setting(key, old), getattr(config, "DEFAULT_" + key))
            self.assertEqual(config.upgrade_setting(key, "My wording"), "My wording")
        self.assertIn("📎", wa._fill(config.DEFAULT_WHATSAPP_MESSAGE, row()))
        self.assertEqual(wa._fill("Hi {name}, due {due_in}", row(days=0)), "Hi Asha, due today")

    def test_dates(self):
        for days, title in [(0, "⏰ *Policy Renewal Due Today"), (1, "🔔 *Policy Renewal Due Tomorrow"),
                            (3, "⏰ *Star Health | Renewal Reminder")]:
            msg = wa._fill(config.DEFAULT_REMINDER_MESSAGE, row(days=days))
            self.assertTrue(msg.startswith(title))
            self.assertIn("₹10,735", msg)
            self.assertNotIn("📎", msg)

    def test_group(self):
        rows = [row(), row("Ravi", "₹2,000.50")]
        with patch.object(wa, "IS_REMINDER", True):
            msg = wa._family_message(rows)
            for part in ("Asha", "Ravi", "₹12,735.50"):
                self.assertIn(part, msg)
            self.assertNotIn("Subtotal", msg)
            self.assertIn("Subtotal", wa._family_message(rows, 1, 2, 4))
            self.assertNotIn("Total premium", wa._family_message([row(), row("Ravi", "")]))

    def test_schedule(self):
        jobs = [row(), dict(row("Ravi"), mobile="+91 99999 99999", cumulative_bonus="10000.00")]
        self.assertEqual(len(schedules.group_schedule_jobs(jobs)), 1)
        captions = [schedules.build_schedule_message(jobs[1]), schedules.build_family_schedule_message(jobs),
                    schedules.build_schedule_attachment_label(2, 2, jobs[1], False)]
        for text in captions:
            self.assertIn("₹10,735", text)
            self.assertNotIn("80D", text)
            self.assertNotIn("active", text)
        self.assertIn("₹5,10,000", captions[0])
        self.assertIn("Ravi", captions[1])
        self.assertIn("Asha", captions[1])

    def test_birthday(self):
        text = birthday_card.caption([row()], 0, "Shiva", "Example")
        self.assertTrue(text.startswith("🎂 *Happy Birthday, Asha!*"))
        self.assertTrue(text.endswith("💐\n\n*Shiva*"))
