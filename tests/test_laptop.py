"""
Desktop (laptop) install rules and Windows-specific behaviour — run on any OS:

    python3 -m unittest discover tests

Starts the real app in laptop mode on a spare port, the way the desktop icon does.
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "desktop"))
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="sr_laptop_test_"))

import browser  # noqa: E402
import fileutil  # noqa: E402


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def call(port, path, method="GET", headers=None):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, {}


class LaptopMode(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.home = tempfile.mkdtemp(prefix="sr_laptop_home_")
        cls.port = free_port()
        env = {**os.environ, "STAR_RENEWALS_HOME": cls.home, "STAR_RENEWALS_PORT": str(cls.port)}
        code = "import sys, webbrowser; sys.path.insert(0, 'desktop'); webbrowser.open = lambda u: True; " \
               "import launcher; sys.exit(launcher.main())"
        rc = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, timeout=90).returncode
        assert rc == 0, open(os.path.join(cls.home, "logs", "app.log")).read()[-2000:]

    @classmethod
    def tearDownClass(cls):
        # the app was started detached: stop only the one listening on this test's port
        if sys.platform != "win32":
            pids = subprocess.run(["lsof", "-ti", f"tcp:{cls.port}", "-sTCP:LISTEN"], capture_output=True, text=True).stdout.split()
            for pid in pids:
                subprocess.run(["kill", pid], capture_output=True)

    def test_opens_signed_in_without_a_login(self):
        status, body = call(self.port, "/api/auth/status")
        self.assertEqual(status, 200)
        self.assertTrue(body["authenticated"] and body["laptop"])
        self.assertEqual(call(self.port, "/api/status")[0], 200)

    def test_only_this_computer_by_its_own_name(self):
        self.assertEqual(call(self.port, "/api/status", headers={"Host": "evil.example"})[0], 403,
                         "a website pointing its own name at this computer gets nothing")

    def test_other_websites_cannot_send_requests(self):
        self.assertEqual(call(self.port, "/api/stop", "POST", {"Origin": "https://evil.example"})[0], 403)

    def test_data_lives_outside_the_program_folder_and_no_admin_is_made(self):
        with open(os.path.join(self.home, "data", "accounts.json")) as f:
            self.assertEqual(list(json.load(f)["users"]), ["me"])
        self.assertTrue(os.path.exists(os.path.join(self.home, "logs", "app.log")))

    def test_sync_turns_on_with_a_folder_and_passphrase(self):
        drive = os.path.join(tempfile.mkdtemp(prefix="sr_drive_"), "Star Renewals Sync")
        status, body = call(self.port, "/api/sync")
        self.assertEqual((status, body["on"]), (200, False))

        def post(path, data):
            req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", method="POST",
                                         data=json.dumps(data).encode(), headers={"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    return r.status, json.loads(r.read())
            except urllib.error.HTTPError as e:
                return e.code, json.loads(e.read())
        self.assertEqual(post("/api/sync/setup", {"folder": drive, "passphrase": "short"})[0], 400)
        status, body = post("/api/sync/setup", {"folder": drive, "passphrase": "a long enough secret", "name": "Test PC"})
        self.assertEqual(status, 200, body)
        self.assertTrue(body["on"])
        self.assertEqual(body["name"], "Test PC")
        self.assertTrue(any(f.endswith(".srsync") for f in os.listdir(drive)), "this computer's register is in the folder")

    def test_second_double_click_just_opens_the_page(self):
        import launcher
        with mock.patch.object(launcher, "PORT", self.port), mock.patch.object(launcher, "start_app") as start, \
                mock.patch("webbrowser.open") as opened:
            self.assertEqual(launcher.main(), 0)
        start.assert_not_called()
        opened.assert_called_once()


class WindowsBehaviour(unittest.TestCase):
    def test_file_in_use_is_retried_not_a_crash(self):
        d = tempfile.mkdtemp()
        src, dst = os.path.join(d, "a.tmp"), os.path.join(d, "a.csv")
        open(src, "w").close()
        real, calls = os.replace, []

        def busy_twice(a, b):
            calls.append(1)
            if len(calls) < 3:
                raise PermissionError("[WinError 5] being used by another process")
            real(a, b)
        with mock.patch("os.replace", busy_twice):
            fileutil.safe_replace(src, dst)
        self.assertTrue(os.path.exists(dst))
        self.assertEqual(len(calls), 3)

    def test_chrome_then_edge_found_on_windows(self):
        env = {"PROGRAMFILES": r"C:\Program Files", "PROGRAMFILES(X86)": r"C:\Program Files (x86)",
               "LOCALAPPDATA": r"C:\Users\dad\AppData\Local"}
        edge = os.path.join(env["PROGRAMFILES(X86)"], "Microsoft", "Edge", "Application", "msedge.exe")
        with mock.patch.object(browser.sys, "platform", "win32"), mock.patch.dict(os.environ, env), \
                mock.patch.object(browser, "CHROME_BINARY", ""), mock.patch("shutil.which", return_value=None), mock.patch("os.path.exists", lambda p: p == edge):
            self.assertEqual(browser.find_chrome(), edge, "no Chrome installed → Edge, which every Windows PC has")

    def test_stuck_chrome_closed_without_pkill_on_windows(self):
        with mock.patch.object(browser.sys, "platform", "win32"), mock.patch("subprocess.run") as run:
            browser._force_quit(9300)
        cmd = run.call_args[0][0]
        self.assertEqual(cmd[0], "powershell")
        self.assertIn("remote-debugging-port=9300", cmd[-1])

    def test_scripts_are_told_to_write_utf8(self):
        sys.path.insert(0, os.path.join(ROOT, "backend"))
        import main
        env = main.get_workspace("utf8check").script_env()
        self.assertEqual((env["PYTHONUTF8"], env["PYTHONIOENCODING"]), ("1", "utf-8"))


if __name__ == "__main__":
    unittest.main()
