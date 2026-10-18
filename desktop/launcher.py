"""
launcher.py — what the "Star Renewals" desktop icon runs (Windows and Mac).

Double-click → the dashboard opens in the browser. If the app is already
running it just opens the page again; otherwise it starts the app in the
background (no console window) and opens the page once it answers.

Everything the app saves (customers, PDFs, logins, settings) lives in the
user's app-data folder, outside the program folder, so installing an update
never touches it:
    Windows  %LOCALAPPDATA%\\StarRenewals\\data
    macOS    ~/Library/Application Support/StarRenewals/data
"""
import json
import os
import subprocess
import sys
import time
import urllib.request
import webbrowser

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = int(os.environ.get("STAR_RENEWALS_PORT", "8470"))   # its own port: never clashes with other local apps
URL = f"http://localhost:{PORT}"


def data_root() -> str:
    if os.environ.get("STAR_RENEWALS_HOME"):
        return os.environ["STAR_RENEWALS_HOME"]
    if sys.platform == "win32":
        return os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "StarRenewals")
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Application Support/StarRenewals")
    return os.path.expanduser("~/.local/share/StarRenewals")


def ours_running() -> bool:
    """Is OUR app answering on the port (not some other program)?"""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/auth/status", timeout=2) as r:
            return json.loads(r.read()).get("laptop") is True
    except Exception:
        return False


def tell(message: str):
    """Show a message — a Windows message box (there's no console), else print."""
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, message, "Star Renewals", 0x40)
            return
        except Exception:
            pass
    print(message)


def start_app(root: str) -> subprocess.Popen:
    data = os.path.join(root, "data")
    logs = os.path.join(root, "logs")
    os.makedirs(data, exist_ok=True)
    os.makedirs(logs, exist_ok=True)
    log_path = os.path.join(logs, "app.log")
    if os.path.exists(log_path) and os.path.getsize(log_path) > 5_000_000:   # keep the log small
        os.replace(log_path, log_path + ".1")
    env = os.environ.copy()
    env.update({
        "LAPTOP_MODE": "1",                 # one person, their own computer: no login page
        "HOST": "127.0.0.1",                # only this computer can open the dashboard
        "PORT": str(PORT),
        "DATA_DIR": data,
        "STAR_RENEWALS_HOME": root,         # where the update key lives (outside the program folder)
        "BACKUP_DIR": os.path.join(root, "backups"),
        "HEADLESS": "0",                    # Chrome windows can be seen (they work in the background)
        "HEALTH_CHECK_TIME": "off",         # no automatic check: it would block Send right when the app opens
                                            # (runs stop safely if a website changed; "Check now" still works)
        "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8",
    })
    log = open(log_path, "a", encoding="utf-8")
    log.write(f"\n===== started {time.strftime('%Y-%m-%d %H:%M:%S')} =====\n")
    log.flush()
    kwargs = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True   # keeps running after this launcher exits
    return subprocess.Popen([sys.executable, os.path.join(APP_DIR, "backend", "main.py")],
                            cwd=APP_DIR, env=env, stdout=log, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL, **kwargs)


def main() -> int:
    if not ours_running():
        proc = start_app(data_root())
        for _ in range(120):                  # up to ~60 s on a slow laptop
            if ours_running():
                break
            if proc.poll() is not None:
                tell("Star Renewals could not start.\n\nSee the log in:\n" + os.path.join(data_root(), "logs", "app.log"))
                return 1
            time.sleep(0.5)
        else:
            tell("Star Renewals is taking long to start. Try the icon again in a minute.")
            return 1
    webbrowser.open(URL)
    return 0


if __name__ == "__main__":
    sys.exit(main())
