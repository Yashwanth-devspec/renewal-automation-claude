"""Dad link routing with mocked WhatsApp search and delivery."""
import unittest
from unittest.mock import Mock, patch
import voice
import phase5_dad_link as link


class ApprovalLink(unittest.TestCase):
    def test_live_whatsapp_uses_dad_even_in_call_test_mode(self):
        cfg = dict(DAD_PHONE="9999999999", TEST_NUMBER="8888888888", SAFE_TEST_MODE=False, CALL_TEST_MODE=True)
        self.assertEqual(voice.dad_link_job(cfg, "review")["to"], cfg["DAD_PHONE"])
        cfg["SAFE_TEST_MODE"] = True
        self.assertEqual(voice.dad_link_job(cfg, "review")["to"], cfg["TEST_NUMBER"])

    def test_operator_search_does_not_require_self_contact(self):
        with patch.object(link.wa, "TEST_NUMBER", "8888888888"), patch.object(
                link.wa, "_search_new_chat", return_value=("not_found", None, "")) as lookup:
            self.assertIsNone(link.wa._self_check(Mock(), check_test_number=False))
            self.assertEqual(lookup.call_count, 1)
            self.assertEqual(lookup.call_args.args[1], link.wa.SELF_CHECK_FAKE)
            self.assertIsNotNone(link.wa._self_check(Mock()))

    def test_no_retry_or_false_success_if_send_uncertain(self):
        with patch("playwright.sync_api.sync_playwright"), patch.object(link.time, "sleep"), patch.object(
                link.chrome, "cdp_url", return_value="mock"), patch.multiple(link.wa,
                _connect_with_retry=Mock(return_value=(Mock(), Mock())),
                _wait_for_whatsapp_ready=Mock(return_value=True), _preflight_check=Mock(return_value=True),
                _dismiss_popups=Mock(), _self_check=Mock(return_value=None)) as _, patch.object(
                link.wa, "_send_whatsapp_message", return_value=("Unconfirmed", "timeout")) as sender:
            self.assertFalse(link.send("919999999999", "review"))
            sender.assert_called_once()
            self.assertEqual(sender.call_args.args[1], "919999999999")
            link.wa._self_check.assert_called_once_with(sender.call_args.args[0], check_test_number=False)
            sender.return_value = ("Sent", "")
            self.assertTrue(link.send("919999999999", "review"))
