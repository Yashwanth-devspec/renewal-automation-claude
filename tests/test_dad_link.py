"""
Dad's approval link and FYI, sent from the operator's own WhatsApp (no browser needed):

    python3 -m unittest tests.test_dad_link -v
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import browser  # noqa: E402
import voice  # noqa: E402


class Texts(unittest.TestCase):
    def test_link_text(self):
        self.assertEqual(voice.dad_link_text("https://x/a/T", 8),
                         "📞 8 calls planned today. Tap to review and approve:\nhttps://x/a/T")
        self.assertEqual(voice.dad_link_text("https://x/a/T", 1),
                         "📞 1 call planned today. Tap to review and approve:\nhttps://x/a/T")

    def test_fyi_text(self):
        self.assertEqual(voice.fyi_text(["Ramesh K", "Lakshmi P"]), "FYI — the assistant is now calling: Ramesh K, Lakshmi P")


class Job(unittest.TestCase):
    S = {"SAFE_TEST_MODE": False, "TEST_NUMBER": "9876543210", "DAD_PHONE": "", "ADVISOR_PHONE": "9999999999"}

    def test_goes_to_dad(self):
        self.assertEqual(voice.dad_link_job(self.S, "hi"), {"to": "9999999999", "text": "hi"})
        self.assertEqual(voice.dad_link_job({**self.S, "DAD_PHONE": "9876543210"}, "hi")["to"], "9876543210")

    def test_test_mode_redirects_to_the_test_number(self):
        self.assertEqual(voice.dad_link_job({**self.S, "SAFE_TEST_MODE": True, "TEST_NUMBER": "+91 98765 43210"}, "hi"),
                         {"to": "9876543210", "text": "hi"})

    def test_operator_browser_has_its_own_port_and_profile(self):
        self.assertEqual(browser.DEFAULT_PORTS["operator_whatsapp"], 9224)
        self.assertTrue(browser.profile_dir("operator_whatsapp").endswith(os.path.join("profiles", "operator_whatsapp")))


class Script(unittest.TestCase):
    def run_script(self, job: dict, saved: dict):
        data = tempfile.mkdtemp(prefix="sr_dadlink_")
        with open(os.path.join(data, "settings.json"), "w") as f:
            json.dump(saved, f)
        path = os.path.join(data, "job.json")
        with open(path, "w") as f:
            json.dump(job, f)
        env = {**os.environ, "DATA_DIR": data, "DAD_LINK_JOB": path, "PYTHONUTF8": "1"}
        return subprocess.run([sys.executable, os.path.join(ROOT, "phase5_dad_link.py")], env=env, cwd=ROOT,
                              capture_output=True, text=True, timeout=60)

    def test_refuses_a_number_that_is_not_an_indian_mobile(self):
        r = self.run_script({"to": "12345", "text": "hi"}, {"SAFE_TEST_MODE": False})
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("not a valid", r.stdout)

    def test_refuses_test_mode_without_a_test_number(self):
        r = self.run_script({"to": "9999999999", "text": "hi"}, {"SAFE_TEST_MODE": True, "TEST_NUMBER": ""})
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)

    def test_refuses_an_empty_message(self):
        r = self.run_script({"to": "9999999999", "text": "  "}, {"SAFE_TEST_MODE": False})
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
