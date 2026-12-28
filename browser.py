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

from config import PROFILES_DIR, CHROME_BINARY, HEADLESS, DATA_DIR

DEFAULT_PORTS = {"portal": 9222, "whatsapp": 9223, "operator_whatsapp": 9224}   # operator_whatsapp: sends Dad's call-approval link
MAC_CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"


def port_for(name: str, port: int = 0) -> int:
    """The DevTools port: given, else PORTAL_PORT / WHATSAPP_PORT (set per advisor
    by the backend, so advisors' browsers never collide), else the default."""
    return port or int(os.environ.get(f"{name.upper()}_PORT", DEFAULT_PORTS[name]))


def cdp_url(name: str, port: int = 0) -> str:
    return f"http://127.0.0.1:{port_for(name, port)}"


def is_running(name: str, port: int = 0) -> bool:
    try:
        with urllib.request.urlopen(f"{cdp_url(name, port)}/json/version", timeout=1):
            return True
    except Exception:
        return False


def _windows_browsers() -> list:
    """Where Chrome (then Edge, which every Windows PC has) is installed on Windows."""
    roots = [os.environ.get(v, "") for v in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")]
    chrome = [os.path.join(r, "Google", "Chrome", "Application", "chrome.exe") for r in roots if r]
    edge = [os.path.join(r, "Microsoft", "Edge", "Application", "msedge.exe") for r in roots if r]
    return chrome + edge


def find_chrome() -> str:
    """CHROME_BINARY if set, else Google Chrome / Chromium (Edge on Windows), else Playwright's own Chromium."""
    if CHROME_BINARY:
        return CHROME_BINARY
    candidates = [MAC_CHROME] + (_windows_browsers() if sys.platform == "win32" else []) + \
                 [shutil.which(n) or "" for n in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser")]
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


def _close_gracefully(port: int) -> bool:
    """Ask Chrome to quit normally (like Cmd+Q) so it saves cookies — a fresh
    portal/WhatsApp login must survive. Returns True once Chrome has exited."""
    try:
        import json as _json
        from websockets.sync.client import connect
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=2) as r:
            ws_url = _json.loads(r.read())["webSocketDebuggerUrl"]
        with connect(ws_url, open_timeout=3) as ws:
            ws.send(_json.dumps({"id": 1, "method": "Browser.close"}))
    except Exception:
        pass
    for _ in range(40):              # up to ~10 s to write everything and exit
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=0.5):
                pass
        except Exception:
            return True
        time.sleep(0.25)
    return False


def _force_quit(port: int):
    """Last resort for a Chrome that won't close: end the processes started with this DevTools port."""
    try:
        if sys.platform == "win32":
            # PowerShell finds them by command line (Chrome and Edge alike); no extra tools needed
            script = ("Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match "
                      f"'remote-debugging-port={port}(\\s|$)' }} | "
                      "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }")
            subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                           capture_output=True, timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        else:
            subprocess.run(["pkill", "-f", f"remote-debugging-port={port} "], capture_output=True)
            subprocess.run(["pkill", "-f", f"remote-debugging-port={port}$"], capture_output=True)
    except (OSError, subprocess.SubprocessError):
        pass   # nothing more we can do; the next launch tries again


def stop(name: str, port: int = 0):
    """Close the Chrome on this job's port — gracefully first, force-quit only if it hangs."""
    port = port_for(name, port)
    if not is_running(name, port) or _close_gracefully(port):
        return
    _force_quit(port)
    for _ in range(20):
        if not is_running(name, port):
            return
        time.sleep(0.25)


def launch(name: str, port: int = 0, profile: str = "") -> subprocess.Popen:
    """Start Chrome for 'portal' or 'whatsapp' with its saved profile; returns once it answers."""
    port = port_for(name, port)
    stop(name, port)
    profile = profile or profile_dir(name)
    os.makedirs(profile, exist_ok=True)
    binary = find_chrome()
    args = [
        binary,
        f"--remote-debugging-port={port}",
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
    proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    for _ in range(80):
        if is_running(name, port):
            return proc
        if proc.poll() is not None:
            break
        time.sleep(0.25)
    raise RuntimeError(f"Chrome for {name} did not start ({binary})")


# ── Failure snapshots ─────────────────────────────────────────────────────────
SNAPSHOT_DIR = os.path.join(DATA_DIR, "snapshots")
KEEP_SNAPSHOTS = 30


def save_snapshot(page, label: str) -> str:
    """
    Save what the browser showed when something failed — a screenshot and the
    page's HTML — so a site change can be diagnosed without reproducing it.
    Kept in DATA_DIR/snapshots (newest 30). Never raises. Returns the base name.
    """
    try:
        os.makedirs(SNAPSHOT_DIR, exist_ok=True)
        name = f"{time.strftime('%Y-%m-%d_%H%M%S')}_{re.sub(r'[^a-z0-9]+', '-', label.lower()).strip('-')}"
        page.screenshot(path=os.path.join(SNAPSHOT_DIR, name + ".png"), timeout=10_000)
        with open(os.path.join(SNAPSHOT_DIR, name + ".html"), "w", encoding="utf-8") as f:
            f.write(f"<!-- {page.url} -->\n" + page.content())
        files = sorted(os.listdir(SNAPSHOT_DIR))
        for old in files[:max(0, len(files) - 2 * KEEP_SNAPSHOTS)]:
            os.remove(os.path.join(SNAPSHOT_DIR, old))
        print(f"  📸 Saved a snapshot of the page: {name}", flush=True)
        return name
    except Exception:
        return ""

