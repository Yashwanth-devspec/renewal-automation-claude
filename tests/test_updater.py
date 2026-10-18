"""
Automatic-update safety rules (no internet needed — GitHub is simulated):

    python3 -m unittest discover tests
"""
import hashlib
import io
import os
import sys
import tempfile
import unittest
import urllib.error
import zipfile
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import updater  # noqa: E402

KEY = "github_pat_" + "A" * 40


def package_zip(extra_name=None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("StarRenewals/windows/install.ps1", "param([switch]$Auto)")
        z.writestr("StarRenewals/mac/install.sh", "#!/bin/bash")
        z.writestr("StarRenewals/VERSION.txt", "Star Renewals v200-abcdef1")
        if extra_name:
            z.writestr(extra_name, "x")
    return buf.getvalue()


class FakeResp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


class Updater(unittest.TestCase):
    def test_versions_compare_by_build_number(self):
        self.assertTrue(updater.is_newer("v200-abcdef1", "v199-1234567"))
        self.assertFalse(updater.is_newer("v199-1234567", "v199-1234567"))
        self.assertFalse(updater.is_newer("v150-abcdef1", "v199-1234567"))
        self.assertFalse(updater.is_newer("v200-abcdef1", ""), "a development copy is never updated")

    def test_key_must_look_like_a_github_key(self):
        with self.assertRaises(updater.UpdateError):
            updater.save_key(tempfile.mkdtemp(), "hello")

    def test_key_is_checked_with_github_and_kept_only_on_this_computer(self):
        home = tempfile.mkdtemp()
        with mock.patch.object(updater, "_api", return_value={}) as api:
            updater.save_key(home, KEY + "\n")
        api.assert_called_once()
        self.assertEqual(updater.read_key(home), KEY)

    def download_with(self, zip_bytes, sha):
        rel = {"version": "v200-abcdef1", "zip": {"url": "https://api.github.com/zip"}, "sha": {"url": "https://api.github.com/sha"}}

        def fake_download(asset, key, dest):
            with open(dest, "wb") as f:
                f.write(zip_bytes if asset["url"].endswith("zip") else f"{sha}  x.zip\n".encode())
        with mock.patch.object(updater, "_download", fake_download):
            return updater.download_and_verify(rel, KEY, tempfile.mkdtemp())

    def test_verified_update_unpacks_with_its_installer(self):
        data = package_zip()
        pkg = self.download_with(data, hashlib.sha256(data).hexdigest())
        self.assertTrue(os.path.exists(os.path.join(pkg, *updater.installer_path())))

    def test_damaged_download_is_refused(self):
        with self.assertRaises(updater.UpdateError):
            self.download_with(package_zip(), "0" * 64)

    def test_unsafe_file_names_in_the_zip_are_refused(self):
        data = package_zip(extra_name="../../evil.bat")
        with self.assertRaises(updater.UpdateError):
            self.download_with(data, hashlib.sha256(data).hexdigest())

    def test_the_key_is_never_sent_to_the_download_host(self):
        seen = []

        class Opener:
            def open(self, req, timeout=0):
                seen.append(("github", req.headers.get("Authorization")))
                raise urllib.error.HTTPError(req.full_url, 302, "Found", {"Location": "https://objects.example/file"}, None)

        def plain_urlopen(req, timeout=0):
            seen.append(("download host", req.headers.get("Authorization")))
            return FakeResp(b"zipbytes")
        with mock.patch("urllib.request.build_opener", return_value=Opener()), \
                mock.patch("urllib.request.urlopen", plain_urlopen):
            dest = os.path.join(tempfile.mkdtemp(), "f")
            updater._download({"url": "https://api.github.com/repos/x/releases/assets/1"}, KEY, dest)
        self.assertEqual(seen[0], ("github", f"Bearer {KEY}"))
        self.assertEqual(seen[1], ("download host", None))
        self.assertEqual(open(dest, "rb").read(), b"zipbytes")

    def test_installer_runs_on_windows_and_mac_only(self):
        with mock.patch.object(updater.sys, "platform", "linux"), self.assertRaises(updater.UpdateError):
            updater.run_installer(tempfile.mkdtemp())

    def test_mac_update_opens_the_installer_in_a_terminal_window(self):
        pkg = tempfile.mkdtemp()
        with mock.patch.object(updater.sys, "platform", "darwin"), mock.patch("subprocess.Popen") as popen:
            updater.run_installer(pkg)
        script = os.path.join(pkg, "Run update.command")
        self.assertEqual(popen.call_args[0][0], ["open", script])
        self.assertIn("mac/install.sh\" --auto", open(script).read())


class UpdateEndpoints(unittest.TestCase):
    def test_server_version_has_no_update_endpoints(self):
        sys.path.insert(0, os.path.join(ROOT, "backend"))
        import main
        from fastapi.testclient import TestClient
        if main.LAPTOP_MODE:
            self.skipTest("running in laptop mode")
        r = TestClient(main.app).get("/api/update")
        self.assertIn(r.status_code, (401, 404))


if __name__ == "__main__":
    unittest.main()
