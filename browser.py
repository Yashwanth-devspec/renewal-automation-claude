"""
browser.py — starts the Chrome that the scraper (portal) and sender (WhatsApp) drive.

Works on a Mac (Google Chrome, for testing) and on the Linux server (Chromium,
optionally headless). Each job keeps its own persistent profile under
DATA_DIR/profiles/<name>, so the portal and WhatsApp stay logged in between
runs. Chrome gets a DevTools port so the scripts — and the dashboard's remote
screen, used for the portal OTP and the WhatsApp QR — attach to the same window.
"""
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request

from config import PROFILES_DIR, CHROME_BINARY, HEADLESS

PORTS = {"portal": 9222, "whatsapp": 9223}
MAC_CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"


def cdp_url(name: str) -> str:
    return f"http://127.0.0.1:{PORTS[name]}"


def is_running(name: str) -> bool:
    try:
        with urllib.request.urlopen(f"{cdp_url(name)}/json/version", timeout=1):
            return True
    except Exception:
        return False


def find_chrome() -> str:
    """CHROME_BINARY if set, else Google Chrome / Chromium, else Playwright's own Chromium."""
    if CHROME_BINARY:
        return CHROME_BINARY
    candidates = [MAC_CHROME] + [shutil.which(n) or "" for n in
                                 ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser")]
    for c in candidates:
        if c and os.path.exists(c):
            return c
    from playwright.sync_api import sync_playwright  # installed by `playwright install chromium`
    with sync_playwright() as p:
        path = p.chromium.executable_path
    if os.path.exists(path):
        return path
    raise FileNotFoundError("No Chrome/Chromium found — install Chrome, or run: playwright install chromium")


def _desktop_user_agent(binary: str) -> str:
    """A normal desktop user agent for headless mode — WhatsApp Web refuses 'HeadlessChrome'."""
    try:
        out = subprocess.run([binary, "--version"], capture_output=True, text=True, timeout=10).stdout
        version = re.search(r"(\d+\.\d+\.\d+\.\d+)", out).group(1)
    except Exception:
        version = "141.0.0.0"
    return (f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            f"(KHTML, like Gecko) Chrome/{version} Safari/537.36")


def profile_dir(name: str) -> str:
    """
    DATA_DIR/profiles/<name>, unless PORTAL_PROFILE_DIR / WHATSAPP_PROFILE_DIR
    points elsewhere — e.g. to share the Mac version's WhatsApp session while
    testing on the same Mac. Use the folder itself, never a copy: a copied
    WhatsApp session is a second device with the same identity and gets logged
    out. Chrome locks a profile folder, so two runs can't use it at once.
    """
    return os.environ.get(f"{name.upper()}_PROFILE_DIR") or os.path.join(PROFILES_DIR, name)


def stop(name: str):
    """Close a Chrome left running on this job's port."""
    subprocess.run(["pkill", "-f", f"remote-debugging-port={PORTS[name]}"], capture_output=True)
    for _ in range(20):
        if not is_running(name):
            return
        time.sleep(0.25)


def launch(name: str) -> subprocess.Popen:
    """Start Chrome for 'portal' or 'whatsapp' with its saved profile; returns once it answers."""
    stop(name)
    profile = profile_dir(name)
    os.makedirs(profile, exist_ok=True)
    binary = find_chrome()
    args = [
        binary,
        f"--remote-debugging-port={PORTS[name]}",
        f"--user-data-dir={profile}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-default-apps",
        "--disable-session-crashed-bubble",
        "--disable-infobars",
        "--window-size=1366,900",
    ]
    if HEADLESS:
        args += ["--headless=new", f"--user-agent={_desktop_user_agent(binary)}"]
    if sys.platform.startswith("linux"):
        args += ["--disable-dev-shm-usage"]          # small /dev/shm inside Docker
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            args += ["--no-sandbox"]                 # Chrome's sandbox can't run as root
    proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(80):
        if is_running(name):
            return proc
        if proc.poll() is not None:
            break
        time.sleep(0.25)
    raise RuntimeError(f"Chrome for {name} did not start ({binary})")
