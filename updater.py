"""
updater.py — automatic updates for the desktop (laptop) install.

New versions are published as releases of the GitHub repo
(tools/build_windows_package.py --publish): one zip for Windows and Mac, plus SHA256.txt.
Each laptop holds a read-only GitHub key (fine-grained token: this one repo,
Contents: Read-only) saved once in Settings → Updates. It's kept outside the
program folder, so updates keep it, and it's never shown again or logged.

Update = download the zip → check its SHA-256 against SHA256.txt → unzip →
run its installer in automatic mode, which stops the app, installs, and opens
the dashboard again. Customer data, logins and settings are never touched.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
import zipfile

REPO = "Yashwanth-devspec/renewal-automation-claude"
API = f"https://api.github.com/repos/{REPO}"
APP_DIR = os.path.dirname(os.path.abspath(__file__))
VERSION_RE = re.compile(r"^v(\d+)-([0-9a-f]{6,40})$")


class UpdateError(Exception):
    pass


def current_version() -> str:
    """'v123-abc1234' from VERSION.txt (written by the package builder); '' when running from source."""
    try:
        with open(os.path.join(APP_DIR, "VERSION.txt"), encoding="utf-8") as f:
            words = f.read().split()
        return next((w for w in words if VERSION_RE.match(w)), "")
    except FileNotFoundError:
        return ""


def build_number(version: str) -> int:
    m = VERSION_RE.match(version or "")
    return int(m.group(1)) if m else 0


def is_newer(latest: str, current: str) -> bool:
    return build_number(latest) > build_number(current) > 0


# ── the read-only key ────────────────────────────────────────────────────────
def key_path(home: str) -> str:
    return os.path.join(home, "update_key.txt")


def read_key(home: str) -> str:
    try:
        with open(key_path(home), encoding="utf-8") as f:
            return f.read().strip()
    except FileNotFoundError:
        return ""


def save_key(home: str, key: str):
    key = key.strip()
    if not re.fullmatch(r"(github_pat_|ghp_)[A-Za-z0-9_]{20,255}", key):
        raise UpdateError("That doesn't look like a GitHub key (it starts with github_pat_)")
    _api("", key)                          # proves the key can read the repo
    os.makedirs(home, exist_ok=True)
    fd = os.open(key_path(home), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(key)


# ── GitHub ───────────────────────────────────────────────────────────────────
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None                        # handled by hand: the key must not go to the download host


def _api(path: str, key: str, accept: str = "application/vnd.github+json"):
    req = urllib.request.Request(API + path, headers={"Authorization": f"Bearer {key}", "Accept": accept,
                                                      "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "StarRenewals"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise UpdateError("The update key isn't accepted (expired or revoked?) — add a new one in Settings → Updates")
        if e.code == 404:
            raise UpdateError("No published version found (or the key can't see this repository)")
        raise UpdateError(f"GitHub answered {e.code}")
    except urllib.error.URLError as e:
        raise UpdateError(f"No internet connection to GitHub ({e.reason})")


def latest_release(key: str) -> dict:
    """{'version', 'zip': asset, 'sha': asset, 'notes'} of the newest published desktop version."""
    rel = _api("/releases/latest", key)
    version = (rel.get("tag_name") or "").removeprefix("win-")
    assets = {a["name"]: a for a in rel.get("assets", [])}
    zip_asset = assets.get(f"StarRenewals-{version}.zip")
    if not VERSION_RE.match(version) or not zip_asset or "SHA256.txt" not in assets:
        raise UpdateError("The latest published version is incomplete")
    return {"version": version, "zip": zip_asset, "sha": assets["SHA256.txt"], "notes": (rel.get("body") or "")[:2000]}


def _download(asset: dict, key: str, dest: str):
    """GitHub sends release files from another host: ask with the key, follow the redirect without it."""
    opener = urllib.request.build_opener(_NoRedirect)
    req = urllib.request.Request(asset["url"], headers={"Authorization": f"Bearer {key}", "Accept": "application/octet-stream",
                                                        "User-Agent": "StarRenewals"})
    try:
        resp = opener.open(req, timeout=60)
    except urllib.error.HTTPError as e:
        if e.code not in (301, 302, 303, 307, 308):
            raise UpdateError(f"Download failed ({e.code})")
        resp = urllib.request.urlopen(urllib.request.Request(e.headers["Location"], headers={"User-Agent": "StarRenewals"}),
                                      timeout=120)
    with resp, open(dest, "wb") as f:
        shutil.copyfileobj(resp, f)


def download_and_verify(release: dict, key: str, workdir: str) -> str:
    """Download the zip, check its SHA-256, unzip it; returns the unpacked package folder."""
    os.makedirs(workdir, exist_ok=True)
    zip_path = os.path.join(workdir, "update.zip")
    sha_path = os.path.join(workdir, "SHA256.txt")
    _download(release["zip"], key, zip_path)
    _download(release["sha"], key, sha_path)
    with open(sha_path, encoding="utf-8") as f:
        parts = f.read().split()
    if not parts or not re.fullmatch(r"[0-9a-fA-F]{64}", parts[0]):
        raise UpdateError("The published update has an invalid checksum")
    expected = parts[0].lower()
    h = hashlib.sha256()
    with open(zip_path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    if h.hexdigest() != expected:
        raise UpdateError("The downloaded update is damaged (fingerprint doesn't match) — try again")
    out = os.path.join(workdir, "package")
    shutil.rmtree(out, ignore_errors=True)
    with zipfile.ZipFile(zip_path) as z:
        for name in z.namelist():                     # never write outside the folder
            if name.startswith(("/", "\\")) or ".." in name.replace("\\", "/").split("/"):
                raise UpdateError("The update contains an unsafe file name")
        z.extractall(out)
    pkg = os.path.join(out, "StarRenewals")
    if not os.path.exists(os.path.join(pkg, *installer_path())):
        raise UpdateError("The update is missing its installer")
    try:
        with open(os.path.join(pkg, "VERSION.txt"), encoding="utf-8") as f:
            versions = [word for word in f.read().split() if VERSION_RE.fullmatch(word)]
    except OSError as e:
        raise UpdateError("The update is missing its version file") from e
    if versions != [release["version"]]:
        raise UpdateError("The package version does not match the published version")
    if not os.path.isfile(os.path.join(pkg, "frontend", "dist", "index.html")):
        raise UpdateError("The update is missing its built dashboard")
    return pkg


def installer_path() -> tuple:
    return ("mac", "install.sh") if sys.platform == "darwin" else ("windows", "install.ps1")


def run_installer(pkg: str):
    """Start the new version's installer in automatic mode, in its own window. It stops this app,
    installs, and opens the dashboard again — so this process may end any moment after."""
    if sys.platform == "darwin":
        # a .command file opens in its own Terminal window, so progress and errors can be seen
        script = os.path.join(pkg, "Run update.command")
        with open(script, "w", encoding="utf-8") as f:
            f.write('#!/bin/bash\nbash "%s" --auto\n' % os.path.join(pkg, "mac", "install.sh").replace('"', '\\"'))
        os.chmod(script, 0o700)
        subprocess.Popen(["open", script], close_fds=True, start_new_session=True)
        return
    if sys.platform != "win32":
        raise UpdateError("Automatic install is for the Windows and Mac desktop versions")
    subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                      os.path.join(pkg, "windows", "install.ps1"), "-Auto"],
                     cwd=pkg, creationflags=subprocess.CREATE_NEW_CONSOLE, close_fds=True)
