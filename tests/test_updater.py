"""Updater tests: all packages and GitHub responses are simulated."""
import hashlib
import importlib.util
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

import updater

builder_spec = importlib.util.spec_from_file_location("package_builder", Path(__file__).resolve().parents[1] / "tools/build_windows_package.py")
builder = importlib.util.module_from_spec(builder_spec)
builder_spec.loader.exec_module(builder)

class ReleaseTests(unittest.TestCase):
    def test_version_order(self):
        self.assertTrue(updater.is_newer("v130-abc1234", "v129-abc1234"))
        self.assertFalse(updater.is_newer("v129-abc1234", "v130-abc1234"))
        self.assertFalse(updater.is_newer("v130-abc1234", ""))
        self.assertEqual(builder.next_build(120, ["win-v124-abc1234"]), 125)
        self.assertEqual(builder.next_build(130, ["win-v124-abc1234"]), 130)

    def test_release_cleanliness(self):
        self.assertTrue(builder.clean_for_release(" M cloud/wrangler.toml\n"))
        self.assertFalse(builder.clean_for_release("M  cloud/wrangler.toml\n"))
        self.assertFalse(builder.clean_for_release(" M frontend/src/App.tsx\n"))
        self.assertFalse(builder.clean_for_release("?? customer.csv\n"))

    def test_latest_release(self):
        version = "v130-abc1234"
        rel = dict(tag_name="win-" + version, assets=[dict(name=f"StarRenewals-{version}.zip"), dict(name="SHA256.txt")])
        with patch.object(updater, "_api", return_value=rel):
            self.assertEqual(updater.latest_release("test")["version"], version)
            rel["assets"].pop()
            with self.assertRaises(updater.UpdateError):
                updater.latest_release("test")

    def package(self, expected_version="v130-abc1234", actual_version="v130-abc1234", bad_checksum=False, unsafe=False, dashboard=True):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            archive = base / "fixture.zip"
            with zipfile.ZipFile(archive, "w") as z:
                z.writestr("StarRenewals/mac/install.sh", "exit 0")
                z.writestr("StarRenewals/VERSION.txt", "Star Renewals " + actual_version)
                if dashboard:
                    z.writestr("StarRenewals/frontend/dist/index.html", "<html></html>")
                if unsafe:
                    z.writestr("../outside.txt", "bad")
            def fake_download(asset, key, dest):
                Path(dest).write_bytes(archive.read_bytes() if asset == "zip" else
                                       ("0" * 64 if bad_checksum else hashlib.sha256(archive.read_bytes()).hexdigest()).encode())
            with patch.object(updater, "_download", side_effect=fake_download), patch.object(updater, "installer_path", return_value=("mac", "install.sh")):
                pkg = updater.download_and_verify(dict(version=expected_version, zip="zip", sha="sha"), "test", str(base / "work"))
                self.assertTrue(Path(pkg, "VERSION.txt").is_file())

    def test_valid_package(self):
        self.package()

    def test_reject_corrupt_or_wrong_package(self):
        for options in (dict(bad_checksum=True), dict(actual_version="v129-abc1234"), dict(unsafe=True), dict(dashboard=False)):
            with self.subTest(options=options), self.assertRaises(updater.UpdateError):
                self.package(**options)

class InstallEndpointTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
        os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="sr_update_test_"))
        import main
        import threading
        self.main = main
        self.ws = Mock(running=False, checking=False, start_lock=threading.Lock())
        self.state = dict(current="v124-abc1234", latest="v125-abc1234", notes="", error="", checked_at="", installing=False)
        for patcher in (
            patch.object(main, "LAPTOP_MODE", True),
            patch.object(main, "UPDATE", self.state),
            patch.object(main, "_workspaces", {"test": self.ws}),
            patch.object(main.updater, "read_key", return_value="test"),
            patch.object(main, "log_append"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    async def test_install_success_and_repeated_click(self):
        from fastapi import HTTPException
        with patch.object(updater, "latest_release", return_value=dict(version=self.state["latest"])), patch.object(
            updater, "download_and_verify", return_value="/fake/package"
        ), patch.object(updater, "run_installer") as install:
            result = await self.main.update_install(self.ws)
            self.assertEqual(result["status"], "installing")
            install.assert_called_once_with("/fake/package")
            with self.assertRaises(HTTPException) as error:
                await self.main.update_install(self.ws)
            self.assertEqual(error.exception.status_code, 409)

    async def test_old_release_and_download_error_clear_installing(self):
        from fastapi import HTTPException
        with patch.object(updater, "latest_release", return_value=dict(version="v123-abc1234")), patch.object(updater, "run_installer") as install:
            with self.assertRaises(HTTPException):
                await self.main.update_install(self.ws)
            self.assertFalse(self.state["installing"])
            install.assert_not_called()
        self.state["error"] = ""
        with patch.object(updater, "latest_release", return_value=dict(version=self.state["latest"])), patch.object(
            updater, "download_and_verify", side_effect=OSError("unavailable")
        ), patch.object(updater, "run_installer") as install:
            with self.assertRaises(HTTPException):
                await self.main.update_install(self.ws)
            self.assertFalse(self.state["installing"])
            install.assert_not_called()

    async def test_running_and_source_copy_refused(self):
        from fastapi import HTTPException
        self.ws.running = True
        with self.assertRaises(HTTPException) as error:
            await self.main.update_install(self.ws)
        self.assertEqual(error.exception.status_code, 409)
        self.ws.running = False
        self.state["current"] = ""
        self.assertTrue(self.main.update_view()["source_copy"])
        self.assertFalse(self.main.update_view()["available"])
        with self.assertRaises(HTTPException):
            await self.main.update_install(self.ws)

    def test_failed_check_not_advertised(self):
        with patch.object(updater, "latest_release", side_effect=updater.UpdateError("network failed")):
            self.main.check_for_update()
        self.assertFalse(self.main.update_view()["available"])
        self.assertEqual(self.state["latest"], "")
