"""
main.py — Star Health Renewal Automation backend (multi-advisor).

Each advisor has a private workspace — DATA_DIR/advisors/<id>/ with their own
renewals.csv, renewal PDFs, send history, settings and logged-in portal /
WhatsApp browser sessions — plus their own live run state and their own Chrome
ports, so several advisors can run at the same time. An advisor's login only
ever reaches their own workspace; the admin chooses which advisor to view
(X-Advisor header, or ?advisor= on the live stream).
"""
import os
import sys
import csv
import re
import glob
import hashlib
import json
import threading
import subprocess
import asyncio
import io
import time
import zipfile
import shutil
import secrets
import ipaddress
import pandas as pd
from datetime import datetime, timezone
from urllib.parse import urlparse
from pydantic import BaseModel, Field
from typing import List, Optional
from fastapi import FastAPI, Request, HTTPException, Response, Depends, UploadFile, File
from fastapi.responses import StreamingResponse, JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE_DIR)
import config                      # noqa: E402  defaults; DATA_DIR here is the server-wide root
import browser as chrome           # noqa: E402  shared Chrome launcher
import accounts                    # noqa: E402  who can log in
import auth                        # noqa: E402  session cookie
import screen                      # noqa: E402  remote screen (portal OTP, WhatsApp QR)
import sites                       # noqa: E402  everything specific to the two websites
import backup                      # noqa: E402  encrypted backups of DATA_DIR
import customers                   # noqa: E402  the customer book (policies, renewals, mobiles)
import birthday_card               # noqa: E402  birthday wishes: card designs and captions
import sync                        # noqa: E402  one customer register on every computer (Google Drive)
import voice                       # noqa: E402  voice calling: the cloud helper's laptop side
import updater                     # noqa: E402  automatic updates of the desktop install
import run_diagnostics as diagnostics  # local, privacy-safe automation issue reports
from fileutil import safe_replace, keep_awake   # noqa: E402  Windows-safe saving, no sleep mid-run
from bundle_utils import generate_print_bundle, get_bundle_filename
from portfolio_generator import generate_portfolio_html, render_portfolio_pdf, generate_portfolio_excel

PHASE1_SCRIPT = os.path.join(BASE_DIR, "phase1_scraper.py")
PHASE2_SCRIPT = os.path.join(BASE_DIR, "phase2_whatsapp.py")
BIRTHDAY_SCRIPT = os.path.join(BASE_DIR, "phase3_birthdays.py")
SCHEDULES_SCRIPT = os.path.join(BASE_DIR, "phase4_schedules.py")
DAD_LINK_SCRIPT = os.path.join(BASE_DIR, "phase5_dad_link.py")
HEALTH_SCRIPT = os.path.join(BASE_DIR, "health_check.py")
HEALTH_CHECK_TIME = os.environ.get("HEALTH_CHECK_TIME", "08:00")   # daily, server time (Asia/Kolkata in Docker)
BACKUP_TIME = os.environ.get("BACKUP_TIME", "02:30")               # nightly encrypted backup, server time
DASHBOARD_DIR = os.path.join(BASE_DIR, "frontend", "dist")  # built by `npm run build`
ADVISORS_DIR = os.path.join(config.DATA_DIR, "advisors")
SCREEN_URLS = {"portal": sites.PORTAL_URL, "whatsapp": sites.WHATSAPP_URL,
               "operator_whatsapp": sites.WHATSAPP_URL}   # the operator's own WhatsApp: sends Dad's call link
BASE_PORT = 9300                   # advisor in slot N gets ports 9300+2N (portal) and 9301+2N (WhatsApp)
MAX_LOG_LINES = 2000
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)   # Windows: no console window flashing up per run

# No /docs, /redoc or /openapi.json — they would describe every endpoint to anyone, without a login
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

# Development only: the Vite dev server (localhost:5173) calls the backend on another port.
# On the server (COOKIE_SECURE=1) the dashboard comes from the same address, so no
# other site is ever allowed to call the API with an advisor's login.
DEV_ORIGIN_RE = re.compile(r"https?://(localhost|127\.0\.0\.1)(:\d+)?")

# Laptop mode (the Windows/Mac desktop install): one person, their own computer.
# The dashboard opens without a login — but only for requests from this computer
# that are addressed to localhost (blocks other machines and DNS-rebinding tricks).
LAPTOP_MODE = os.environ.get("LAPTOP_MODE", "0") == "1"
LAPTOP_ID = "me"
LOCAL_HOSTS = re.compile(r"^(localhost|127\.0\.0\.1|\[::1\])(:\d+)?$")

if not auth.COOKIE_SECURE and not LAPTOP_MODE:
    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=DEV_ORIGIN_RE.pattern,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["Content-Disposition", "X-Bundle-Page-Count"],  # lets the UI read the download file name and count
    )


# ── One advisor's workspace: files, browsers and live run state ──────────────
class Workspace:
    def __init__(self, uid: str):
        self.id = uid
        self.dir = os.path.join(ADVISORS_DIR, uid)
        os.makedirs(self.dir, exist_ok=True)
        self.csv = os.path.join(self.dir, "renewals.csv")
        self.history = os.path.join(self.dir, "sent_history.csv")
        self.settings_path = os.path.join(self.dir, "settings.json")
        self.stop_flag = os.path.join(self.dir, ".stop_requested")
        self.connections_path = os.path.join(self.dir, "connections.json")
        self.health_path = os.path.join(self.dir, "health.json")
        self.snapshot_dir = os.path.join(self.dir, "snapshots")
        self.book_db = os.path.join(self.dir, "customers.db")        # the customer book
        self.book_csv = os.path.join(self.dir, "book_scrape.csv")    # a "book" scrape's own list
        self.checking = False                # the daily health check is running (runs wait for it)
        # live run state — the single source of truth for this advisor's dashboard
        self.running = False
        self.stop_requested = False
        self.current_proc = None
        self.phase = None            # "scrape" | "send" while running
        self.mode = None             # "notice" | "reminder" | "grace"
        self.started_at = None
        self.progress = {"done": 0, "total": 0}
        self.last_event = None       # how the last phase ended (see finish)
        self.attention = None        # {"screen", "reason"} while the portal / WhatsApp waits for a person
        self.event_seq = 0
        self.logs = []               # [{"id", "tag", "text"}], newest last
        self.last_error = ""         # the running script's latest "❌ …" line — the real reason a run failed
        self.issue_path = os.path.join(self.dir, "run_issues.json")
        self.issues = diagnostics.read_issues(self.issue_path)
        self.issue_lock = threading.Lock()
        self.run_diagnostic = diagnostics.RunDiagnostic()
        self.retry_info = None
        self.run_id = ""
        self.log_seq = 0
        self.lock = threading.Lock()
        self.start_lock = threading.Lock()   # "is it running?" + "start" as one step (two people, one workspace)
        self._caches = {}
        self.screen_seen = {}                # name → last time the dashboard showed that screen
        # Last known state of this advisor's logins: whatsapp linked/unlinked, portal logged_in/logged_out
        try:
            with open(self.connections_path, encoding="utf-8") as f:
                self.connections = json.load(f)
        except (FileNotFoundError, ValueError):
            self.connections = {"whatsapp": {"state": "unknown", "checked_at": ""},
                                "portal": {"state": "unknown", "checked_at": ""}}

    def set_connection(self, name: str, state: str, expires: str = ""):
        """Remember what we last saw (only real answers — 'unknown' never overwrites).
        expires: until when the portal login is valid (its token cookie lasts ~7 days)."""
        if state not in ("linked", "unlinked", "logged_in", "logged_out"):
            return
        current = self.connections.get(name, {})
        expires = expires if state == "logged_in" else ""
        if current.get("state") == state and current.get("checked_at") and (not expires or current.get("expires") == expires):
            return
        self.connections[name] = {"state": state, "checked_at": datetime.now().isoformat(timespec="seconds"),
                                  **({"expires": expires or current.get("expires", "")} if state == "logged_in" else {})}
        tmp = self.connections_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.connections, f)
        safe_replace(tmp, self.connections_path)

    # Chrome: own ports and session folders per advisor
    def port(self, name: str) -> int:
        slot = (accounts.get(self.id) or {}).get("slot") or 0
        if name == "operator_whatsapp":
            return BASE_PORT + 100 + slot          # outside the portal/WhatsApp pairs
        return BASE_PORT + 2 * slot + (0 if name == "portal" else 1)

    def profile(self, name: str) -> str:
        # e.g. WHATSAPP_PROFILE_DIR_SHIVA — reuse an existing session folder while testing on a Mac
        return (os.environ.get(f"{name.upper()}_PROFILE_DIR_{self.id.upper()}")
                or os.path.join(self.dir, "profiles", name))

    def script_env(self, **extra) -> dict:
        """Environment for phase 1/2: everything points at this advisor's folder and ports."""
        env = os.environ.copy()
        # PYTHONUTF8/PYTHONIOENCODING: the scripts' log has emoji and ₹ — Windows' default
        # console encoding can't write them and the script would crash on its first line
        env.update({"DATA_DIR": self.dir, "PYTHONUNBUFFERED": "1", "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8",
                    "PORTAL_PORT": str(self.port("portal")), "WHATSAPP_PORT": str(self.port("whatsapp")),
                    "PORTAL_PROFILE_DIR": self.profile("portal"), "WHATSAPP_PROFILE_DIR": self.profile("whatsapp"),
                    "OPERATOR_WHATSAPP_PORT": str(self.port("operator_whatsapp")),
                    "OPERATOR_WHATSAPP_PROFILE_DIR": self.profile("operator_whatsapp")})
        env.update({k: str(v) for k, v in extra.items()})
        return env

    def uses(self, name: str) -> bool:
        """Is the running phase driving this browser?"""
        return self.running and ((name == "portal" and self.phase == "scrape") or (name == "whatsapp" and self.phase == "send")
                                 or (name == "operator_whatsapp" and self.phase == "dadlink"))

    def cached(self, key: str, path: str, compute):
        """compute() again only when the file at path changes."""
        try:
            version = os.path.getmtime(path)
        except OSError:
            version = 0.0
        hit = self._caches.get(key)
        if hit and hit[0] == version:
            return hit[1]
        value = compute()
        self._caches[key] = (version, value)
        return value


_workspaces: dict = {}
_ws_lock = threading.Lock()

def get_workspace(uid: str) -> Workspace:
    with _ws_lock:
        if uid not in _workspaces:
            _workspaces[uid] = Workspace(uid)
        return _workspaces[uid]


# ── Log + run lifecycle ──────────────────────────────────────────────────────
def log_append(ws: Workspace, msg: str, tag: str = "dim"):
    ts = datetime.now().strftime("%H:%M:%S")
    with ws.lock:
        ws.log_seq += 1
        ws.logs.append({"id": ws.log_seq, "tag": tag, "text": f"[{ts}]  {msg}"})
        del ws.logs[:-MAX_LOG_LINES]


def try_begin(ws: Workspace, phase: str, mode: str) -> bool:
    """Start a phase unless one is already running — atomically, so two clicks
    (e.g. the advisor and the admin at the same moment) can't start two runs."""
    with ws.start_lock:
        if ws.running or ws.checking or (LAPTOP_MODE and UPDATE["installing"]):
            return False
        begin(ws, phase, mode)
        return True


def begin(ws: Workspace, phase: str, mode: str):
    if os.path.exists(ws.stop_flag):
        os.remove(ws.stop_flag)
    ws.running, ws.stop_requested = True, False
    ws.phase, ws.mode = phase, mode
    ws.started_at = datetime.now().isoformat(timespec="seconds")
    ws.progress = {"done": 0, "total": 0}
    ws.attention = None
    ws.last_error = ""
    ws.run_diagnostic = diagnostics.RunDiagnostic()
    ws.retry_info = None
    ws.run_id = secrets.token_hex(8)


def finish(ws: Workspace, kind: str, message: str, **extra):
    """
    End the current phase. kind: scrape_done | grace_done | send_done | failed | stopped.
    The UI reacts to a new last_event (e.g. opens the review screen after scrape_done).
    """
    ws.event_seq += 1
    ws.last_event = {"id": ws.event_seq, "type": kind, "mode": ws.mode, "phase": ws.phase,
                     "message": message, "at": datetime.now().isoformat(timespec="seconds"), **extra}
    operation = (ws.phase, ws.mode)
    if operation in diagnostics.OPERATIONS and kind != "stopped":
        with ws.issue_lock:
            previous = ws.issues
            ws.issues = [i for i in previous if (i["phase"], i["mode"]) != operation]
            if kind in ("failed", "partial"):
                ws.issues.insert(0, ws.run_diagnostic.issue(*operation, kind, updater.current_version(),
                                                         extra, ws.retry_info))
            if ws.issues != previous:
                try:
                    diagnostics.save_issues(ws.issue_path, ws.issues)
                except OSError:
                    log_append(ws, "⚠ Could not save the local diagnostic report.", "warn")
    ws.running, ws.phase, ws.current_proc, ws.attention = False, None, None, None
    if LAPTOP_MODE:                     # share what this run scraped/sent with the other computers
        threading.Thread(target=run_sync, args=(ws, "after the run"), daemon=True).start()


def launch_worker(ws: Workspace, worker):
    """An unexpected Python exception must not leave the dashboard stuck on Running."""
    run_id = ws.run_id

    def guarded():
        try:
            worker()
        except Exception as exc:
            if ws.running and ws.run_id == run_id:
                import traceback
                for line in traceback.format_exc().splitlines():
                    ws.run_diagnostic.observe(line)
                    log_append(ws, line, "err")
                ws.run_diagnostic.set_exception(type(exc).__name__)
                finish(ws, "stopped" if ws.stop_requested else "failed",
                       "Run stopped." if ws.stop_requested else "Unexpected error — saved work is kept. Copy diagnostics.")

    threading.Thread(target=guarded, daemon=True).start()


_RE_CARD = re.compile(r"Processing card #(\d+)")
_RE_LOGIN_UNTIL = re.compile(r"Portal login valid until (\S+)")
_RE_SEND = re.compile(r"→ \[(\d+)/(\d+)\]")

def track_progress(ws: Workspace, line: str):
    """Progress and 'needs a person' steps, read from the scripts' own log lines."""
    if "ACTION REQUIRED — Please log in to Star Health portal" in line:
        ws.attention = {"screen": "portal",
                        "reason": "The Star Health portal needs you to log in (user ID, OTP, security question)."}
        ws.set_connection("portal", "logged_out")
    elif "ACTION REQUIRED — Please select the Renewed date filter" in line:
        retry = ws.retry_info or {}
        period = f" ({retry['from_date']} to {retry['to_date']})" if retry.get("from_date") and retry.get("to_date") else ""
        ws.attention = {"screen": "portal",
                        "reason": f"Select the requested Renewed date range{period} in the portal's right-side filter, then Apply."}
    elif "Renewed filter assistance ended" in line or "Selected Renewed filter:" in line:
        ws.attention = None
    elif "WhatsApp needs linking" in line:
        ws.attention = {"screen": "whatsapp", "reason": "WhatsApp needs linking — scan the QR code with your phone."}
        ws.set_connection("whatsapp", "unlinked")
    elif "Login detected" in line or "Renewals page loaded" in line:
        ws.attention = None
        ws.set_connection("portal", "logged_in")
    elif "WhatsApp Web ready" in line:
        ws.attention = None
        ws.set_connection("whatsapp", "linked")
    m = _RE_LOGIN_UNTIL.search(line)
    if m:
        ws.set_connection("portal", "logged_in", m.group(1))
    m = _RE_CARD.search(line)
    if m:
        ws.progress = {"done": int(m.group(1)), "total": 0}
        return
    m = _RE_SEND.search(line)
    if m:
        ws.progress = {"done": int(m.group(1)), "total": int(m.group(2))}


def _tag_for(line):
    ll = line.lower()
    if any(w in ll for w in ("✓", "done", "sent", "saved", "success", "✅")): return "ok"
    if any(w in ll for w in ("⚠", "warn", "retry", "skip", "~")): return "warn"
    if any(w in ll for w in ("❌", "error", "fail", "exception")): return "err"
    return "dim"


def run_script(ws: Workspace, path: str, env: dict) -> bool:
    try:
        ws.current_proc = subprocess.Popen([sys.executable, path], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                           encoding="utf-8", errors="replace", bufsize=1, env=env, cwd=BASE_DIR,
                                           creationflags=NO_WINDOW)
        with keep_awake():   # a laptop must not fall asleep mid-run (servers don't sleep)
            for line in ws.current_proc.stdout:
                line = line.rstrip()
                if line:
                    if ws.run_diagnostic.observe(line):
                        if ws.run_diagnostic.result.get("kind") == "schedule_fetch":
                            ws.progress = {"done": ws.run_diagnostic.result["inspected"], "total": 0}
                        continue
                    if "❌" in line:
                        ws.last_error = re.sub(r"^\[\d\d:\d\d:\d\d\]\s*", "", line).replace("❌", "").strip()
                    track_progress(ws, line)
                    log_append(ws, line, _tag_for(line))
            ws.current_proc.wait()
        ws.current_proc.stdout.close()
        ws.run_diagnostic.exit_code = ws.current_proc.returncode
        ok = ws.current_proc.returncode == 0
        ws.current_proc = None
        return ok
    except Exception as ex:
        ws.run_diagnostic.set_exception(type(ex).__name__)
        proc = ws.current_proc
        if proc is not None:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
            if proc.stdout:
                proc.stdout.close()
            ws.run_diagnostic.exit_code = proc.returncode
        ws.current_proc = None
        if not ws.stop_requested:
            log_append(ws, f"Error: {ex}", "err")
        return False


# ── Daily health check: is the automation still working with today's sites? ──
def read_health(ws: Workspace) -> dict:
    def compute():
        try:
            with open(ws.health_path, encoding="utf-8") as f:
                return json.load(f)
        except (FileNotFoundError, ValueError):
            return {}
    return ws.cached("health", ws.health_path, compute)


def snapshots(ws: Workspace) -> list:
    """Failure snapshots (screenshot + page), newest first."""
    try:
        names = {f.rsplit(".", 1)[0] for f in os.listdir(ws.snapshot_dir) if f.endswith((".png", ".html"))}
    except FileNotFoundError:
        return []
    return sorted(names, reverse=True)


def run_health_check(ws: Workspace, why: str) -> bool:
    """Run health_check.py for this advisor (blocking). False if a run/check is already going."""
    with ws.start_lock:
        if ws.running or ws.checking or (LAPTOP_MODE and UPDATE["installing"]):
            return False
        ws.checking = True
    try:
        view = connections_view(ws)
        parts = [n for n in ("portal", "whatsapp") if view[n]["state"] != "not_setup"]
        before = set(snapshots(ws))
        log_append(ws, f"=== {why}: checking the portal and WhatsApp still work (nothing is sent) ===")
        env = ws.script_env(HEALTH_PARTS=",".join(parts))
        proc = subprocess.Popen([sys.executable, HEALTH_SCRIPT], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                encoding="utf-8", errors="replace", bufsize=1, env=env, cwd=BASE_DIR,
                                           creationflags=NO_WINDOW)
        result = {}
        for line in proc.stdout:
            line = line.rstrip()
            if line.startswith("HEALTH_RESULT "):
                result = json.loads(line[len("HEALTH_RESULT "):])
            elif line:
                log_append(ws, line, _tag_for(line))
        proc.wait()
        proc.stdout.close()
        if not result:
            result = {n: {"status": "broken", "message": "The check itself crashed — see the log."} for n in ("portal", "whatsapp")}
        # what the check saw also tells us the login state
        if result.get("portal", {}).get("status") == "ok":
            ws.set_connection("portal", "logged_in")
        elif result.get("portal", {}).get("status") == "needs_login":
            ws.set_connection("portal", "logged_out")
        if result.get("whatsapp", {}).get("status") == "ok":
            ws.set_connection("whatsapp", "linked")
        elif result.get("whatsapp", {}).get("status") == "needs_link":
            ws.set_connection("whatsapp", "unlinked")
        statuses = [r["status"] for r in result.values()]
        overall = "broken" if "broken" in statuses else "attention" if {"needs_login", "needs_link"} & set(statuses) else "ok"
        health = {"at": datetime.now().isoformat(timespec="seconds"), "why": why, "overall": overall,
                  "parts": result, "snapshots": sorted(set(snapshots(ws)) - before, reverse=True)}
        tmp = ws.health_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(health, f)
        safe_replace(tmp, ws.health_path)
        log_append(ws, {"ok": "✅ Check passed — everything works.",
                        "attention": "⚠️  Check: a login needs renewing (see the dashboard).",
                        "broken": "❌ Check found a problem — a website may have changed (see the dashboard)."}[overall],
                   {"ok": "ok", "attention": "warn", "broken": "err"}[overall])
        return True
    finally:
        ws.checking = False


async def _daily_health_checks():
    """Every day at HEALTH_CHECK_TIME, check each advisor once (one at a time, to spare memory).
    An advisor who is running something or has a screen open is retried a minute later."""
    while True:
        await asyncio.sleep(60)
        now = datetime.now()
        if HEALTH_CHECK_TIME == "off" or now.strftime("%H:%M") < HEALTH_CHECK_TIME:
            continue
        today = now.strftime("%Y-%m-%d")
        for a in accounts.advisors():
            ws = get_workspace(a["id"])
            if read_health(ws).get("at", "").startswith(today) or ws._caches.get("health_tried") == today:
                continue
            view = connections_view(ws)
            if all(view[n]["state"] == "not_setup" for n in ("portal", "whatsapp")):
                continue                                   # nothing set up yet — nothing to check
            if ws.running or ws.checking or any(time.time() - t < SCREEN_IDLE_SECONDS for t in ws.screen_seen.values()):
                continue                                   # busy — try again next minute
            ws._caches["health_tried"] = today
            await asyncio.to_thread(run_health_check, ws, "Daily check")


async def _nightly_backups():
    """One encrypted backup a day at BACKUP_TIME (or later that day, e.g. after a restart).
    Failures are recorded in the backup status, which the admin page shows."""
    tried = ""
    while True:
        await asyncio.sleep(60)
        now = datetime.now()
        today = now.strftime("%Y-%m-%d")
        if not backup.enabled() or now.strftime("%H:%M") < BACKUP_TIME or tried == today:
            continue
        if backup.status().get("last_ok", "").startswith(today):
            continue
        tried = today
        try:
            await asyncio.to_thread(backup.make_backup, "Nightly backup")
        except backup.BackupError as e:
            print(f"[backup] {e}", flush=True)


# ── Settings: config.py defaults + this advisor's settings.json ──────────────
def settings(ws: Workspace) -> dict:
    def compute():
        values = {k: getattr(config, k) for k in config.EDITABLE_SETTINGS}
        try:
            with open(ws.settings_path, encoding="utf-8") as f:
                saved = json.load(f)
            values.update({k: config.upgrade_setting(k, v) for k, v in saved.items() if k in config.EDITABLE_SETTINGS})
        except (FileNotFoundError, ValueError):
            pass
        return values
    return ws.cached("settings", ws.settings_path, compute)


def ten_digits(number: str, field: str) -> str:
    """'+91 98765-43210' / '919876543210' / '9876543210' → '9876543210'; '' stays ''.
    Anything else is refused with a clear message."""
    digits = re.sub(r"\D", "", number or "")
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    if digits and len(digits) != 10:
        raise HTTPException(status_code=400, detail=f"{field} must be a 10-digit mobile number")
    return digits


TEMPLATE_FIELDS = ("name", "policy_no", "expiry_date", "due_date", "due_in", "premium", "product_type", "sum_insured",
                   "advisor_name", "advisor_title", "advisor_company", "advisor_phone")
CAPTION_LIMIT = 1024   # WhatsApp's limit for a document caption (the renewal notice message)


def template_problem(template: str, label: str, limit: int = 0) -> str:
    """Why this message template would fail for every customer — or '' if it's fine."""
    # long-ish sample values, so the length check is realistic
    sample = {k: "X" * 20 for k in TEMPLATE_FIELDS}
    try:
        text = template.format(**sample)
    except KeyError as e:
        return (f"{label}: {{{e.args[0]}}} isn't a field. Use one of: "
                + ", ".join("{" + f + "}" for f in TEMPLATE_FIELDS))
    except (ValueError, IndexError):
        return f"{label}: a stray {{ or }} — remove it (only fields like {{name}} may use braces)"
    if limit and len(text) > limit:
        return f"{label} is too long for WhatsApp ({len(text)} of {limit} characters) — please shorten it"
    return ""


def save_settings(ws: Workspace, values: dict):
    saved = {}
    if os.path.exists(ws.settings_path):
        with open(ws.settings_path, encoding="utf-8") as f:
            saved = json.load(f)
    saved.update({k: v for k, v in values.items() if k in config.EDITABLE_SETTINGS})
    tmp = ws.settings_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(saved, f, ensure_ascii=False, indent=1)
    safe_replace(tmp, ws.settings_path)


# ── CSV helpers ──────────────────────────────────────────────────────────────
def _run_label(rows) -> str:
    """Which button produced renewals.csv — read from the flags phase 1 writes."""
    def has(col):
        return any(str(r.get(col) or "").strip() for r in rows)
    if has("reminder_sent"): return "Reminder"
    if has("notice_sent"):   return "Renewal"
    if has("grace_expiry"):  return "Grace"
    return "Renewals"


def _clean_str(val) -> str:
    """Strip Excel formula wrapper (='...', ="..."), apostrophes, or quotes, keeping pure numbers/text."""
    if val is None or pd.isna(val):
        return ""
    s = str(val).strip()
    if s.startswith('="') and s.endswith('"'):
        return s[2:-1].strip()
    if s.startswith("='") and s.endswith("'"):
        return s[2:-1].strip()
    if s.startswith('"') and s.endswith('"'):
        return s[1:-1].strip()
    if s.startswith("'") and s.endswith("'"):
        return s[1:-1].strip()
    if s.startswith("'"):
        return s[1:].strip()
    return s


def read_rows(ws: Workspace) -> list:
    try:
        with open(ws.csv, newline="", encoding="utf-8") as f:
            return [{k: _clean_str(v) for k, v in r.items()} for r in csv.DictReader(f)]
    except Exception:
        return []


def csv_summary(ws: Workspace) -> dict:
    """Counts shown on the dashboard — recomputed only when renewals.csv changes."""
    def compute():
        rows = read_rows(ws)
        notices = reminders = pending = sent = not_sent = 0
        for row in rows:
            nv = str(row.get("notice_sent", "") or "").strip().lower()
            rv = str(row.get("reminder_sent", "") or "").strip().lower()
            notices += nv == "yes"
            reminders += rv == "yes"
            pending += "no" in (nv, rv)          # "No" = still to send in this run's mode
            st = (row.get("send_status") or "").strip()
            if st == "Sent": sent += 1
            elif st: not_sent += 1
        pend_mode = "reminder" if any((r.get("reminder_sent") or "").strip().lower() == "no" for r in rows) else "notice"
        flag = "reminder_sent" if pend_mode == "reminder" else "notice_sent"
        scraped = [r.get("scraped_at") or "" for r in rows if (r.get(flag) or "").strip().lower() == "no"]
        try:
            version = os.path.getmtime(ws.csv)
        except OSError:
            version = 0.0
        return {"total": len(rows), "notices": notices, "reminders": reminders, "pending": pending,
                "sent": sent, "not_sent": not_sent, "run_label": _run_label(rows) if rows else "",
                "scraped_at": max((r.get("scraped_at") or "" for r in rows), default=""),
                "pending_mode": pend_mode, "pending_scraped_at": max(scraped, default=""), "version": version}
    return ws.cached("summary", ws.csv, compute)


def sent_history(ws: Workspace) -> dict:
    """{(mode, policy_no, expiry_date): sent_at} for every real send so far."""
    def compute():
        value = {}
        try:
            with open(ws.history, newline="", encoding="utf-8") as f:
                for r in csv.DictReader(f):
                    mode_k = _clean_str(r.get("mode", "")).lower()
                    pol_k = _clean_str(r.get("policy_no", ""))
                    exp_k = _clean_str(r.get("expiry_date", ""))
                    value[(mode_k, pol_k, exp_k)] = r["sent_at"]
        except FileNotFoundError:
            pass
        return value
    return ws.cached("history", ws.history, compute)


def connections_view(ws: Workspace) -> dict:
    """Connection states for the dashboard; a never-used browser profile means 'not set up yet'."""
    view = {}
    for name in SCREEN_URLS:
        c = dict(ws.connections.get(name) or {"state": "unknown", "checked_at": ""})
        profile = ws.profile(name)
        if c.get("state") == "unknown" and not (os.path.isdir(profile) and os.listdir(profile)):
            c["state"] = "not_setup"
        view[name] = c
    return view


def advisor_info(ws: Workspace) -> dict:
    acc = accounts.get(ws.id) or {}
    return {"id": ws.id, "name": acc.get("name", ws.id)}


def _show_phone(number) -> str:
    digits = re.sub(r"\D", "", str(number or ""))[-10:]
    return f"+91 {digits[:5]} {digits[5:]}" if len(digits) == 10 else ""


SCREENS_TTL = 3.0

def screens_open(ws: Workspace) -> dict:
    """Is each browser open? Asking Chrome can take up to a second (on Windows even when
    it's simply closed), and the live stream asks 5× a second — so remember it briefly."""
    hit = ws._caches.get("screens")
    if hit and time.time() - hit[0] < SCREENS_TTL:
        return hit[1]
    value = {name: chrome.is_running(name, ws.port(name)) for name in SCREEN_URLS}
    ws._caches["screens"] = (time.time(), value)
    return value


# ── Automatic updates (laptop install only) ─────────────────────────────────
UPDATE_HOME = os.environ.get("STAR_RENEWALS_HOME") or os.path.dirname(os.path.abspath(config.DATA_DIR))
UPDATE = {"current": updater.current_version(), "latest": "", "notes": "", "error": "", "checked_at": "",
          "installing": False}


def check_for_update() -> dict:
    key = updater.read_key(UPDATE_HOME)
    if not key:
        UPDATE.update(error="", latest="", notes="")
        return UPDATE
    try:
        rel = updater.latest_release(key)
        UPDATE.update(latest=rel["version"], notes=rel["notes"], error="")
    except updater.UpdateError as e:
        UPDATE.update(error=str(e), latest="", notes="")
    except Exception:
        UPDATE.update(error="Could not check GitHub — try again", latest="", notes="")
    UPDATE["checked_at"] = datetime.now().isoformat(timespec="seconds")
    return UPDATE


def update_view() -> dict:
    return {"current": UPDATE["current"] or "development copy", "latest": UPDATE["latest"],
            "available": not UPDATE["error"] and updater.is_newer(UPDATE["latest"], UPDATE["current"]), "notes": UPDATE["notes"],
            "source_copy": not bool(UPDATE["current"]),
            "error": UPDATE["error"], "checked_at": UPDATE["checked_at"], "installing": UPDATE["installing"],
            "configured": bool(updater.read_key(UPDATE_HOME))}


async def _update_checks():
    """Laptop install: look for a new version shortly after start, then every 12 hours."""
    await asyncio.sleep(20)
    while True:
        await asyncio.to_thread(check_for_update)
        await asyncio.sleep(12 * 3600)


def status(ws: Workspace) -> dict:
    """Everything one advisor's dashboard needs, pushed by /api/events."""
    s = settings(ws)
    return {
        "running": ws.running, "phase": ws.phase, "mode": ws.mode,
        "started_at": ws.started_at, "progress": ws.progress,
        "stopping": ws.stop_requested and ws.running,
        "last_event": ws.last_event,
        "run_issues": list(ws.issues),
        "csv": csv_summary(ws),
        "safe_test_mode": bool(s["SAFE_TEST_MODE"]),
        "test_number": _show_phone(s["TEST_NUMBER"]),
        "attention": ws.attention,
        "screens": screens_open(ws),
        "connections": connections_view(ws),
        # first-time setup step 1: signature filled in, and a test number while in test mode
        "details_ready": bool(str(s["ADVISOR_NAME"]).strip() and len(re.sub(r"\D", "", str(s["ADVISOR_PHONE"]))) >= 10
                              and (not s["SAFE_TEST_MODE"] or _show_phone(s["TEST_NUMBER"]))),
        "advisor": advisor_info(ws),
        "checking": ws.checking,
        "health": read_health(ws),
        "update": update_view() if LAPTOP_MODE else None,
        "sync": sync_summary(ws) if LAPTOP_MODE else None,
    }


# ── Who is asking, and which workspace they may use ──────────────────────────
def is_local_request(request: Request) -> bool:
    peer = request.client.host if request.client else ""
    return peer in ("127.0.0.1", "::1") and bool(LOCAL_HOSTS.match(request.headers.get("host", "")))


def account_from_request(request: Request):
    """The logged-in account — None if not logged in, removed, or the password was changed since.
    In laptop mode, the computer's own user is always signed in (local requests only)."""
    if LAPTOP_MODE:
        return accounts.get(LAPTOP_ID) if is_local_request(request) else None
    parsed = auth.read_token(request.cookies.get(auth.COOKIE, ""))
    if not parsed:
        return None
    acc = accounts.get(parsed[0])
    return acc if acc and accounts.session_stamp(acc) == parsed[1] else None


def current_account(request: Request) -> dict:
    acc = account_from_request(request)
    if not acc:
        raise HTTPException(status_code=401, detail="Please log in")
    return acc


def workspace_for(request: Request) -> Workspace:
    """An advisor always gets their own workspace; the admin picks one (X-Advisor / ?advisor=)."""
    acc = current_account(request)
    if acc["role"] == "advisor":
        return get_workspace(acc["id"])
    target = (request.headers.get("x-advisor") or request.query_params.get("advisor") or "").lower()
    target_acc = accounts.get(target)
    if not target_acc or target_acc["role"] != "advisor":
        raise HTTPException(status_code=400, detail="Choose an advisor first")
    return get_workspace(target)


def require_admin(request: Request) -> dict:
    acc = current_account(request)
    if acc["role"] != "admin":
        raise HTTPException(status_code=403, detail="Admin only")
    return acc


OPEN_PATHS = {"/api/auth/login", "/api/auth/status", "/api/auth/logout"}

@app.middleware("http")
async def require_login(request: Request, call_next):
    path = request.url.path
    if path.startswith("/api/") and path not in OPEN_PATHS and request.method != "OPTIONS":
        if not account_from_request(request):
            return JSONResponse({"detail": "Please log in"}, status_code=401)
    return await call_next(request)


# Where Caddy can be: the Docker network / this machine (RFC 1918, loopback, IPv6 local)
PROXY_NETWORKS = [ipaddress.ip_network(n) for n in
                  ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8", "::1/128", "fc00::/7")]


def client_ip(request: Request) -> str:
    """
    The visitor's address. Behind Caddy the direct peer is Caddy (a private Docker
    address), which puts the real one last in X-Forwarded-For. That header is only
    believed from a private/loopback peer — anyone else could write anything in it
    to dodge the login limits.
    """
    peer = request.client.host if request.client else ""
    try:
        addr = ipaddress.ip_address(peer)
        behind_proxy = any(addr in net for net in PROXY_NETWORKS if addr.version == net.version)
    except ValueError:
        behind_proxy = False
    forwarded = request.headers.get("x-forwarded-for", "")
    if behind_proxy and forwarded:
        return forwarded.split(",")[-1].strip()[:64] or peer
    return peer


# The dashboard only loads its own files, plus the Inter font from Google Fonts.
CSP = ("default-src 'self'; script-src 'self'; "
       "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; "
       "img-src 'self' data: blob:; connect-src 'self'; object-src 'none'; base-uri 'self'; "
       "form-action 'self'; frame-ancestors 'none'")
SECURITY_HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Frame-Options": "DENY",                       # no embedding in another site (clickjacking)
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
}
if auth.COOKIE_SECURE:                               # served over HTTPS: browsers never use plain HTTP again
    SECURITY_HEADERS["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def same_site_origin(request: Request) -> bool:
    """A browser request that changes something must come from this dashboard itself."""
    origin = request.headers.get("origin")
    if not origin:                                   # not sent by a browser page (curl, tests)
        return True
    if urlparse(origin).netloc == request.headers.get("host", ""):
        return True
    return not auth.COOKIE_SECURE and not LAPTOP_MODE and bool(DEV_ORIGIN_RE.fullmatch(origin))


@app.middleware("http")
async def security_headers(request: Request, call_next):
    """Registered last, so it wraps everything — every response gets the headers, even errors."""
    if LAPTOP_MODE and not is_local_request(request):
        response = JSONResponse({"detail": "This dashboard only opens on this computer"}, status_code=403)
    elif request.method in UNSAFE_METHODS and request.url.path.startswith("/api/") and not same_site_origin(request):
        response = JSONResponse({"detail": "Request from another website refused"}, status_code=403)
    else:
        response = await call_next(request)
    for name, value in SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    path = request.url.path
    if path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"   # customer data never kept in a browser/proxy cache
    elif path.startswith("/assets/"):
        # file names carry a content hash: a new version has new names, so these can be kept
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    else:
        # the page itself: always ask for the current one — after an update the browser must not
        # keep showing the old dashboard from its cache
        response.headers["Cache-Control"] = "no-cache"
    return response


SCREEN_IDLE_SECONDS = 10 * 60

async def _close_idle_screens():
    """
    A remote screen whose dashboard tab was simply closed (no Done) would leave
    its Chrome running forever, using memory parallel runs need. Close any
    portal / WhatsApp browser that no run is using and nobody has looked at for
    10 minutes — including ones left over from before a server restart.
    """
    started = time.time()
    while True:
        await asyncio.sleep(60)
        for a in accounts.advisors():
            ws = get_workspace(a["id"])
            for name in SCREEN_URLS:
                last = ws.screen_seen.get(name, started)
                if (not ws.uses(name) and time.time() - last > SCREEN_IDLE_SECONDS
                        and chrome.is_running(name, ws.port(name))):
                    await asyncio.to_thread(chrome.stop, name, ws.port(name))
                    ws.screen_seen.pop(name, None)


@app.on_event("startup")
async def _startup():
    os.makedirs(ADVISORS_DIR, exist_ok=True)
    if LAPTOP_MODE:
        if accounts.get(LAPTOP_ID) is None:   # first start on this computer: its one user
            accounts.create(LAPTOP_ID, "You", secrets.token_urlsafe(24))
        asyncio.create_task(_update_checks())
        asyncio.create_task(_sync_loop())
    else:
        accounts.bootstrap_admin()
    asyncio.create_task(_close_idle_screens())
    asyncio.create_task(_daily_health_checks())
    asyncio.create_task(_nightly_backups())


@app.get("/health")
def health_check():
    return {"status": "ok"}


# ── Login ────────────────────────────────────────────────────────────────────
class LoginRequest(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=256)


def security_log(event: str, uid: str, ip: str):
    """One line per sign-in attempt in the server log (docker compose logs app)."""
    safe_uid = re.sub(r"[^a-z0-9_.@-]", "?", uid)[:40]
    print(f"[security] {datetime.now():%Y-%m-%d %H:%M:%S} {event} login={safe_uid} from={ip}", flush=True)


@app.post("/api/auth/login")
def login(req: LoginRequest, request: Request, response: Response):
    uid = req.username.strip().lower()
    ip = client_ip(request)
    wait = auth.blocked_for(ip, uid)
    if wait:
        security_log("blocked", uid, ip)
        minutes = max(1, -(-wait // 60))
        raise HTTPException(status_code=429, headers={"Retry-After": str(wait)},
                            detail=f"Too many wrong attempts — try again in {minutes} minute{'s' if minutes > 1 else ''}")
    if not accounts.verify(uid, req.password):
        auth.record_failure(ip, uid)
        security_log("failed", uid, ip)
        raise HTTPException(status_code=401, detail="Wrong name or password")
    auth.record_success(ip, uid)
    security_log("ok", uid, ip)
    response.set_cookie(auth.COOKIE, auth.make_token(uid, accounts.session_stamp(accounts.get(uid))), max_age=auth.MAX_AGE, httponly=True,
                        samesite="lax", secure=auth.COOKIE_SECURE)
    return {"status": "ok"}


@app.post("/api/auth/logout")
def logout(response: Response):
    response.delete_cookie(auth.COOKIE)
    return {"status": "ok"}


@app.get("/api/auth/status")
def auth_status(request: Request):
    acc = account_from_request(request)
    if not acc:
        return {"authenticated": False}
    out = {"authenticated": True, "user": acc["id"], "name": acc["name"], "role": acc["role"], "laptop": LAPTOP_MODE}
    if LAPTOP_MODE:   # show the name they set in Settings, not the internal account name
        out["name"] = str(settings(get_workspace(acc["id"]))["ADVISOR_NAME"]).strip() or "You"
    if acc["role"] == "admin":
        out["advisors"] = [{"id": a["id"], "name": a["name"]} for a in accounts.advisors()]
    return out


# ── Admin: manage advisors ───────────────────────────────────────────────────
class NewAdvisor(BaseModel):
    id: str
    name: str
    password: str
    phone: str = ""

@app.get("/api/admin/advisors")
def admin_list(admin: dict = Depends(require_admin)):
    out = []
    for a in accounts.advisors():
        ws = get_workspace(a["id"])
        s = status(ws)
        out.append({"id": a["id"], "name": a["name"], "phone": settings(ws)["ADVISOR_PHONE"],
                    "created": a.get("created"), "running": s["running"], "phase": s["phase"], "mode": s["mode"],
                    "progress": s["progress"], "attention": s["attention"], "last_event": s["last_event"],
                    "csv": {k: s["csv"][k] for k in ("total", "pending", "sent", "run_label")},
                    "safe_test_mode": s["safe_test_mode"], "screens": s["screens"],
                    "checking": s["checking"], "health": s["health"]})
    return {"advisors": out}


@app.post("/api/admin/advisors")
def admin_create(req: NewAdvisor, admin: dict = Depends(require_admin)):
    phone = ten_digits(req.phone, "Advisor phone")   # check before creating anything
    try:
        acc = accounts.create(req.id, req.name, req.password)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    ws = get_workspace(acc["id"])
    # Start them with their own name/number in the signature; test mode on until they're ready
    save_settings(ws, {"ADVISOR_NAME": acc["name"], "ADVISOR_PHONE": phone, "SAFE_TEST_MODE": True})
    return {"status": "ok", "id": acc["id"]}


class PasswordRequest(BaseModel):
    password: str

@app.post("/api/admin/advisors/{uid}/password")
def admin_password(uid: str, req: PasswordRequest, admin: dict = Depends(require_admin)):
    acc = accounts.get(uid)
    if not acc or acc["role"] != "advisor":
        raise HTTPException(status_code=404, detail="No such advisor")
    try:
        accounts.set_password(acc["id"], req.password)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"status": "ok"}


@app.delete("/api/admin/advisors/{uid}")
def admin_delete(uid: str, admin: dict = Depends(require_admin)):
    acc = accounts.get(uid)
    if not acc or acc["role"] != "advisor":
        raise HTTPException(status_code=404, detail="No such advisor")
    ws = get_workspace(acc["id"])
    if ws.running:
        raise HTTPException(status_code=409, detail="A run is in progress for this advisor")
    for name in SCREEN_URLS:
        chrome.stop(name, ws.port(name))
    accounts.delete(acc["id"])
    # Keep their data (customer lists, PDFs) — move it aside instead of deleting
    archive = os.path.join(config.DATA_DIR, "removed_advisors", f"{acc['id']}_{datetime.now():%Y%m%d_%H%M%S}")
    os.makedirs(os.path.dirname(archive), exist_ok=True)
    shutil.move(ws.dir, archive)
    with _ws_lock:
        _workspaces.pop(acc["id"], None)
    return {"status": "ok", "archived_to": archive}


# ── Admin: encrypted backups ─────────────────────────────────────────────────
def backup_overview() -> dict:
    st = backup.status()
    last_ok = st.get("last_ok", "")
    try:
        stale = not last_ok or (datetime.now() - datetime.fromisoformat(last_ok)).total_seconds() > 36 * 3600
    except ValueError:
        stale = True
    return {"enabled": backup.enabled(), "time": BACKUP_TIME, "last": st, "last_ok": last_ok, "stale": stale,
            "remote": os.environ.get("BACKUP_REMOTE", "").strip(), "files": backup.list_backups()}


@app.get("/api/admin/backups")
def admin_backups(admin: dict = Depends(require_admin)):
    return backup_overview()


@app.post("/api/admin/backups/run")
def admin_backup_now(admin: dict = Depends(require_admin)):
    """Back up now (blocking — a backup takes seconds; the admin page waits for the result)."""
    try:
        result = backup.make_backup(f"By {admin['id']}")
    except backup.BackupError as e:
        return {"status": "error", "message": str(e), **backup_overview()}
    return {"status": "ok", "message": result["message"], **backup_overview()}


@app.get("/api/admin/backups/{name}")
def admin_backup_download(name: str, admin: dict = Depends(require_admin)):
    """An encrypted backup file — useless without the private key, so safe to keep on a laptop."""
    try:
        path = backup.path_of(name)
    except backup.BackupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return FileResponse(path, media_type="application/octet-stream", filename=name)


# ── Workspace endpoints (an advisor's own data; the admin passes X-Advisor) ──
@app.get("/api/status")
def get_status(ws: Workspace = Depends(workspace_for)):
    return status(ws)


@app.get("/api/stats")
def get_stats(ws: Workspace = Depends(workspace_for)):
    return {**csv_summary(ws), "running": ws.running}


@app.get("/api/csv")
def get_csv(ws: Workspace = Depends(workspace_for)):
    rows = read_rows(ws)
    addon_map = _policy_addon_lookup(ws, [r.get("policy_no", "") for r in rows])
    for r in rows:
        pno = _clean_str(r.get("policy_no", ""))
        r["has_pdf"] = bool(_resolve_policy_pdf(ws, pno, r.get("pdf_path", "")))
        _apply_effective_addon(r, addon_map.get(pno))
    return {"rows": rows}


def pending_note(ws: Workspace, row: dict, mode: str):
    """(note shown in the review screen, ticked by default?) for one unsent customer."""
    mobile = (row.get("mobile") or "").strip()
    pdf = (row.get("pdf_path") or "").strip()
    st = (row.get("send_status") or "").strip()
    if not mobile:
        return "No mobile number", False
    own = re.sub(r"\D", "", str(settings(ws)["ADVISOR_PHONE"]))[-10:]
    if len(own) == 10 and re.sub(r"\D", "", mobile)[-10:] == own:
        return "This is your own number — the portal has no customer number", False
    if mode == "notice" and not (pdf and os.path.exists(pdf)):
        return "No renewal PDF", False
    sent_before = sent_history(ws).get((
        _clean_str(mode).lower(),
        _clean_str(row.get("policy_no", "")),
        _clean_str(row.get("expiry_date", "")),
    ))
    if sent_before:
        return f"{'Reminder' if mode == 'reminder' else 'Notice'} already sent {sent_before}", False
    if (row.get("send_whatsapp") or "").strip().lower() == "no":
        return "Excluded earlier", False
    if st.startswith("Not on WhatsApp"):
        return "Not on WhatsApp last time", False
    if st.startswith("Unconfirmed"):
        return "Not confirmed last time — check WhatsApp before ticking", False
    if st.startswith("Failed"):
        return "Failed last time — will retry", True
    return "", True


def missing_family_policies(ws: Workspace, pending: list, rows: list, mode: str) -> list:
    """For each pending customer: a note when the customer book knows ANOTHER policy on the
    same number, due within 20 days, that isn't in this list (and wasn't sent already) —
    the date range was probably too narrow to send them together."""
    out = [""] * len(pending)
    # notices only: in a reminder run a policy missing from the list has usually been paid
    if mode != "notice" or not os.path.exists(ws.book_db):
        return out
    in_list = {r.get("policy_no", "") for r in rows}
    sent = sent_history(ws)
    by_number = {}
    for n, c in enumerate(pending):
        digits = re.sub(r"\D", "", c.get("mobile") or "")[-10:]
        if len(digits) == 10:
            by_number.setdefault(digits, []).append(n)
    try:
        conn = customers.connect(ws.book_db)
        try:
            for digits, members in by_number.items():
                dues = []
                for n in members:
                    try:
                        dues.append(datetime.strptime(pending[n]["expiry_date"].strip(), "%d-%m-%Y").date())
                    except (KeyError, ValueError):
                        pass
                extra = [p for p in customers.also_due(conn, digits, dues, in_list)
                         if not any(k[0] == mode and k[1] == p["policy_no"] for k in sent)]
                if extra:
                    p = extra[0]
                    due = datetime.strptime(p["to_date"], "%Y-%m-%d").strftime("%d-%m-%Y")
                    more = f" (+{len(extra) - 1} more)" if len(extra) > 1 else ""
                    note = (f"Same number has policy {p['policy_no']} due {due}{more} that isn't in this list — "
                            "widen the dates to send them together")
                    for n in members:
                        out[n] = note
        finally:
            conn.close()
    except Exception as e:    # a hint only — never block the review screen
        print(f"[review] customer book check skipped: {e}", flush=True)
    return out


@app.get("/api/renewals/pending")
def get_pending_renewals(ws: Workspace = Depends(workspace_for)):
    """Customers scraped but not sent yet — for the review screen (right after a scrape or later)."""
    if LAPTOP_MODE and not ws.running:
        run_sync(ws)            # show what the other computer sent a moment ago, too
    return _pending_snapshot(ws)


def _pending_snapshot(ws: Workspace):
    rows = read_rows(ws)
    addon_map = _policy_addon_lookup(ws, [r.get("policy_no", "") for r in rows])
    mode = "reminder" if any((r.get("reminder_sent") or "").strip().lower() == "no" for r in rows) else "notice"
    flag = "reminder_sent" if mode == "reminder" else "notice_sent"
    customers = []
    for r in rows:
        if (r.get(flag) or "").strip().lower() != "no":
            continue
        item = dict(r)
        _apply_effective_addon(item, addon_map.get(_clean_str(r.get("policy_no", ""))))
        note, ticked = pending_note(ws, item, mode)
        customers.append({**item, "note": note, "preselected": ticked})
    for c, extra in zip(customers, missing_family_policies(ws, customers, rows, mode)):
        if extra:
            c["note"] = " · ".join(x for x in (c["note"], extra) if x)
    scraped_at = max((c.get("scraped_at") or "" for c in customers), default="")
    cfg = settings(ws)
    snapshot = [mode, customers, cfg.get("SAFE_TEST_MODE"), cfg.get("TEST_NUMBER")]
    revision = hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()
    return {"mode": mode, "count": len(customers), "scraped_at": scraped_at,
            "customers": customers, "revision": revision}


def _indian(val) -> str:
    try:
        s = str(int(float(str(val).replace("₹", "").replace(",", "").strip())))
    except (ValueError, TypeError):
        return str(val)
    if len(s) <= 3:
        return s
    head, groups = s[:-3], []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return ",".join(([head] if head else []) + groups + [s[-3:]])


def build_export_df(ws: Workspace):
    """renewals.csv → user-facing columns only. None if no data."""
    try:
        df = pd.read_csv(ws.csv, dtype=str).fillna("")   # dtype=str keeps mobiles / policy numbers exact
    except (FileNotFoundError, pd.errors.EmptyDataError):
        return None
    if df.empty:
        return pd.DataFrame(columns=["sl_no", "name", "expiry_date", "premium", "mobile",
                                     "product_type", "sum_insured", "policy_no"])
    export_cols = ["sl_no", "name", "expiry_date", "grace_expiry", "premium", "mobile", "product_type",
                   "sum_insured", "policy_no", "dob", "send_status", "sent_at"]
    optional = {"grace_expiry", "dob", "send_status", "sent_at"}   # dropped when entirely empty
    cols = [c for c in export_cols if c in df.columns and not (c in optional and (df[c].str.strip() == "").all())]
    out = df[cols].copy()
    if "sum_insured" in out.columns:
        out["sum_insured"] = out["sum_insured"].apply(_indian)
    # Protect 16-digit policy numbers and mobile numbers from Excel floating-point rounding
    if "policy_no" in out.columns:
        out["policy_no"] = out["policy_no"].apply(
            lambda v: f'="{_clean_str(v)}"' if _clean_str(v) else ""
        )
    if "mobile" in out.columns:
        out["mobile"] = out["mobile"].apply(
            lambda v: f'="{_clean_str(v)}"' if _clean_str(v) else ""
        )
    return out


def _iso_to_ddmmyyyy(s: str) -> str:
    s = (s or "").strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        y, m, d = s.split("-")
        return f"{d}-{m}-{y}"
    return s


def _month_label(ym: str) -> str:
    try:
        return datetime.strptime(ym + "-01", "%Y-%m-%d").strftime("%B %Y")
    except ValueError:
        return ym


def _resolve_policy_pdf(ws: Workspace, policy_no: str, stored_path: str = "") -> str:
    """Find the downloaded renewal notice PDF for policy_no inside ws.dir."""
    ws_real = os.path.realpath(ws.dir)
    pno = _clean_str(policy_no)

    def _safe_existing(p: str) -> str:
        p = (p or "").strip()
        if p and os.path.isfile(p) and os.path.realpath(p).startswith(ws_real):
            return p
        return ""

    hit = _safe_existing(stored_path)
    if hit:
        return hit

    if pno:
        for r in read_rows(ws):
            if _clean_str(r.get("policy_no", "")) == pno:
                hit = _safe_existing(r.get("pdf_path", ""))
                if hit:
                    return hit

        if os.path.exists(ws.book_db):
            conn = book_conn(ws)
            try:
                row = conn.execute("SELECT pdf_path FROM policies WHERE policy_no=?", (pno,)).fetchone()
                if row:
                    hit = _safe_existing(row["pdf_path"])
                    if hit:
                        return hit
            finally:
                conn.close()

        dl_dir = os.path.join(ws.dir, "downloads")
        if len(pno) >= 8 and os.path.isdir(dl_dir):
            matches = []
            for root, _, files in os.walk(dl_dir):
                for fname in files:
                    if fname.lower().endswith(".pdf") and pno in fname:
                        full = os.path.join(root, fname)
                        if os.path.realpath(full).startswith(ws_real):
                            matches.append(full)
            if matches:
                matches.sort(key=os.path.getmtime, reverse=True)
                return matches[0]
    return ""


def _policy_addon_lookup(ws: Workspace, policy_nos: list) -> dict:
    """Return {policy_no: {premium, addon_premium, exclude_addon, cumulative_bonus}} from customers.db,
    backfilling addon_premium and cumulative_bonus from any saved renewal PDF on disk when missing."""
    clean_nos = list(dict.fromkeys(_clean_str(p) for p in policy_nos if _clean_str(p)))
    if not clean_nos or not os.path.exists(ws.book_db):
        return {}
    out = {}
    conn = book_conn(ws)
    try:
        placeholders = ",".join("?" for _ in clean_nos)
        rows = conn.execute(
            f"""SELECT policy_no, premium, addon_premium, exclude_addon, cumulative_bonus, pdf_path
                FROM policies WHERE policy_no IN ({placeholders})""",
            clean_nos,
        ).fetchall()
        addon_updates = []
        bonus_updates = []
        now_iso = datetime.now().isoformat(timespec="seconds")
        for r in rows:
            pno = _clean_str(r["policy_no"])
            addon = r["addon_premium"] or ""
            bonus = (r["cumulative_bonus"] or "") if "cumulative_bonus" in r.keys() else ""
            if (not addon or not bonus):
                resolved = _resolve_policy_pdf(ws, pno, r["pdf_path"])
                if resolved:
                    if not addon:
                        addon = customers.extract_addon_premium(resolved)
                        if addon:
                            addon_updates.append((addon, now_iso, pno))
                    if not bonus:
                        bonus = customers.extract_cumulative_bonus(resolved)
                        if bonus:
                            bonus_updates.append((bonus, now_iso, pno))
            out[pno] = {
                "premium": r["premium"] or "",
                "addon_premium": addon,
                "exclude_addon": r["exclude_addon"] or "",
                "cumulative_bonus": bonus,
            }
        if addon_updates or bonus_updates:
            with conn:
                if addon_updates:
                    conn.executemany("UPDATE policies SET addon_premium=?, updated_at=? WHERE policy_no=?", addon_updates)
                if bonus_updates:
                    conn.executemany("UPDATE policies SET cumulative_bonus=?, updated_at=? WHERE policy_no=?", bonus_updates)
    finally:
        conn.close()
    return out


def _apply_effective_addon(item: dict, db_info: dict = None) -> None:
    """Populate addon_premium, base_premium, total_premium, exclude_addon, cumulative_bonus, and effective premium on item."""
    info = db_info or {}
    total_raw = info.get("premium") or item.get("total_premium") or item.get("premium") or ""
    addon_raw = info.get("addon_premium") or item.get("addon_premium") or ""
    bonus_raw = info.get("cumulative_bonus") or item.get("cumulative_bonus") or ""
    excl_raw = info.get("exclude_addon") if "exclude_addon" in info else item.get("exclude_addon", "")
    tot_s = customers.amount(total_raw)
    add_s = customers.amount(addon_raw)
    bon_s = customers.amount(bonus_raw)
    tot = int(tot_s) if tot_s else 0
    add = int(add_s) if add_s else 0
    bon = int(bon_s) if bon_s else 0
    excluded = str(excl_raw or "").strip().lower() in ("1", "true", "yes")
    eff_s = customers.effective_premium(tot, add, "1" if excluded else "0")

    item["cumulative_bonus"] = _indian(bon) if bon > 0 else ""
    item["total_premium"] = _indian(tot) if tot > 0 else (item.get("premium") or "")
    if 0 < add < tot:
        item["addon_premium"] = _indian(add)
        item["base_premium"] = _indian(tot - add)
        item["exclude_addon"] = excluded
        item["premium"] = _indian(eff_s) if eff_s else item["total_premium"]
    else:
        item["addon_premium"] = ""
        item["base_premium"] = item["total_premium"]
        item["exclude_addon"] = False
        if eff_s:
            item["premium"] = _indian(eff_s)


def _monthly_rows(ws: Workspace, month: str, include_paths: bool = False) -> list:
    """Return all saved policies in customers.db expiring in `month` (YYYY-MM),
    enriched with sent_history status, add-on metadata, cumulative bonus, and PDF availability."""
    if not re.fullmatch(r"\d{4}-\d{2}", month or ""):
        raise HTTPException(status_code=400, detail="Month must be YYYY-MM")
    if not os.path.exists(ws.book_db):
        return []
    conn = book_conn(ws)
    try:
        db_rows = conn.execute(
            """SELECT policy_no, proposer_name, product, to_date, grace_expiry, mobile,
                      premium, addon_premium, exclude_addon, cumulative_bonus, sum_insured, dob, pdf_path,
                      renewed_by, manual_status, first_seen, updated_at
               FROM policies
               WHERE substr(to_date, 1, 7) = ?
               ORDER BY to_date ASC, proposer_name ASC, policy_no ASC""",
            (month,),
        ).fetchall()
        updates = []
        bonus_updates = []
        resolved_by_pno = {}
        now_iso = datetime.now().isoformat(timespec="seconds")
        for r in db_rows:
            pno = _clean_str(r["policy_no"])
            resolved = _resolve_policy_pdf(ws, pno, r["pdf_path"])
            resolved_by_pno[pno] = resolved
            if resolved:
                if not (r["addon_premium"] or ""):
                    found = customers.extract_addon_premium(resolved)
                    if found:
                        updates.append((found, now_iso, pno))
                if not ((r["cumulative_bonus"] or "") if "cumulative_bonus" in r.keys() else ""):
                    found_b = customers.extract_cumulative_bonus(resolved)
                    if found_b:
                        bonus_updates.append((found_b, now_iso, pno))
        if updates or bonus_updates:
            with conn:
                if updates:
                    conn.executemany("UPDATE policies SET addon_premium=?, updated_at=? WHERE policy_no=?", updates)
                if bonus_updates:
                    conn.executemany("UPDATE policies SET cumulative_bonus=?, updated_at=? WHERE policy_no=?", bonus_updates)
            updated_map = {pno: found for found, _, pno in updates}
            bonus_map = {pno: found_b for found_b, _, pno in bonus_updates}
        else:
            updated_map = {}
            bonus_map = {}
    finally:
        conn.close()

    hist = sent_history(ws)
    csv_by_pno = {_clean_str(r.get("policy_no", "")): r for r in read_rows(ws) if _clean_str(r.get("policy_no", ""))}
    out = []
    for r in db_rows:
        pno = _clean_str(r["policy_no"])
        exp = _iso_to_ddmmyyyy(r["to_date"])
        grace = _iso_to_ddmmyyyy(r["grace_expiry"])
        n_sent = hist.get(("notice", pno, exp), "")
        r_sent = hist.get(("reminder", pno, exp), "")
        resolved_pdf = resolved_by_pno.get(pno, "")
        addon_val = updated_map.get(pno) or (r["addon_premium"] or "")
        bonus_val = bonus_map.get(pno) or ((r["cumulative_bonus"] or "") if "cumulative_bonus" in r.keys() else "")
        excl_val = (r["exclude_addon"] or "") if "exclude_addon" in r.keys() else ""
        live = csv_by_pno.get(pno, {})
        if r["renewed_by"]:
            status_text = "Renewed"
        elif n_sent and r_sent:
            status_text = f"Notice + Reminder ({r_sent.split(' ')[0]})"
        elif n_sent:
            status_text = f"Notice sent {n_sent}"
        elif r_sent:
            status_text = f"Reminder sent {r_sent}"
        elif live.get("send_status"):
            status_text = live["send_status"]
        else:
            status_text = ""

        item = {
            "name": r["proposer_name"] or live.get("name", ""),
            "policy_no": pno,
            "expiry_date": exp,
            "grace_expiry": grace,
            "mobile": r["mobile"] or live.get("mobile", ""),
            "premium": _indian(r["premium"]) if r["premium"] else live.get("premium", ""),
            "sum_insured": r["sum_insured"] or live.get("sum_insured", ""),
            "product_type": r["product"] or live.get("product_type", ""),
            "dob": r["dob"] or live.get("dob", ""),
            "notice_sent": "Yes" if n_sent else (live.get("notice_sent", "")),
            "reminder_sent": "Yes" if r_sent else (live.get("reminder_sent", "")),
            "notice_sent_at": n_sent,
            "reminder_sent_at": r_sent,
            "renewed_by": r["renewed_by"] or "",
            "manual_status": (r["manual_status"] or "") if "manual_status" in r.keys() else "",
            "send_status": status_text,
            "sent_at": r_sent or n_sent or live.get("sent_at", ""),
            "has_pdf": bool(resolved_pdf),
        }
        _apply_effective_addon(item, {
            "premium": r["premium"] or live.get("premium", ""),
            "addon_premium": addon_val or live.get("addon_premium", ""),
            "cumulative_bonus": bonus_val or live.get("cumulative_bonus", ""),
            "exclude_addon": excl_val,
        })
        if include_paths:
            item["pdf_path"] = resolved_pdf
        out.append(item)
    return out


def _available_months(ws: Workspace) -> tuple:
    """Return (months_list_desc, default_month) from customers.db."""
    if not os.path.exists(ws.book_db):
        return [], ""
    conn = book_conn(ws)
    try:
        rows = conn.execute(
            """SELECT substr(to_date, 1, 7) AS ym, COUNT(*) AS total
               FROM policies
               WHERE to_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-*'
               GROUP BY ym
               ORDER BY ym DESC"""
        ).fetchall()
    finally:
        conn.close()
    hist = sent_history(ws)
    months = []
    for row in rows:
        ym = row["ym"]
        # count notices/reminders for this YYYY-MM in history
        m_suffix = f"-{ym[5:7]}-{ym[:4]}"
        n_count = sum(1 for (mode, _, exp) in hist if mode == "notice" and exp.endswith(m_suffix))
        r_count = sum(1 for (mode, _, exp) in hist if mode == "reminder" and exp.endswith(m_suffix))
        months.append({
            "month": ym,
            "label": _month_label(ym),
            "total": row["total"],
            "notices_sent": n_count,
            "reminders_sent": r_count,
        })
    if not months:
        return [], ""
    now_ym = datetime.now().strftime("%Y-%m")
    # Prefer current month or nearest upcoming month if scraped; otherwise newest month present
    upcoming = [m["month"] for m in months if m["month"] >= now_ym]
    default_month = upcoming[-1] if upcoming else months[0]["month"]
    return months, default_month


@app.get("/api/renewals/months")
def get_renewal_months(ws: Workspace = Depends(workspace_for)):
    months, default_month = _available_months(ws)
    return {"months": months, "default_month": default_month}


@app.get("/api/renewals/monthly")
def get_monthly_renewals(month: str = "", ws: Workspace = Depends(workspace_for)):
    months, default_month = _available_months(ws)
    target = month.strip() or default_month
    if not target:
        return {"month": "", "label": "", "rows": [], "months": []}
    rows = _monthly_rows(ws, target, include_paths=False)
    return {
        "month": target,
        "label": _month_label(target),
        "rows": rows,
        "months": months,
    }


class ManualStatusRequest(BaseModel):
    manual_status: str


@app.patch("/api/renewals/policy/{policy_no:path}/status")
def set_policy_manual_status(policy_no: str, req: ManualStatusRequest, ws: Workspace = Depends(workspace_for)):
    """Manually mark one policy in the monthly register as 'renewed' (green), 'not_renewed' (red), or 'pending'."""
    if not os.path.exists(ws.book_db):
        raise HTTPException(status_code=404, detail="Customer book not found")
    pno = _clean_str(policy_no)
    conn = book_conn(ws)
    try:
        if not customers.set_manual_status(conn, pno, req.manual_status):
            raise HTTPException(status_code=404, detail="Policy not found")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    finally:
        conn.close()
    if LAPTOP_MODE and not (ws.running or ws.checking):
        threading.Thread(target=run_sync, args=(ws,), daemon=True).start()
    # Tell voice calling now, so a customer marked as paid gets no retry call before the next scrape
    threading.Thread(target=voice_sync_quietly, args=(ws, "after the manual mark"), daemon=True).start()
    return {"status": "ok", "policy_no": pno, "manual_status": req.manual_status or "pending"}


class AddonToggleRequest(BaseModel):
    exclude_addon: bool


@app.patch("/api/renewals/policy/{policy_no:path}/addon")
def set_policy_addon_toggle(policy_no: str, req: AddonToggleRequest, ws: Workspace = Depends(workspace_for)):
    with ws.start_lock:
        if ws.running or ws.checking:
            raise HTTPException(status_code=409, detail="Wait until the current run finishes to edit premiums.")
        return _save_addon(ws, policy_no, req)


def _save_addon(ws: Workspace, policy_no: str, req: AddonToggleRequest):
    if not os.path.exists(ws.book_db):
        raise HTTPException(status_code=404, detail="Customer book not found")
    pno = _clean_str(policy_no)
    conn = book_conn(ws)
    try:
        if not customers.set_exclude_addon(conn, pno, req.exclude_addon):
            raise HTTPException(status_code=404, detail="Policy not found")
    finally:
        conn.close()

    addon_map = _policy_addon_lookup(ws, [pno])
    item = {"policy_no": pno}
    _apply_effective_addon(item, addon_map.get(pno))

    # Keep renewals.csv in sync so Phase 2 WhatsApp reminders send the chosen premium
    if os.path.exists(ws.csv) and item.get("premium"):
        try:
            with open(ws.csv, newline="", encoding="utf-8") as f:
                reader = csv.DictReader(f)
                fieldnames = list(reader.fieldnames or [])
                csv_rows = list(reader)
            changed = False
            for row in csv_rows:
                if _clean_str(row.get("policy_no", "")) == pno:
                    if row.get("premium") != item["premium"]:
                        row["premium"] = item["premium"]
                        changed = True
                    if item.get("addon_premium"):
                        if "addon_premium" not in fieldnames:
                            fieldnames.append("addon_premium")
                        if row.get("addon_premium") != item["addon_premium"]:
                            row["addon_premium"] = item["addon_premium"]
                            changed = True
            if changed:
                tmp = ws.csv + ".tmp"
                with open(tmp, "w", newline="", encoding="utf-8") as f:
                    w = csv.DictWriter(f, fieldnames=fieldnames)
                    w.writeheader()
                    w.writerows(csv_rows)
                safe_replace(tmp, ws.csv)
        except Exception:
            pass

    if LAPTOP_MODE and not (ws.running or ws.checking):
        threading.Thread(target=run_sync, args=(ws,), daemon=True).start()
    return {
        "status": "ok",
        "policy_no": pno,
        "exclude_addon": bool(item.get("exclude_addon")),
        "premium": item.get("premium", ""),
        "total_premium": item.get("total_premium", ""),
        "addon_premium": item.get("addon_premium", ""),
        "base_premium": item.get("base_premium", ""),
    }


@app.get("/api/renewals/pdf/{policy_no:path}")
def view_policy_pdf(policy_no: str, ws: Workspace = Depends(workspace_for)):
    """Stream one customer's renewal notice PDF inline for viewing in the browser."""
    path = _resolve_policy_pdf(ws, policy_no)
    if not path:
        raise HTTPException(status_code=404, detail="Renewal notice PDF not found for this policy")
    with open(path, "rb") as f:
        data = f.read()
    fname = os.path.basename(path).replace('"', "")
    return Response(
        content=data,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{fname}"'},
    )


@app.get("/api/renewals/export")
def export_renewals_clean(month: str = "", ws: Workspace = Depends(workspace_for)):
    if month.strip():
        rows = _monthly_rows(ws, month.strip(), include_paths=False)
        if not rows:
            raise HTTPException(status_code=404, detail=f"No renewals saved for {month}")
        cols = ["name", "expiry_date", "grace_expiry", "premium", "mobile", "product_type", "sum_insured", "policy_no", "dob", "send_status", "sent_at"]
        df = pd.DataFrame([{c: r.get(c, "") for c in cols} for r in rows])
        if "sum_insured" in df.columns:
            df["sum_insured"] = df["sum_insured"].apply(_indian)
        for col in ("policy_no", "mobile"):
            if col in df.columns:
                df[col] = df[col].apply(lambda v: f'="{_clean_str(v)}"' if _clean_str(v) else "")
        return Response(df.to_csv(index=False), media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="Renewals_{month.strip()}.csv"'})
    df = build_export_df(ws)
    if df is None:
        raise HTTPException(status_code=404, detail="No renewals data")
    name = f"{_run_label(read_rows(ws))}_{datetime.now():%Y-%m-%d}.csv"
    return Response(df.to_csv(index=False), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.get("/api/renewals/pdfs")
def download_pdfs(month: str = "", ws: Workspace = Depends(workspace_for)):
    """All renewal notice PDFs of the current list (or a saved month), as one zip."""
    if month.strip():
        source_rows = _monthly_rows(ws, month.strip(), include_paths=True)
        pdfs = [r.get("pdf_path", "") for r in source_rows if r.get("pdf_path")]
        label = month.strip()
    else:
        pdfs = [p for p in (_resolve_policy_pdf(ws, r.get("policy_no", ""), r.get("pdf_path", "")) for r in read_rows(ws)) if p]
        label = f"{datetime.now():%Y-%m-%d}"
    if not pdfs:
        raise HTTPException(status_code=404, detail="No renewal PDFs found for this selection")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        seen_arc = set()
        for p in pdfs:
            arc = os.path.join(os.path.basename(os.path.dirname(p)), os.path.basename(p))
            if arc not in seen_arc:
                seen_arc.add(arc)
                z.write(p, arcname=arc)
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="Renewal_PDFs_{label}.zip"'})


@app.get("/api/renewals/print-bundle")
def get_print_bundle(download: bool = False, month: str = "", ws: Workspace = Depends(workspace_for)):
    """
    Generate and stream a consolidated PDF containing ONLY the first page (Page 1)
    of every renewal notice in renewals.csv (or a saved month), ordered chronologically date-wise.
    """
    rows = _monthly_rows(ws, month.strip(), include_paths=True) if month.strip() else read_rows(ws)
    if not month.strip():
        for r in rows:
            if not r.get("pdf_path"):
                r["pdf_path"] = _resolve_policy_pdf(ws, r.get("policy_no", ""), "")
    if not rows:
        raise HTTPException(status_code=404, detail="No renewals data found")

    pdf_bytes, count, included = generate_print_bundle(rows=rows, base_dir=ws.dir)
    if count == 0:
        raise HTTPException(
            status_code=404,
            detail="No renewal notice PDFs found to bundle. Run Phase 1 to download notices first."
        )

    filename = get_bundle_filename(included)
    disposition = "attachment" if download else "inline"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'{disposition}; filename="{filename}"',
            "X-Bundle-Page-Count": str(count),
        }
    )


class GeneratePortfolioRequest(BaseModel):
    policy_nos: List[str]
    title: str = "FAMILY HEALTH PROTECTION PORTFOLIO"
    format: str = "pdf"
    portfolio_mode: str = "due"


@app.post("/api/renewals/generate-portfolio")
def generate_portfolio_endpoint(req: GeneratePortfolioRequest, ws: Workspace = Depends(workspace_for)):
    """
    Generate and stream a consolidated, professional customer health insurance portfolio
    statement (WhatsApp-ready PDF by default, or standalone HTML) for the selected policies.
    """
    selected_order = [_clean_str(p) for p in req.policy_nos if _clean_str(p)]
    selected_set = set(selected_order)
    if not selected_set:
        raise HTTPException(status_code=400, detail="Select at least one policy")

    p_mode = (req.portfolio_mode or "due").strip().lower()
    if p_mode not in ("due", "renewed"):
        p_mode = "due"

    by_pno = {}
    if p_mode == "renewed":
        for sr in _schedule_rows(ws):
            p1 = _clean_str(sr.get("policy_no", ""))
            p2 = _clean_str(sr.get("current_policy_no", ""))
            if p1 in selected_set or p2 in selected_set:
                row_copy = dict(sr)
                row_copy["prev_policy_no"] = p1
                if p1 in selected_set and p1 not in by_pno:
                    by_pno[p1] = row_copy
                if p2 in selected_set and p2 not in by_pno:
                    by_pno[p2] = row_copy

    for r in read_rows(ws):
        pno = _clean_str(r.get("policy_no", ""))
        if pno in selected_set and pno not in by_pno:
            by_pno[pno] = r

    missing = selected_set - set(by_pno)
    if missing and os.path.exists(ws.book_db):
        conn = book_conn(ws)
        try:
            for pno in missing:
                r = conn.execute(
                    """SELECT policy_no, proposer_name, product, to_date, mobile, premium, cumulative_bonus, sum_insured, dob
                       FROM policies WHERE policy_no=?""",
                    (pno,),
                ).fetchone()
                if r:
                    by_pno[pno] = {
                        "name": r["proposer_name"] or "",
                        "policy_no": pno,
                        "expiry_date": _iso_to_ddmmyyyy(r["to_date"]),
                        "mobile": r["mobile"] or "",
                        "premium": _indian(r["premium"]) if r["premium"] else "",
                        "cumulative_bonus": r["cumulative_bonus"] if "cumulative_bonus" in r.keys() else "",
                        "sum_insured": r["sum_insured"] or "",
                        "product_type": r["product"] or "",
                        "dob": r["dob"] or "",
                    }
        finally:
            conn.close()

    matched_rows = [dict(by_pno[p]) for p in selected_order if p in by_pno]
    if not matched_rows:
        raise HTTPException(status_code=400, detail="No matching policies found for the selected IDs")

    addon_map = _policy_addon_lookup(ws, [r.get("policy_no", "") for r in matched_rows])
    for r in matched_rows:
        if p_mode != "renewed":
            _apply_effective_addon(r, addon_map.get(_clean_str(r.get("policy_no", ""))))
        else:
            if not r.get("cumulative_bonus") and _clean_str(r.get("policy_no", "")) in addon_map:
                bon = addon_map[_clean_str(r["policy_no"])].get("cumulative_bonus", "")
                if bon:
                    r["cumulative_bonus"] = _indian(bon)
        r["policy_no"] = re.sub(r"_split\d*$", "", _clean_str(r.get("policy_no", "")), flags=re.IGNORECASE)
        if r.get("current_policy_no"):
            r["current_policy_no"] = re.sub(r"_split\d*$", "", _clean_str(r.get("current_policy_no", "")), flags=re.IGNORECASE)

    cfg = settings(ws)
    advisor_phone = (cfg.get("ADVISOR_PHONE") or "").strip()
    advisor_name = (cfg.get("ADVISOR_NAME") or "N. SHIVA").strip()
    safe_title = re.sub(r'[^a-zA-Z0-9_\-]+', '_', req.title.strip()).strip("_") or "Portfolio"
    fmt = (req.format or "pdf").strip().lower()
    if fmt == "xlsx":
        xlsx_bytes = generate_portfolio_excel(
            rows=matched_rows,
            title=req.title.strip(),
            advisor_name=advisor_name,
            advisor_phone=advisor_phone,
            portfolio_mode=p_mode,
        )
        filename = f"{safe_title}_{datetime.now():%Y-%m-%d}.xlsx"
        return Response(
            content=xlsx_bytes,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )
    html_content = generate_portfolio_html(
        rows=matched_rows,
        title=req.title.strip(),
        advisor_name=advisor_name,
        advisor_phone=advisor_phone,
        portfolio_mode=p_mode,
    )
    if fmt == "html":
        filename = f"{safe_title}_{datetime.now():%Y-%m-%d}.html"
        return Response(
            content=html_content,
            media_type="text/html; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )
    pdf_bytes = render_portfolio_pdf(html_content, rows=matched_rows if p_mode == "renewed" else None)
    filename = f"{safe_title}_{datetime.now():%Y-%m-%d}.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )



@app.get("/api/config")
def get_config(ws: Workspace = Depends(workspace_for)):
    return settings(ws)


class ConfigUpdate(BaseModel):
    SAFE_TEST_MODE: bool
    TEST_NUMBER: str
    ADVISOR_NAME: str
    ADVISOR_TITLE: str
    ADVISOR_COMPANY: str
    ADVISOR_PHONE: str
    WHATSAPP_MESSAGE: str = ""
    REMINDER_MESSAGE: str = ""
    BIRTHDAY_SENDER: Optional[bool] = None      # left out by an older screen: keep what's saved
    # voice calling — left out by an older screen: keep what's saved
    VOICE_WORKER_URL: Optional[str] = None
    VOICE_TOKEN: Optional[str] = None
    CALL_TEST_MODE: Optional[bool] = None
    CONSENT_REQUIRED: Optional[bool] = None
    DAD_PHONE: Optional[str] = None
    DAD_LANG: Optional[str] = None
    OPERATOR_PHONE: Optional[str] = None
    NO_SUNDAY_CALLS: Optional[bool] = None
    CALL_BUDGET_INR: Optional[int] = None
    CALL_BENEFIT_LINES: Optional[str] = None
    SARVAM_CUSTOMER_AGENT: Optional[str] = None
    SARVAM_DAD_AGENT: Optional[str] = None
    SARVAM_CUSTOMER_VERSION: Optional[str] = None
    SARVAM_DAD_VERSION: Optional[str] = None
    SARVAM_CONNECTION_ID: Optional[str] = None
    SARVAM_AGENT_NUMBER: Optional[str] = None

@app.post("/api/config")
def update_config(data: ConfigUpdate, ws: Workspace = Depends(workspace_for)):
    values = {k: v for k, v in data.model_dump().items()
              if not (k.endswith("_MESSAGE") and not v) and v is not None}
    try:
        values["TEST_NUMBER"] = ten_digits(values["TEST_NUMBER"], "Test number")
        values["ADVISOR_PHONE"] = ten_digits(values["ADVISOR_PHONE"], "Phone number")
        for key, label in (("DAD_PHONE", "Dad's phone for calls"), ("OPERATOR_PHONE", "Your own phone")):
            if key in values:
                values[key] = ten_digits(values[key], label)
    except HTTPException as e:
        return {"status": "error", "errors": [e.detail]}
    voice_problems = voice_settings_problems(values)
    if voice_problems:
        return {"status": "error", "errors": voice_problems}
    problems = [p for p in (
        template_problem(values.get("WHATSAPP_MESSAGE", settings(ws)["WHATSAPP_MESSAGE"]), "Renewal notice", CAPTION_LIMIT),
        template_problem(values.get("REMINDER_MESSAGE", settings(ws)["REMINDER_MESSAGE"]), "Reminder"),
    ) if p]
    if problems:
        return {"status": "error", "errors": problems}
    if values["SAFE_TEST_MODE"] and not values["TEST_NUMBER"]:
        return {"status": "error", "errors": ["Test mode needs a test number (10 digits) — or turn test mode off"]}
    try:
        save_settings(ws, values)
    except Exception as e:
        return {"status": "error", "errors": [str(e)]}
    s = settings(ws)
    if str(s.get("VOICE_WORKER_URL") or "").strip():
        try:
            voice.push_settings(s)      # test mode, budget, consent take effect now, not at the next sync
        except voice.VoiceError as e:
            return {"status": "ok", "errors": [],
                    "warning": f"Saved on this computer, but the voice service didn't get it yet ({e}). "
                               "Calls keep the old settings until it does — save again or open the Calls tab."}
    return {"status": "ok", "errors": []}


def voice_settings_problems(values: dict) -> list:
    problems = []
    url = str(values.get("VOICE_WORKER_URL") or "").strip()
    if url and not re.match(r"^https://[^\s/]+(/\S*)?$|^http://(localhost|127\.0\.0\.1)(:\d+)?(/\S*)?$", url):
        problems.append("Voice service address must start with https://")
    if values.get("DAD_LANG") not in (None, *voice.LANGS):
        problems.append("Dad's language must be one of: " + ", ".join(voice.LANGS))
    if values.get("CALL_BUDGET_INR") is not None and values["CALL_BUDGET_INR"] < 0:
        problems.append("The monthly call budget can't be negative")
    lines = [ln for ln in str(values.get("CALL_BENEFIT_LINES") or "").splitlines() if ln.strip()]
    if len(lines) > voice.MAX_BENEFIT_LINES:
        problems.append(f"At most {voice.MAX_BENEFIT_LINES} benefit lines")
    for key, label in (("SARVAM_CUSTOMER_VERSION", "Customer agent version"), ("SARVAM_DAD_VERSION", "Dad agent version")):
        if str(values.get(key) or "").strip() and not voice.agent_version(values[key]):
            problems.append(f"{label} must be a number like v9 or 9")
    return problems


# ── Runs ─────────────────────────────────────────────────────────────────────
class RunRequest(BaseModel):
    mode: str
    from_date: str
    to_date: str


def check_dates(req: RunRequest):
    """Expiry range must be real dates, 'from' not after 'to' (grace scrapes the whole tab)."""
    if req.mode == "grace":
        return
    try:
        start = datetime.strptime(req.from_date, "%Y-%m-%d")
        end = datetime.strptime(req.to_date, "%Y-%m-%d")
    except ValueError:
        raise HTTPException(status_code=400, detail="Pick both expiry dates")
    if start > end:
        raise HTTPException(status_code=400, detail="'Expiry from' is after 'Expiry to' — swap the dates")
    if (end - start).days > 92:
        raise HTTPException(status_code=400, detail="That's more than 3 months of renewals at once — pick a shorter range")

def save_to_book(ws: Workspace, csv_path: str, portal_run: str = "") -> dict:
    """Every scrape also updates the customer book. Never fails a run."""
    try:
        conn = customers.connect(ws.book_db)
        try:
            result = customers.ingest_scrape(conn, csv_path, portal_run)
            result["members"] = customers.ingest_members(conn, os.path.splitext(csv_path)[0] + "_members.csv")
        finally:
            conn.close()
        if result["read"]:
            log_append(ws, f"📇 Customer book: {result['added']} new, {result['updated']} updated"
                           + (f", {result['renewals_linked']} renewal(s) linked" if result.get("renewals_linked") else "")
                           + (f", {result['members']} insured member(s) saved" if result.get("members") else ""), "ok")
        return result
    except Exception as e:
        log_append(ws, f"⚠  Couldn't update the customer book: {e}", "warn")
        return {"read": 0, "added": 0, "updated": 0}


@app.post("/api/run")
def start_run(req: RunRequest, ws: Workspace = Depends(workspace_for)):
    if req.mode not in ("notice", "reminder", "grace", "book"):
        raise HTTPException(status_code=400, detail="Unknown mode")
    check_dates(req)
    if not try_begin(ws, "scrape", req.mode):
        return {"status": "error", "message": "The daily check is running — try again in a minute." if ws.checking else "Already running"}
    env = ws.script_env(RENEWAL_MODE=req.mode, RENEWAL_FROM=req.from_date, RENEWAL_TO=req.to_date)
    if req.mode == "book":
        # its own list file, so the send list (renewals.csv) is never touched
        env = ws.script_env(RENEWAL_MODE="book", RENEWAL_FROM=req.from_date, RENEWAL_TO=req.to_date,
                            RENEWALS_CSV=ws.book_csv)
        log_append(ws, f"=== Update customer book: {req.from_date} → {req.to_date} (nothing is sent) ===")
    elif req.mode == "grace":
        log_append(ws, "=== Grace Period scrape (whole Grace tab) ===")
    else:
        label = "Send Renewal Notices" if req.mode == "notice" else "Send Reminders"
        log_append(ws, f"=== {label}: {req.from_date} → {req.to_date} ===")

    def worker():
        # Invalidate only expiry dates being checked. Grace uses a separate tab.
        portal_run = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        if req.mode == "grace":
            portal_run = ""
        env["PORTAL_RUN_AT"] = portal_run
        try:
            conn = book_conn(ws)
            try:
                with conn:
                    dates = customers.start_portal_range(conn, portal_run, req.from_date, req.to_date) if portal_run else {}
            finally:
                conn.close()
        except Exception as exc:
            finish(ws, "failed", f"Could not record portal run: {exc}")
            return
        cfg = settings(ws)
        if portal_run and cfg.get("VOICE_WORKER_URL") and cfg.get("VOICE_TOKEN"):
            try:
                voice.worker_call(cfg, "POST", "/api/sync", {"portal_run_at": portal_run, "portal_dates": dates, "policies": []})
            except voice.VoiceError as exc:
                log_append(ws, f"⚠ Voice service could not receive the new scrape marker: {exc}", "warn")
        log_append(ws, "▶ Phase 1: Scraping Star Health portal…")
        p1_ok = run_script(ws, PHASE1_SCRIPT, env)
        if req.mode == "book":
            book = save_to_book(ws, ws.book_csv, portal_run)
            voice_sync_quietly(ws, "after the book update")
            if ws.stop_requested:
                log_append(ws, "🛑 Stopped — customers read so far are saved in the book.", "err")
                finish(ws, "stopped", f"Stopped — {book['read']} customer(s) read so far are saved in the book.")
            elif book["read"] and not p1_ok:
                finish(ws, "partial", f"Customer book fetch incomplete — {book['read']} records read so far are kept.",
                       count=book["read"])
            elif p1_ok:
                msg = (f"Customer book updated — {book['read']} customer(s) read: "
                       f"{book['added']} new, {book['updated']} updated.")
                log_append(ws, "✅ " + msg, "ok")
                finish(ws, "book_done", msg, count=book["read"])
            else:
                msg = f"Updating the customer book failed: {ws.last_error}" if ws.last_error else \
                      "Updating the customer book failed — see the log."
                log_append(ws, "❌ " + msg, "err")
                finish(ws, "failed", msg)
            return
        save_to_book(ws, ws.csv, portal_run)
        voice_sync_quietly(ws, "after the scrape")
        if ws.stop_requested:
            log_append(ws, "🛑 Scrape stopped by user.", "err")
            finish(ws, "stopped", "Scrape stopped — customers scraped so far are kept.")
            return
        count = len(read_rows(ws))
        if not count:
            if p1_ok:
                msg = "No customers found for this date range — nothing to send."
                log_append(ws, "ℹ️  " + msg, "warn")
                finish(ws, "scrape_done", msg, count=0)
            else:
                msg = (f"Scraping failed: {ws.last_error}" if ws.last_error
                       else "Scraping failed — see the log (portal login timed out, Chrome or the portal not reachable…).")
                log_append(ws, "❌ " + msg, "err")
                finish(ws, "failed", msg)
            return
        if not p1_ok:
            msg = f"Scraping stopped mid-way — {count} customer(s) saved so far. Check the log before sending."
            log_append(ws, "⚠  " + msg, "warn")
            finish(ws, "partial", msg, count=count)
        elif req.mode == "grace":
            msg = f"Grace period scrape complete — {count} customer(s). Download the CSV."
            log_append(ws, "✅ " + msg, "ok")
            finish(ws, "grace_done", msg, count=count)
        else:
            msg = f"Scraping complete — {count} customer(s). Review and confirm sending."
            log_append(ws, "✅ " + msg, "ok")
            finish(ws, "scrape_done", msg, count=count)

    launch_worker(ws, worker)
    return {"status": "started"}


# ── Customer book ────────────────────────────────────────────────────────────
def book_conn(ws: Workspace):
    return customers.connect(ws.book_db)


# ── Voice calling: the dashboard's Calls tab talks to the cloud helper through here ──
def voice_sync_quietly(ws: Workspace, why: str):
    """Send fresh policies to the cloud helper after a scrape. Never fails the run."""
    s = settings(ws)
    if not str(s.get("VOICE_WORKER_URL") or "").strip():
        return
    try:
        conn = book_conn(ws)
        try:
            r = voice.sync(s, conn, datetime.now().date())
        finally:
            conn.close()
        log_append(ws, f"📞 Voice calling updated: {r.get('upserted', 0)} policy(ies) sent"
                       + (f", {r['renewed_now']} newly renewed" if r.get("renewed_now") else ""), "ok")
    except Exception as e:
        log_append(ws, f"⚠  Voice calling not updated {why}: {e}", "warn")


def voice_relay(ws: Workspace, method: str, path: str, body: dict = None):
    try:
        return voice.worker_call(settings(ws), method, path, body)
    except voice.VoiceError as e:
        return JSONResponse(status_code=e.status, content=e.payload or {"error": str(e)})


def _q(value: str) -> str:
    from urllib.parse import quote
    return quote(str(value), safe="")


class VoiceBatchRequest(BaseModel):
    policy_nos: List[str]
    skip_dad: bool = False


class VoiceBatchAction(BaseModel):
    id: str = ""


@app.post("/api/voice/sync")
def voice_sync(force: bool = False, ws: Workspace = Depends(workspace_for)):
    """Opening Calls skips the upload when nothing changed; Refresh (force=1) always sends everything."""
    try:
        conn = book_conn(ws)
        try:
            return voice.sync(settings(ws), conn, datetime.now().date(), force=force)
        finally:
            conn.close()
    except voice.VoiceError as e:
        return JSONResponse(status_code=e.status, content=e.payload or {"error": str(e)})


@app.get("/api/voice/candidates")
def voice_candidates(ws: Workspace = Depends(workspace_for)):
    result = voice_relay(ws, "GET", "/api/candidates")
    if not isinstance(result, dict) or not result.get("candidates"):
        return result
    # Local CSV only. Never carry a WhatsApp result to another term, phone or scrape.
    reminders = {(r.get("policy_no"), customers.iso_date(r.get("expiry_date")),
                  customers.ten_digits(r.get("mobile")), r["portal_run_at"]): r
                 for r in read_rows(ws) if r.get("portal_run_at") and r.get("reminder_sent")}
    for policy in result["candidates"]:
        row = reminders.get((policy.get("policy_no"), policy.get("to_date"),
                             customers.ten_digits(policy.get("mobile")), policy.get("portal_run_at")))
        if not row:
            continue
        if row.get("reminder_from") and row.get("reminder_to"):
            result["reminder_range"] = [row["reminder_from"], row["reminder_to"]]
        state = row.get("send_status", "")
        if row.get("send_target") == "test":
            label = "Test only"
        elif state == "Sent" and row.get("send_target") == "customer":
            label = "Sent"
        elif state.startswith("Already sent"):
            label = "Previously logged"
        elif state.startswith(("Failed", "Unconfirmed")):
            label = state.split(":")[0]
        else:
            label = "Skipped" if state else "Pending"
        policy["whatsapp_reminder"] = label
    return result


@app.post("/api/voice/batches")
def voice_create_batch(req: VoiceBatchRequest, ws: Workspace = Depends(workspace_for)):
    return voice_relay(ws, "POST", "/api/batches", {"policy_nos": req.policy_nos, "skip_dad": req.skip_dad})


@app.get("/api/voice/batches")
def voice_list_batches(ws: Workspace = Depends(workspace_for)):
    return voice_relay(ws, "GET", "/api/batches")


@app.get("/api/voice/batch")
def voice_current_batch(ws: Workspace = Depends(workspace_for)):
    return voice_relay(ws, "GET", "/api/batches/current")


def _batch_id(ws: Workspace, req: VoiceBatchAction):
    if req.id:
        return req.id
    cur = voice_relay(ws, "GET", "/api/batches/current")
    if isinstance(cur, JSONResponse):
        return cur
    return ((cur or {}).get("batch") or {}).get("id") or JSONResponse(status_code=404, content={"error": "No batch"})


@app.post("/api/voice/batch/cancel")
def voice_cancel_batch(req: VoiceBatchAction = VoiceBatchAction(), ws: Workspace = Depends(workspace_for)):
    bid = _batch_id(ws, req)
    return bid if isinstance(bid, JSONResponse) else voice_relay(ws, "POST", f"/api/batches/{_q(bid)}/cancel")


@app.post("/api/voice/batch/skip-dad")
def voice_skip_dad(req: VoiceBatchAction = VoiceBatchAction(), ws: Workspace = Depends(workspace_for)):
    bid = _batch_id(ws, req)
    return bid if isinstance(bid, JSONResponse) else voice_relay(ws, "POST", f"/api/batches/{_q(bid)}/skip-dad")


class VoiceBatchRemove(BaseModel):
    id: str = ""
    policy_no: str


@app.post("/api/voice/batch/remove")
def voice_remove_from_batch(req: VoiceBatchRemove, ws: Workspace = Depends(workspace_for)):
    """Take one customer out of the current batch: they are not called."""
    bid = _batch_id(ws, VoiceBatchAction(id=req.id))
    return bid if isinstance(bid, JSONResponse) else voice_relay(
        ws, "POST", f"/api/batches/{_q(bid)}/remove", {"policy_no": req.policy_no})


@app.get("/api/voice/overview")
def voice_overview(ws: Workspace = Depends(workspace_for)):
    return voice_relay(ws, "GET", "/api/overview")


@app.get("/api/voice/settings")
def voice_get_settings(ws: Workspace = Depends(workspace_for)):
    return voice_relay(ws, "GET", "/api/settings")


@app.put("/api/voice/settings")
def voice_put_settings(body: dict, ws: Workspace = Depends(workspace_for)):
    allowed = {"sarvamBalanceInr", "sarvamBalanceAt", "sarvamLowBalanceInr"}
    return voice_relay(ws, "PUT", "/api/settings", {k: v for k, v in body.items() if k in allowed})


@app.patch("/api/voice/contacts/{mobile}")
def voice_patch_contact(mobile: str, body: dict, ws: Workspace = Depends(workspace_for)):
    allowed = {"preferred_language", "call_consent", "do_not_call", "family_ok", "wrong_number"}
    return voice_relay(ws, "PATCH", f"/api/contacts/{_q(mobile)}", {k: v for k, v in body.items() if k in allowed})


@app.post("/api/voice/todos/{todo_id}/done")
def voice_todo_done(todo_id: str, ws: Workspace = Depends(workspace_for)):
    return voice_relay(ws, "POST", f"/api/todos/{_q(todo_id)}/done")


@app.get("/api/voice/calls/{call_id}")
def voice_call_detail(call_id: str, ws: Workspace = Depends(workspace_for)):
    return voice_relay(ws, "GET", f"/api/calls/{_q(call_id)}")


@app.get("/api/voice/upcoming")
def voice_upcoming(ws: Workspace = Depends(workspace_for)):
    return voice_relay(ws, "GET", "/api/upcoming")


@app.post("/api/voice/send-dad-link")
def voice_send_dad_link(req: VoiceBatchAction = VoiceBatchAction(), ws: Workspace = Depends(workspace_for)):
    """Send Dad the waiting batch's approval link — or, when the operator approved without him,
    the FYI — from the operator's own WhatsApp."""
    target_path = f"/api/batches/{_q(req.id)}" if req.id else "/api/batches/current"
    cur = voice_relay(ws, "GET", target_path)
    if isinstance(cur, JSONResponse):
        return cur
    b = (cur or {}).get("batch") or {}
    pols = (cur or {}).get("policies") or []
    if b.get("state") == "awaiting_dad" and b.get("approval_url"):
        text = voice.dad_link_text(b["approval_url"], len(pols))
    elif b.get("dad_approval") == "skipped_by_operator" and b.get("state") in ("approved", "calling"):
        text = voice.fyi_text(list(dict.fromkeys(p.get("name", "") for p in pols if p.get("dad_excluded") is None and not p.get("portal_skipped"))))
    else:
        return JSONResponse(status_code=409, content={"error": "Nothing to send to Dad — no batch is waiting for him"})
    cfg = settings(ws)
    job = voice.dad_link_job(cfg, text)
    if not job["to"]:
        return JSONResponse(status_code=400, content={"error": "Check the WhatsApp test number or Dad’s number in Settings."})
    target = ("test number" if cfg["SAFE_TEST_MODE"] else "Dad") + " ••••" + job["to"][-4:]
    batch_id = b.get("id")
    if not try_begin(ws, "dadlink", "dadlink"):
        return JSONResponse(status_code=409, content={"error": "Busy — wait for the current run to finish"})
    path = os.path.join(ws.dir, "dad_link_job.json")
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(job, f, ensure_ascii=False)
    except OSError:
        finish(ws, "failed", "Could not prepare the WhatsApp message.", batch_id=batch_id)
        return JSONResponse(status_code=500, content={"error": "Could not prepare the WhatsApp message."})
    env = ws.script_env(DAD_LINK_JOB=path, DAD_LINK_TEST=int(cfg["SAFE_TEST_MODE"]))
    log_append(ws, f"▶ Sending the call list to {target} on WhatsApp…")

    def worker():
        try:
            ok = run_script(ws, DAD_LINK_SCRIPT, env)
        finally:
            try:
                os.remove(path)
            except OSError:
                pass
        if ws.stop_requested:
            finish(ws, "stopped", f"Stopped. Check the chat with {target} before retrying.", batch_id=batch_id)
        elif ok:
            finish(ws, "dadlink_done", f"WhatsApp marked the message to {target} as sent.", batch_id=batch_id)
        else:
            detail = (ws.last_error or "Check the Dashboard run log.")[:240]
            msg = f"WhatsApp send to {target} not confirmed. {detail}"
            log_append(ws, msg, "err")
            finish(ws, "failed", msg, batch_id=batch_id)

    launch_worker(ws, worker)
    return {"status": "started", "text": text}


@app.post("/api/voice/policies/{policy_no:path}/cancel-retry")
def voice_cancel_retry(policy_no: str, ws: Workspace = Depends(workspace_for)):
    return voice_relay(ws, "POST", f"/api/policies/{_q(policy_no)}/cancel-retry")


@app.get("/api/customers")
def list_customers(q: str = "", ws: Workspace = Depends(workspace_for)):
    conn = book_conn(ws)
    try:
        return {"summary": customers.summary(conn),
                "customers": customers.customers(conn, q, settings(ws)["ADVISOR_PHONE"], limit=None)}
    finally:
        conn.close()


@app.get("/api/customers/summary")
def customers_summary(ws: Workspace = Depends(workspace_for)):
    """The book's numbers only — for the Dashboard's 'Coming up' tiles."""
    if not os.path.exists(ws.book_db):
        return dict(policies=0, due_7_days=0, due_30_days=0, renewed_30_days=0, lapsed_30_days=0)
    conn = book_conn(ws)
    try:
        return customers.summary(conn)
    finally:
        conn.close()


@app.get("/api/customers/due")
def customers_due(start: str, end: str, ws: Workspace = Depends(workspace_for)):
    """How many policies in the customer book expire in a date range (YYYY-MM-DD) — shown
    under the run dates so dad sees roughly how many a run will find."""
    if not os.path.exists(ws.book_db):
        return {"count": None}
    conn = book_conn(ws)
    try:
        n = conn.execute("SELECT COUNT(*) FROM policies WHERE renewed_by='' AND to_date BETWEEN ? AND ?",
                         (start, end)).fetchone()[0]
        return {"count": n}
    finally:
        conn.close()


@app.post("/api/open/pdfs")
def open_pdf_folder(ws: Workspace = Depends(workspace_for)):
    """Desktop install: open this computer's renewal-PDF folder in Finder / Explorer."""
    laptop_only()
    folder = os.path.join(ws.dir, "downloads")
    os.makedirs(folder, exist_ok=True)
    if sys.platform == "win32":
        os.startfile(folder)                 # noqa: S606 — a local folder on this computer
    elif sys.platform == "darwin":
        subprocess.Popen(["open", folder])
    else:
        subprocess.Popen(["xdg-open", folder])
    return {"folder": folder}


@app.get("/api/customers/{key:path}")
def get_customer(key: str, ws: Workspace = Depends(workspace_for)):
    conn = book_conn(ws)
    try:
        c = customers.customer(conn, key, settings(ws)["ADVISOR_PHONE"])
    finally:
        conn.close()
    if not c["policies"]:
        raise HTTPException(status_code=404, detail="No such customer")
    return c


class MobileRequest(BaseModel):
    mobile: str

@app.post("/api/customers/policy/{policy_no:path}/mobile")
def set_policy_mobile(policy_no: str, req: MobileRequest, ws: Workspace = Depends(workspace_for)):
    conn = book_conn(ws)
    try:
        if not customers.set_mobile(conn, policy_no, req.mobile):
            raise HTTPException(status_code=404, detail="No such policy")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    finally:
        conn.close()
    return {"status": "ok"}


REPORT_MAX_BYTES = 20 * 1024 * 1024

@app.post("/api/customers/report")
async def upload_report(file: UploadFile = File(...), ws: Workspace = Depends(workspace_for)):
    """The portal's premium report (.xlsx / .xls / .csv) → policies, endorsements and renewal links.
    The uploaded file is deleted once it's read — the book keeps what's needed."""
    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in (".xlsx", ".xlsm", ".xls", ".csv"):
        raise HTTPException(status_code=400, detail="Upload the report as it was downloaded: .xlsx, .xls or .csv")
    data = await file.read(REPORT_MAX_BYTES + 1)
    if len(data) > REPORT_MAX_BYTES:
        raise HTTPException(status_code=400, detail="That file is over 20 MB — download a shorter date range")
    tmp = os.path.join(ws.dir, f".report_upload{ext}")
    with open(tmp, "wb") as f:
        f.write(data)
    def ingest():   # SQLite: open, use and close the connection in the same thread
        conn = book_conn(ws)
        try:
            return customers.ingest_report(conn, tmp)
        finally:
            conn.close()
    try:
        result = await asyncio.to_thread(ingest)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Couldn't read that file: {e}"[:300])
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    log_append(ws, f"📇 Premium report: {result['added']} new, {result['updated']} updated policies, "
                   f"{result['renewals_linked']} renewal(s) linked, {result['endorsements']} endorsement(s)", "ok")
    return {"status": "ok", **result}


class ConfirmSendRequest(BaseModel):
    excluded: List[str] = []
    revision: str = ""


@app.patch("/api/renewals/confirm-send")
def confirm_send(req: ConfirmSendRequest, ws: Workspace = Depends(workspace_for)):
    with ws.start_lock:
        if ws.running or ws.checking:
            return {"error": "Another operation is running. Review the list again when it finishes."}
        return _confirm_selection(ws, req)


def _confirm_selection(ws: Workspace, req: ConfirmSendRequest):
    reviewed = None
    if req.revision:
        current = _pending_snapshot(ws)
        if current["revision"] != req.revision:
            return {"error": "The list or test settings changed. Close and reopen review before sending."}
        reviewed = {_clean_str(c.get("policy_no")) for c in current["customers"]}
        if "" in reviewed or len(reviewed) != len(current["customers"]):
            return {"error": "Missing or duplicate policy numbers. Fetch a fresh list."}
        if not reviewed.difference(_clean_str(p) for p in req.excluded):
            return {"error": "Select at least one policy."}
    if not os.path.exists(ws.csv):
        return {"error": "renewals.csv not found"}
    try:
        with open(ws.csv, newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            fieldnames = list(reader.fieldnames or [])
            rows = list(reader)
        if "send_whatsapp" not in fieldnames:
            fieldnames.append("send_whatsapp")
        excluded = {_clean_str(p) for p in req.excluded}
        addon_map = _policy_addon_lookup(ws, [r.get("policy_no", "") for r in rows])
        for row in rows:
            pno = _clean_str(row.get("policy_no", ""))
            skip = pno in excluded or (reviewed is not None and pno not in reviewed)
            row["send_whatsapp"] = "No" if skip else "Yes"
            if pno in addon_map:
                tmp_item = dict(row)
                _apply_effective_addon(tmp_item, addon_map[pno])
                if tmp_item.get("premium"):
                    row["premium"] = tmp_item["premium"]
        tmp = ws.csv + ".tmp"
        with open(tmp, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)
        safe_replace(tmp, ws.csv)
        n_ex = sum(r["send_whatsapp"] == "No" for r in rows)
        return {"confirmed": len(rows) - n_ex, "excluded": n_ex,
                "revision": _pending_snapshot(ws)["revision"]}
    except Exception as e:
        return {"error": str(e)}


class Phase2Request(BaseModel):
    revision: str = ""
    mode: str
    from_date: str
    to_date: str

@app.post("/api/run-phase2")
def start_phase2(req: Phase2Request, ws: Workspace = Depends(workspace_for)):
    """Send WhatsApp messages for the reviewed customers, in the background."""
    s = settings(ws)
    if s["SAFE_TEST_MODE"] and not _show_phone(s["TEST_NUMBER"]):
        return {"status": "error", "message": "Test mode is on but there's no test number — add it in Settings "
                                              "(or turn test mode off for real customers). Nothing was sent."}
    with ws.start_lock:
        if LAPTOP_MODE and UPDATE["installing"]:
            return {"status": "error", "message": "An update is installing — wait for the dashboard to reopen."}
        if ws.running or ws.checking:
            return {"status": "error", "message": "The daily check is running — try again in a minute." if ws.checking else "Already running"}
        if req.revision:
            current = _pending_snapshot(ws)
            if current["revision"] != req.revision or current["mode"] != req.mode:
                return {"status": "error", "message": "Selection changed. Close and reopen review."}
        begin(ws, "send", req.mode)
    env = ws.script_env(RENEWAL_MODE=req.mode, RENEWAL_FROM=req.from_date, RENEWAL_TO=req.to_date)
    log_append(ws, "▶ Phase 2: Sending WhatsApp messages…")

    def worker():
        run_sync(ws, "before sending")       # know what the other computer sent a moment ago
        if req.revision:
            try:
                unchanged = _pending_snapshot(ws)["revision"] == req.revision
            except Exception:
                unchanged = False
            if not unchanged:
                finish(ws, "failed", "The list changed or could not be verified after sync. Review again before sending.")
                return
        p2_ok = run_script(ws, PHASE2_SCRIPT, env)
        summary = csv_summary(ws)
        counts = {"sent": summary["sent"], "not_sent": summary["not_sent"]}
        if ws.stop_requested:
            log_append(ws, "🛑 Sending stopped by user.", "err")
            finish(ws, "stopped", "Sending stopped — customers not reached yet are still pending.", **counts)
        elif p2_ok and ws.run_diagnostic.result.get("kind") == "renewal_send" and ws.run_diagnostic.result.get("not_sent"):
            finish(ws, "partial", "Some selected WhatsApp messages were not confirmed. Review the results before sending again.", **counts)
        elif p2_ok:
            msg = f"WhatsApp sending complete — {counts['sent']} sent, {counts['not_sent']} not sent."
            log_append(ws, "✅ " + msg, "ok")
            finish(ws, "send_done", msg, **counts)
        else:
            msg = (f"WhatsApp sending failed: {ws.last_error}" if ws.last_error
                   else "WhatsApp sending failed — see the log (WhatsApp Web didn't load, session expired…).")
            log_append(ws, "❌ " + msg, "err")
            finish(ws, "failed", msg, **counts)

    launch_worker(ws, worker)
    return {"status": "started"}


@app.post("/api/stop")
def stop_run(ws: Workspace = Depends(workspace_for)):
    if not ws.running:
        return {"status": "not_running"}
    ws.stop_requested = True
    log_append(ws, "⛔ Stop requested — automation will halt after current customer…", "warn")
    open(ws.stop_flag, "a").close()   # the scripts check this flag before each customer
    proc = ws.current_proc
    if proc:
        def force_stop_if_stuck():
            try:
                proc.wait(timeout=90)
            except subprocess.TimeoutExpired:
                log_append(ws, "⛔ Still running after 90s — forcing stop.", "warn")
                proc.terminate()
                # a forced stop gives the script no chance to close its Chrome (on Windows
                # at all) — close it properly here so the logins are kept
                for name in SCREEN_URLS:
                    chrome.stop(name, ws.port(name))
        threading.Thread(target=force_stop_if_stuck, daemon=True).start()
    return {"status": "stop_requested"}


# ── Health check + failure snapshots ─────────────────────────────────────────
@app.post("/api/health/check")
def health_check_now(ws: Workspace = Depends(workspace_for)):
    """Run the health check now, in the background ("Check now")."""
    if ws.running or ws.checking:
        return {"status": "error", "message": "Busy — a run or a check is already going."}
    if any(chrome.is_running(n, ws.port(n)) for n in SCREEN_URLS):
        return {"status": "error", "message": "A portal or WhatsApp screen is open — press Done on it first."}
    threading.Thread(target=run_health_check, args=(ws, "Check now"), daemon=True).start()
    return {"status": "started"}


@app.get("/api/snapshots")
def list_snapshots(ws: Workspace = Depends(workspace_for)):
    return {"snapshots": snapshots(ws)}


@app.get("/api/snapshots/{name}")
def download_snapshot(name: str, ws: Workspace = Depends(workspace_for)):
    """One snapshot (screenshot + page HTML) as a zip — what to send when a site changed."""
    if name not in snapshots(ws):
        raise HTTPException(status_code=404, detail="No such snapshot")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for ext in (".png", ".html"):
            path = os.path.join(ws.snapshot_dir, name + ext)
            if os.path.exists(path):
                z.write(path, arcname=name + ext)
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="snapshot_{ws.id}_{name}.zip"'})


# ── Remote screen: see and operate this advisor's server Chrome ──────────────
def _screen_port(ws: Workspace, name: str) -> int:
    if name not in SCREEN_URLS:
        raise HTTPException(status_code=404, detail="Unknown screen")
    port = ws.port(name)
    if not chrome.is_running(name, port):
        raise HTTPException(status_code=409, detail="That browser isn't open")
    return port


@app.post("/api/screen/{name}/open")
async def screen_open(name: str, ws: Workspace = Depends(workspace_for)):
    """Open the portal / WhatsApp browser outside a run (to log in or link WhatsApp)."""
    if name not in SCREEN_URLS:
        raise HTTPException(status_code=404, detail="Unknown screen")
    if ws.checking:
        raise HTTPException(status_code=409, detail="The daily check is using the browser — try again in a minute")
    if ws.running:
        if ws.uses(name):
            return {"status": "ok"}   # the run already has it open
        raise HTTPException(status_code=409, detail="A run is in progress — wait for it to finish")
    port = ws.port(name)
    ws.screen_seen[name] = time.time()
    if not chrome.is_running(name, port):
        await asyncio.to_thread(chrome.launch, name, port, ws.profile(name))
        await asyncio.sleep(1)
        await screen.navigate(port, SCREEN_URLS[name])
    ws._caches.pop("screens", None)
    return {"status": "ok"}


@app.post("/api/screen/{name}/close")
async def screen_close(name: str, ws: Workspace = Depends(workspace_for)):
    if ws.uses(name):
        raise HTTPException(status_code=409, detail="The run is using this browser")
    await asyncio.to_thread(chrome.stop, name, ws.port(name))
    ws._caches.pop("screens", None)
    return {"status": "ok"}


@app.get("/api/screen/{name}/shot")
async def screen_shot(name: str, ws: Workspace = Depends(workspace_for)):
    port = _screen_port(ws, name)
    ws.screen_seen[name] = time.time()
    try:
        img = await screen.screenshot(port)
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"Screen not ready: {e}")
    try:   # note whether WhatsApp is linked / the portal is logged in
        js = screen.WHATSAPP_STATE_JS if name.endswith("whatsapp") else screen.PORTAL_STATE_JS
        state = await screen.evaluate(port, js)
        expires = ""
        if name == "portal" and state == "logged_in":
            expires = await screen.cookie_expiry(port, sites.PORTAL_URL, sites.PORTAL_TOKEN_COOKIE)
        # The portal passes through its login address while it signs in with a
        # saved login — only believe "logged out" when seen twice in a row
        previous = ws._caches.get(f"seen_{name}")
        ws._caches[f"seen_{name}"] = state
        if not (name == "portal" and state == "logged_out" and previous != "logged_out"):
            ws.set_connection(name, state, expires)
        # Freshly linked WhatsApp often greets with "What's new" — close it (a run does this itself)
        if name.endswith("whatsapp") and state == "linked" and not ws.uses(name):
            await screen.evaluate(port, sites.WHATSAPP_DISMISS_POPUP_JS)
    except Exception:
        pass
    return Response(img, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


def _interactive(ws: Workspace, name: str):
    """While a run drives this browser, only allow input when the run is waiting for a person."""
    if ws.uses(name) and not (ws.attention and ws.attention["screen"] == name):
        raise HTTPException(status_code=409, detail="Watch only — the automation is using this screen")


class ClickRequest(BaseModel):
    x: float
    y: float

@app.post("/api/screen/{name}/click")
async def screen_click(name: str, req: ClickRequest, ws: Workspace = Depends(workspace_for)):
    _interactive(ws, name)
    await screen.click(_screen_port(ws, name), min(max(req.x, 0), 1), min(max(req.y, 0), 1))
    return {"status": "ok"}


class TypeRequest(BaseModel):
    text: str

@app.post("/api/screen/{name}/type")
async def screen_type(name: str, req: TypeRequest, ws: Workspace = Depends(workspace_for)):
    _interactive(ws, name)
    target = await screen.type_text(_screen_port(ws, name), req.text[:500])
    if not target:
        raise HTTPException(status_code=409, detail="There's no box to type into on this page — click one in the picture first")
    return {"status": "ok", "typed_into": target}


class KeyRequest(BaseModel):
    key: str

@app.post("/api/screen/{name}/key")
async def screen_key(name: str, req: KeyRequest, ws: Workspace = Depends(workspace_for)):
    _interactive(ws, name)
    if req.key not in screen.KEYS:
        raise HTTPException(status_code=400, detail="Unsupported key")
    await screen.press_key(_screen_port(ws, name), req.key)
    return {"status": "ok"}


# ── Updates (laptop install) ─────────────────────────────────────────────────
def laptop_only():
    if not LAPTOP_MODE:
        raise HTTPException(status_code=404, detail="Only for the desktop install")


@app.get("/api/update")
def get_update(ws: Workspace = Depends(workspace_for)):
    laptop_only()
    return update_view()


class UpdateKey(BaseModel):
    key: str = Field(max_length=300)

@app.post("/api/update/key")
async def set_update_key(req: UpdateKey, ws: Workspace = Depends(workspace_for)):
    """Save the read-only GitHub key (checked against GitHub first). It's never sent back or logged."""
    laptop_only()
    try:
        await asyncio.to_thread(updater.save_key, UPDATE_HOME, req.key)
    except updater.UpdateError as e:
        raise HTTPException(status_code=400, detail=str(e))
    await asyncio.to_thread(check_for_update)
    return update_view()


@app.post("/api/update/check")
async def update_check_now(ws: Workspace = Depends(workspace_for)):
    laptop_only()
    await asyncio.to_thread(check_for_update)
    return update_view()


@app.post("/api/update/install")
async def update_install(ws: Workspace = Depends(workspace_for)):
    """Download + verify the new version, then hand over to its installer (which restarts the app)."""
    laptop_only()
    with ws.start_lock:
        if UPDATE["installing"]:
            raise HTTPException(status_code=409, detail="An update is already installing")
        if any(w.running or w.checking for w in list(_workspaces.values())):
            raise HTTPException(status_code=409, detail="A run is going — update after it finishes")
        if not UPDATE["current"]:
            raise HTTPException(status_code=400, detail="Install the desktop package first; this is a source copy.")
        if not update_view()["available"]:
            raise HTTPException(status_code=400, detail="There's no verified newer version — check GitHub again")
        target = UPDATE["latest"]
        key = updater.read_key(UPDATE_HOME)
        UPDATE["installing"] = True
    try:
        rel = await asyncio.to_thread(updater.latest_release, key)
        if rel["version"] != target or not updater.is_newer(rel["version"], UPDATE["current"]):
            raise updater.UpdateError("The published version changed — check for updates again")
        pkg = await asyncio.to_thread(updater.download_and_verify, rel, key, os.path.join(UPDATE_HOME, "update"))
        updater.run_installer(pkg)
    except updater.UpdateError as e:
        UPDATE.update(installing=False, error=str(e))
        raise HTTPException(status_code=400, detail=str(e))
    except Exception:
        UPDATE.update(installing=False, error="The update could not be downloaded or started — check again.")
        raise HTTPException(status_code=400, detail=UPDATE["error"])
    log_append(ws, f"⬇️  Installing {rel['version']} — the dashboard reopens by itself in a few minutes", "ok")
    return {"status": "installing", "version": rel["version"]}


# ── Sync between computers (laptop install): one customer register everywhere ──
SYNC_EVERY = 5 * 60


def run_sync(ws: Workspace, why: str = "") -> dict:
    """One sync round, never two at once; never raises. Skipped when sync is off."""
    if not LAPTOP_MODE or not sync.read_key(ws.dir):
        return {}
    lock = ws._caches.setdefault("sync_lock", threading.Lock())
    if not lock.acquire(timeout=120):
        return {}
    try:
        result = sync.sync_once(ws.dir, ws.book_db, ws.history)
        problems = result.get("problems") or []
        ws._caches["sync_status"] = {"ok": not problems, "error": "; ".join(problems), **result}
        if problems and why:
            log_append(ws, f"⚠  Sync {why}: couldn't read {'; '.join(problems)}", "warn")
        got = [f"{result[k]} {label}" for k, label in (("added", "new customer(s)"), ("updated", "updated"),
                                                        ("sent", "sent record(s)"), ("wishes", "birthday wish(es)"))
               if result.get(k)]
        if got:
            log_append(ws, f"🔄 Synced with {', '.join(c['name'] for c in result['computers']) or 'the other computer'}: "
                           + ", ".join(got), "ok")
        return result
    except Exception as e:
        ws._caches["sync_status"] = {"ok": False, "error": str(e),
                                     "at": datetime.now().isoformat(timespec="seconds")}
        if why == "before sending":
            log_append(ws, f"⚠  Couldn't sync with the other computer before sending ({e}). Anything it sent in "
                           "the last few minutes isn't known here — check with them if unsure.", "warn")
        elif why:
            log_append(ws, f"⚠  Sync {why} didn't work: {e}", "warn")
        return {}
    finally:
        lock.release()


async def _sync_loop():
    """Laptop install: sync shortly after start, then every 5 minutes (not during a run)."""
    await asyncio.sleep(15)
    while True:
        ws = get_workspace(LAPTOP_ID)
        if not (ws.running or ws.checking):
            await asyncio.to_thread(run_sync, ws)
        await asyncio.sleep(SYNC_EVERY)


def sync_summary(ws: Workspace) -> dict:
    """For the Dashboard: is sync on, when did it last work, with which computers, any trouble."""
    if not sync.read_key(ws.dir):
        return {"on": False}
    state = ws.cached("sync_state", os.path.join(ws.dir, "sync_state.json"), lambda: sync.load_state(ws.dir))
    st = ws._caches.get("sync_status", {})
    return {"on": True, "last": state.get("last", ""), "ok": st.get("ok", True), "error": st.get("error", ""),
            "computers": [v.get("name", "") for v in state.get("seen", {}).values()]}


def sync_view(ws: Workspace) -> dict:
    state = sync.load_state(ws.dir)
    on = bool(sync.read_key(ws.dir) and state.get("folder"))
    return {"on": on, "folder": state.get("folder", ""), "name": state.get("name", ""),
            "status": ws._caches.get("sync_status", {}), "last": state.get("last", ""),
            "computers": [{"name": v.get("name", ""), "at": v.get("at", "")} for v in state.get("seen", {}).values()],
            "suggested": [] if on else sync.drive_folders()}


@app.get("/api/sync")
def get_sync(ws: Workspace = Depends(workspace_for)):
    laptop_only()
    return sync_view(ws)


class SyncSetup(BaseModel):
    folder: str
    passphrase: str
    name: str = ""


@app.post("/api/sync/setup")
async def setup_sync(req: SyncSetup, ws: Workspace = Depends(workspace_for)):
    laptop_only()
    try:
        await asyncio.to_thread(sync.setup, ws.dir, req.folder, req.passphrase, req.name.strip())
    except sync.SyncError as e:
        raise HTTPException(status_code=400, detail=str(e))
    log_append(ws, "🔄 Sync between computers turned on", "ok")
    await asyncio.to_thread(run_sync, ws, "after turning it on")
    return sync_view(ws)


@app.get("/api/sync/code")
def sync_code(ws: Workspace = Depends(workspace_for)):
    """The sync code/passphrase this computer uses — to type on the next computer. This computer only."""
    laptop_only()
    return {"code": sync.read_code(ws.dir)}


@app.get("/api/sync/new-code")
def sync_new_code(ws: Workspace = Depends(workspace_for)):
    laptop_only()
    return {"code": sync.new_code()}


@app.post("/api/sync/now")
async def sync_now(ws: Workspace = Depends(workspace_for)):
    laptop_only()
    if ws.running:
        raise HTTPException(status_code=409, detail="A run is going — it syncs by itself when it finishes")
    await asyncio.to_thread(run_sync, ws, "now")
    return sync_view(ws)


@app.post("/api/sync/off")
def sync_off(ws: Workspace = Depends(workspace_for)):
    laptop_only()
    sync.turn_off(ws.dir)
    ws._caches.pop("sync_status", None)
    return sync_view(ws)


# ── Birthday wishes ─────────────────────────────────────────────────────────
def birthday_list(ws: Workspace) -> list:
    """Today's (and the last 2 days') birthdays, each number with its card design and caption
    already chosen — so the preview dad sees is exactly what goes out."""
    if not os.path.exists(ws.book_db):
        return []
    conn = customers.connect(ws.book_db)
    try:
        groups = customers.birthdays(conn)
    finally:
        conn.close()
    s = settings(ws)
    own = re.sub(r"\D", "", str(s["ADVISOR_PHONE"]))[-10:]
    groups = [g for g in groups if g["mobile"] != own]     # the portal had the advisor's own number
    used_captions, used_designs = set(), set()
    for g in groups:
        g["design"] = birthday_card.pick_design(g["people"], used=None if g["wished"] else used_designs)
        g["caption"] = birthday_card.caption(g["people"], g["days_ago"], s["ADVISOR_NAME"], s["ADVISOR_COMPANY"],
                                             used=None if g["wished"] else used_captions)
    return groups


@app.get("/api/birthdays")
def get_birthdays(ws: Workspace = Depends(workspace_for)):
    return {"enabled": bool(settings(ws)["BIRTHDAY_SENDER"]), "groups": birthday_list(ws)}


@app.get("/api/birthdays/card/{key}")
async def birthday_card_preview(key: str, ws: Workspace = Depends(workspace_for)):
    """The card exactly as it will be sent (drawn by Chrome, cached until it changes)."""
    group = next((g for g in birthday_list(ws) if g["key"] == key), None)
    if not group:
        raise HTTPException(status_code=404, detail="No birthday with that key today")
    s = settings(ws)
    page = birthday_card.card_html(group["people"], group["days_ago"], s["ADVISOR_NAME"], s["ADVISOR_COMPANY"],
                                   group["design"])
    path = os.path.join(ws.dir, "birthday_cards", "preview",
                        hashlib.sha256(page.encode()).hexdigest()[:20] + ".png")
    if not os.path.exists(path):
        try:
            await asyncio.to_thread(birthday_card.render, page, path, chrome.find_chrome())
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Couldn't draw the card: {e}")
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})


class BirthdaySend(BaseModel):
    keys: list


@app.post("/api/birthdays/send")
def send_birthdays(req: BirthdaySend, ws: Workspace = Depends(workspace_for)):
    s = settings(ws)
    if not s["BIRTHDAY_SENDER"]:
        raise HTTPException(status_code=400, detail="Birthday wishes are sent from one computer only — "
                                                    "turn it on in Settings on that computer")
    if s["SAFE_TEST_MODE"] and not _show_phone(s["TEST_NUMBER"]):
        raise HTTPException(status_code=400, detail="Test mode is on but there's no test number — add it in Settings")
    jobs = [g for g in birthday_list(ws) if g["key"] in set(req.keys) and not g["wished"]]
    if not jobs:
        raise HTTPException(status_code=400, detail="Nothing to send — everyone ticked was already wished")
    return start_birthday_run(ws, jobs, s)


@app.post("/api/birthdays/sample")
def send_birthday_sample(ws: Workspace = Depends(workspace_for)):
    """A sample card + caption to the advisor's own test number — to see what customers get.
    Works on any computer; never goes to a customer and is never recorded."""
    s = settings(ws)
    test = _show_phone(s["TEST_NUMBER"])
    if not test:
        raise HTTPException(status_code=400, detail="Add your test number in Settings first")
    people = [{"name": "Ravi Kumar", "relation": "SELF", "dob": "1980-01-01", "age": 46}]
    ws.sample_turn = getattr(ws, "sample_turn", -1) + 1           # each sample shows the next design
    job = {"key": "sample", "mobile": re.sub(r"\D", "", test)[-10:], "days_ago": 0, "people": people, "sample": True,
           "design": birthday_card.ROTATION[ws.sample_turn % len(birthday_card.ROTATION)],
           "caption": birthday_card.caption(people, 0, s["ADVISOR_NAME"], s["ADVISOR_COMPANY"])}
    return start_birthday_run(ws, [job], s)


def start_birthday_run(ws: Workspace, jobs: list, s: dict):
    if not try_begin(ws, "send", "birthday"):
        raise HTTPException(status_code=409, detail="The daily check is running — try again in a minute."
                            if ws.checking else "Something is already running — wait for it to finish")
    path = os.path.join(ws.dir, "birthday_jobs.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(jobs, f, ensure_ascii=False)
    env = ws.script_env(BIRTHDAY_JOBS=path, BOOK_DB=ws.book_db)
    log_append(ws, f"▶ Sending {len(jobs)} birthday wish(es)…")

    def worker():
        run_sync(ws, "before sending")
        ok = run_script(ws, BIRTHDAY_SCRIPT, env)
        left = [g for g in birthday_list(ws) if g["key"] in {j["key"] for j in jobs} and not g["wished"]]
        sent = len(jobs) - len(left)
        if ws.stop_requested:
            finish(ws, "stopped", f"Birthday wishes stopped — {sent} sent.")
        elif ok:
            msg = (f"Sample card sent to {_show_phone(s['TEST_NUMBER'])} — check your phone."
                   if jobs[0].get("sample") else
                   f"Birthday wishes sent: {sent} of {len(jobs)}." if not s["SAFE_TEST_MODE"]
                   else f"Test birthday wishes sent to {_show_phone(s['TEST_NUMBER'])} (nothing recorded as wished).")
            log_append(ws, "🎂 " + msg, "ok")
            finish(ws, "birthday_done", msg)
        else:
            msg = f"Birthday wishes failed: {ws.last_error}" if ws.last_error else "Birthday wishes failed — see the log."
            log_append(ws, "❌ " + msg, "err")
            finish(ws, "failed", msg)

    launch_worker(ws, worker)
    return {"status": "started", "count": len(jobs)}


# ── Post-Payment Renewed Schedules (isolated from Notice / Reminder flows) ───
def _resolve_schedule_pdf(ws: Workspace, policy_no: str, current_policy_no: str = "", stored_path: str = "") -> str:
    """Locate the downloaded complete Policy Schedule PDF for a renewed policy."""
    if stored_path:
        cand = stored_path if os.path.isabs(stored_path) else os.path.join(ws.dir, stored_path)
        if os.path.isfile(cand):
            return cand
    sched_dir = os.path.join(ws.dir, "downloads", "schedules")
    if os.path.isdir(sched_dir):
        keys = [k for k in (
            re.sub(r"_split\d*$", "", _clean_str(current_policy_no), flags=re.IGNORECASE),
            re.sub(r"_split\d*$", "", _clean_str(policy_no), flags=re.IGNORECASE),
        ) if k]
        for k in keys:
            matches = glob.glob(os.path.join(sched_dir, f"*{k}*.pdf"))
            if matches:
                matches.sort(key=os.path.getmtime, reverse=True)
                return matches[0]
    return ""


def _schedule_rows(ws: Workspace) -> list:
    """Return renewed policies enriched with new policy number, Policy Schedule PDF status, and WhatsApp send status."""
    if not os.path.exists(ws.book_db):
        return []
    import phase4_schedules as p4
    s = settings(ws)
    conn = book_conn(ws)
    try:
        rows = [dict(r) for r in conn.execute(
            """SELECT policy_no, previous_policy_no, renewed_by, proposer_name, product,
                      premium, cumulative_bonus, sum_insured, from_date, to_date, mobile,
                      manual_status, renewed_date, schedule_pdf_path, schedule_sent_at, updated_at
               FROM policies
               WHERE manual_status = 'renewed'
                  OR renewed_by != ''
                  OR schedule_pdf_path != ''
               ORDER BY COALESCE(NULLIF(renewed_date, ''), to_date, updated_at) DESC, proposer_name ASC"""
        ).fetchall()]
        by_pno = {_clean_str(r["policy_no"]): r for r in rows}
        db_members = {}
        for m in conn.execute("SELECT policy_no, name, relation, dob FROM members ORDER BY policy_no, n").fetchall():
            db_members.setdefault(_clean_str(m["policy_no"]), []).append({
                "name": customers.title_case(m["name"] or ""),
                "relation": (m["relation"] or "Insured").title(),
                "dob": m["dob"] or "",
                "age": "",
                "id_card": "",
            })
    finally:
        conn.close()

    # Collapse new-term rows onto their parent renewed row if both appear in this set
    renewed_targets = {r["renewed_by"] for r in by_pno.values() if r.get("renewed_by")}
    out = []
    for r in rows:
        pno = _clean_str(r["policy_no"])
        if pno in renewed_targets and r.get("previous_policy_no") in by_pno:
            continue
        curr_pno = _clean_str(r["renewed_by"]) or pno
        linked = by_pno.get(curr_pno, {}) if curr_pno != pno else {}
        stored = (r["schedule_pdf_path"] or "") or (linked.get("schedule_pdf_path") or "")
        sched_path = _resolve_schedule_pdf(ws, pno, curr_pno, stored)
        sent_at = (r["schedule_sent_at"] or "") or (linked.get("schedule_sent_at") or "")
        ren_date = _iso_to_ddmmyyyy(r["renewed_date"] or linked.get("renewed_date") or "")
        from_d = _iso_to_ddmmyyyy(linked.get("from_date") or r["from_date"] or "")
        to_d = _iso_to_ddmmyyyy(linked.get("to_date") or r["to_date"] or "")
        sum_val = linked.get("sum_insured") or r["sum_insured"] or ""
        prem_val = linked.get("premium") or r["premium"] or ""
        bonus_val = r["cumulative_bonus"] or linked.get("cumulative_bonus") or ""
        mob_val = r["mobile"] or linked.get("mobile") or ""

        sched_details = customers.extract_schedule_details(sched_path) if sched_path else {}
        if sched_details.get("from_date"):
            from_d = _iso_to_ddmmyyyy(sched_details["from_date"]) or from_d
        if sched_details.get("to_date"):
            to_d = _iso_to_ddmmyyyy(sched_details["to_date"]) or to_d
        if sched_details.get("sum_insured") and int(sched_details["sum_insured"] or 0) > 0:
            sum_val = sched_details["sum_insured"]
        if sched_details.get("cumulative_bonus") and int(sched_details["cumulative_bonus"] or 0) > 0:
            bonus_val = sched_details["cumulative_bonus"]
        members_list = sched_details.get("members") or db_members.get(curr_pno) or db_members.get(pno) or []
        sched_warnings = []
        if sched_path:
            if not (sched_details.get("from_date") and sched_details.get("to_date")):
                sched_warnings.append("Could not read new policy period from schedule PDF")
            if not sched_details.get("members"):
                sched_warnings.append("Could not read insured members from schedule PDF")
            if not sched_details.get("sum_insured"):
                sched_warnings.append("Could not read Basic Sum Insured from schedule PDF")

        item = {
            "policy_no": pno,
            "current_policy_no": curr_pno,
            "name": r["proposer_name"] or linked.get("proposer_name") or "",
            "product_type": r["product"] or linked.get("product") or "",
            "mobile": mob_val,
            "premium": config.format_inr(prem_val),
            "sum_insured": sum_val,
            "cumulative_bonus": config.format_inr(bonus_val),
            "renewed_date": ren_date,
            "from_date": from_d,
            "to_date": to_d,
            "expiry_date": _iso_to_ddmmyyyy(r["to_date"]),
            "has_schedule_pdf": bool(sched_path),
            "schedule_pdf_path": sched_path,
            "schedule_sent_at": sent_at,
            "scheme": sched_details.get("scheme") or "",
            "zone": sched_details.get("zone") or "",
            "inception_date": sched_details.get("inception_date") or "",
            "policy_year": sched_details.get("policy_year") or "",
            "nominee": sched_details.get("nominee") or "",
            "members": members_list,
            "sec80d_page": sched_details.get("sec80d_page"),
            "schedule_total_pages": sched_details.get("total_pages") or 0,
            "schedule_warnings": sched_warnings,
        }
        item["preview_message"] = p4.build_schedule_message(
            item, s.get("ADVISOR_NAME", ""), s.get("ADVISOR_COMPANY", "")
        )
        out.append(item)
    return out


@app.get("/api/schedules")
def get_schedules(ws: Workspace = Depends(workspace_for)):
    rows = _schedule_rows(ws)
    for r in rows:
        r.pop("schedule_pdf_path", None)
    return {"rows": rows}


@app.get("/api/schedules/pdf/{policy_no:path}")
def view_schedule_pdf(policy_no: str, download: bool = False, ws: Workspace = Depends(workspace_for)):
    pno = _clean_str(policy_no)
    row = next((r for r in _schedule_rows(ws) if r["policy_no"] == pno or r["current_policy_no"] == pno), None)
    if not row or not row.get("schedule_pdf_path"):
        raise HTTPException(status_code=404, detail="Policy Schedule PDF not downloaded yet for this policy")
    path = row["schedule_pdf_path"]
    if not os.path.isfile(path):
        raise HTTPException(status_code=404, detail="Policy Schedule PDF file not found on disk")
    disposition = "attachment" if download else "inline"
    return FileResponse(
        path,
        media_type="application/pdf",
        headers={"Content-Disposition": f'{disposition}; filename="{os.path.basename(path)}"'},
    )


class ScheduleFetchRequest(BaseModel):
    filter_range: str = "last7Days"
    from_date: str = ""
    to_date: str = ""
    force: bool = False
    fallback_policies: list = Field(default_factory=list)


@app.post("/api/schedules/fetch")
def fetch_schedules_endpoint(req: ScheduleFetchRequest, ws: Workspace = Depends(workspace_for)):
    try:
        retry = None if req.fallback_policies else diagnostics.schedule_retry(req.filter_range, req.from_date, req.to_date)
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="Choose a valid schedule date range.")
    if not try_begin(ws, "scrape", "schedules"):
        return {"status": "error", "message": "The daily check is running — try again in a minute." if ws.checking else "Already running"}
    ws.retry_info = retry
    extra_env = {
        "SCHEDULE_ACTION": "fetch",
        "BOOK_DB": ws.book_db,
        "SCHEDULES_DIR": os.path.join(ws.dir, "downloads", "schedules"),
        "RENEWED_FILTER": req.filter_range or "last7Days",
        "SCHEDULE_FROM": req.from_date or "",
        "SCHEDULE_TO": req.to_date or "",
        "FORCE_REDOWNLOAD": "1" if req.force else "0",
    }
    if req.fallback_policies:
        extra_env["SCHEDULE_FALLBACK_LIST"] = json.dumps(req.fallback_policies)
        log_append(ws, f"=== Fetching {len(req.fallback_policies)} Policy Schedule(s) via Certificate of Insurance fallback ===")
    else:
        log_append(ws, f"=== Fetching Renewed Policies & Policy Schedules ({req.filter_range}) ===")
    env = ws.script_env(**extra_env)

    def worker():
        run_sync(ws, "before schedule fetch")
        ok = run_script(ws, SCHEDULES_SCRIPT, env)
        # Individual records are committed as they arrive, even on a partial run.
        result = ws.run_diagnostic.result
        if ok or result.get("inspected"):
            run_sync(ws, "after schedule fetch")
            voice_sync_quietly(ws, "after the Renewed fetch")
        ws._caches.clear()
        if ws.stop_requested:
            finish(ws, "stopped", "Policy Schedule fetch stopped — schedules downloaded so far are kept.")
        elif result.get("kind") == "schedule_fetch" and (result.get("missing") or not result.get("scan_complete")):
            ready, inspected = result["ready"], result["inspected"]
            msg = f"{ready} of {inspected} inspected schedules ready."
            if not result["scan_complete"]:
                msg += " The portal list may be incomplete."
            if inspected or ready:
                finish(ws, "partial", msg + " Saved PDFs are kept.")
            else:
                finish(ws, "failed", "Could not complete the schedule fetch.")
        elif ok:
            msg = "Renewed policies & Policy Schedules updated."
            log_append(ws, "✅ " + msg, "ok")
            finish(ws, "schedules_done", msg)
        else:
            msg = f"Schedule fetch failed: {ws.last_error}" if ws.last_error else "Schedule fetch failed — see the log."
            log_append(ws, "❌ " + msg, "err")
            finish(ws, "failed", msg)

    launch_worker(ws, worker)
    return {"status": "started"}


@app.post("/api/run-issues/{issue_id}/retry")
def retry_run_issue(issue_id: str, ws: Workspace = Depends(workspace_for)):
    with ws.issue_lock:
        issue = next((i for i in ws.issues if i["id"] == issue_id), None)
    if not issue or (issue["phase"], issue["mode"]) != ("scrape", "schedules") or not issue.get("retry"):
        raise HTTPException(status_code=409, detail="This issue cannot be retried automatically. Review the operation.")
    try:
        req = ScheduleFetchRequest(**diagnostics.retry_request(issue["retry"]))
    except (KeyError, ValueError, TypeError):
        raise HTTPException(status_code=400, detail="Choose a fresh date range and fetch again.")
    return fetch_schedules_endpoint(req, ws)


@app.post("/api/run-issues/{issue_id}/dismiss")
def dismiss_run_issue(issue_id: str, ws: Workspace = Depends(workspace_for)):
    with ws.issue_lock:
        remaining = [i for i in ws.issues if i["id"] != issue_id]
        diagnostics.save_issues(ws.issue_path, remaining)
        ws.issues = remaining
    return {"status": "ok"}


class ScheduleSendRequest(BaseModel):
    policy_nos: list
    force_resend: bool = False


@app.post("/api/schedules/preview")
def preview_schedules_endpoint(req: ScheduleSendRequest, ws: Workspace = Depends(workspace_for)):
    import phase4_schedules as p4
    s = settings(ws)
    selected = {_clean_str(p) for p in req.policy_nos if _clean_str(p)}
    all_rows = _schedule_rows(ws)
    picked = [
        r for r in all_rows
        if (r["policy_no"] in selected or r["current_policy_no"] in selected) and r.get("has_schedule_pdf")
    ]
    already_sent = [
        {
            "policy_no": r["policy_no"],
            "current_policy_no": r["current_policy_no"],
            "name": r["name"],
            "mobile": r["mobile"],
            "schedule_sent_at": r["schedule_sent_at"],
        }
        for r in picked if r.get("schedule_sent_at")
    ]
    jobs = picked if req.force_resend else [r for r in picked if not r.get("schedule_sent_at")]
    groups = p4.group_schedule_jobs(jobs)
    adv_name = s.get("ADVISOR_NAME", "")
    adv_comp = s.get("ADVISOR_COMPANY", "")

    group_summaries = []
    sample_family = ""
    sample_single = ""
    for part_jobs, part, parts, total in groups:
        if len(part_jobs) > 1 and not sample_family:
            sample_family = p4.build_family_schedule_message(part_jobs, adv_name, adv_comp, part, parts, total)
        elif len(part_jobs) == 1 and not sample_single:
            sample_single = p4.build_schedule_message(part_jobs[0], adv_name, adv_comp)
        group_summaries.append({
            "mobile": part_jobs[0].get("mobile", "") or "Missing",
            "count": len(part_jobs),
            "names": [j.get("name", "") for j in part_jobs],
            "policies": [re.sub(r"_split\d*$", "", _clean_str(j.get("current_policy_no") or j.get("policy_no")), flags=re.IGNORECASE) for j in part_jobs],
        })

    return {
        "policy_count": len(jobs),
        "group_count": len(groups),
        "has_grouped": any(len(g[0]) > 1 for g in groups),
        "already_sent": already_sent,
        "groups": group_summaries,
        "preview_message": sample_family or sample_single,
    }


@app.post("/api/schedules/send")
def send_schedules_endpoint(req: ScheduleSendRequest, ws: Workspace = Depends(workspace_for)):
    import phase4_schedules as p4
    s = settings(ws)
    if s["SAFE_TEST_MODE"] and not _show_phone(s["TEST_NUMBER"]):
        raise HTTPException(status_code=400, detail="Test mode is on but there's no test number — add it in Settings")
    selected = {_clean_str(p) for p in req.policy_nos if _clean_str(p)}
    all_rows = _schedule_rows(ws)
    picked = [
        r for r in all_rows
        if (r["policy_no"] in selected or r["current_policy_no"] in selected) and r.get("has_schedule_pdf")
    ]
    if not picked:
        raise HTTPException(status_code=400, detail="Select at least one renewed policy that has a Policy Schedule PDF downloaded")
    jobs = picked if req.force_resend else [r for r in picked if not r.get("schedule_sent_at")]
    if not jobs:
        raise HTTPException(status_code=400, detail="All selected schedules were already sent on WhatsApp — tick 'Send again' in Review to resend")
    if not try_begin(ws, "send", "schedules"):
        raise HTTPException(status_code=409, detail="Already running — wait for it to finish")

    groups = p4.group_schedule_jobs(jobs)
    jobs_path = os.path.join(ws.dir, "schedule_jobs.json")
    with open(jobs_path, "w", encoding="utf-8") as f:
        json.dump(jobs, f, ensure_ascii=False)
    env = ws.script_env(
        SCHEDULE_ACTION="send",
        SCHEDULE_JOBS=jobs_path,
        BOOK_DB=ws.book_db,
        FORCE_RESEND="1" if req.force_resend else "0",
    )
    log_append(ws, f"▶ Sending {len(jobs)} Policy Schedule(s) across {len(groups)} WhatsApp conversation(s)…")

    def worker():
        run_sync(ws, "before schedule send")
        ok = run_script(ws, SCHEDULES_SCRIPT, env)
        if ok:
            run_sync(ws, "after schedule send")
        ws._caches.clear()
        if ws.stop_requested:
            finish(ws, "stopped", "Policy Schedule sending stopped.")
        elif ws.run_diagnostic.result.get("kind") == "schedule_send" and ws.run_diagnostic.result.get("not_sent"):
            result = ws.run_diagnostic.result
            finish(ws, "partial" if result.get("sent") or result.get("already_sent") else "failed",
                   "Some selected schedules were not confirmed as sent. Check WhatsApp before retrying.",
                   sent=result["sent"], not_sent=result["not_sent"])
        elif ok:
            msg = f"Policy Schedule sending finished for {len(jobs)} selected customer(s)."
            log_append(ws, "✅ " + msg, "ok")
            finish(ws, "schedules_send_done", msg)
        else:
            msg = f"Policy Schedule sending failed: {ws.last_error}" if ws.last_error else "Policy Schedule sending failed — see the log."
            log_append(ws, "❌ " + msg, "err")
            finish(ws, "failed", msg)

    launch_worker(ws, worker)
    return {"status": "started", "count": len(jobs)}


# ── Unlink WhatsApp: log this computer out and forget the session ───────────
def unlink_whatsapp(ws: Workspace) -> dict:
    """
    Log the automation's WhatsApp out properly (WhatsApp's own Log out, so it also
    leaves the phone's Linked devices list), then delete the saved session so
    nothing of it stays on this computer. If WhatsApp's menu can't be used, the
    session is still deleted and the reply says to remove it on the phone too.
    """
    port, profile = ws.port("whatsapp"), ws.profile("whatsapp")
    logged_out = False
    try:
        if not chrome.is_running("whatsapp", port):
            chrome.launch("whatsapp", port, profile)
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            b = p.chromium.connect_over_cdp(chrome.cdp_url("whatsapp", port))
            ctx = b.contexts[0] if b.contexts else b.new_context()
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto(sites.WHATSAPP_URL, wait_until="domcontentloaded", timeout=60_000)
            page.locator(f"{sites.WA_CHAT_LIST}, {sites.WA_QR}").first.wait_for(timeout=60_000)
            if page.locator(sites.WA_QR).count():
                logged_out = True                      # already not linked
            else:
                page.evaluate(sites.WHATSAPP_DISMISS_POPUP_JS)
                for sel in sites.WA_MENU_BUTTONS:
                    btn = page.locator(sel).first
                    if not btn.count():
                        continue
                    btn.click(timeout=5000)
                    item = page.get_by_text(sites.WA_LOGOUT_TEXT, exact=True).filter(visible=True).first
                    try:
                        item.wait_for(timeout=4000)
                    except Exception:
                        page.keyboard.press("Escape")
                        continue
                    item.click(timeout=5000)
                    # WhatsApp asks "Log out?" — its confirm button says Log out too
                    page.get_by_role("button", name=sites.WA_LOGOUT_TEXT).filter(visible=True).last.click(timeout=8000)
                    page.locator(sites.WA_QR).first.wait_for(timeout=30_000)   # back to the QR = logged out
                    logged_out = True
                    break
    except Exception as e:
        log_append(ws, f"⚠  WhatsApp's own Log out didn't work ({str(e).splitlines()[0][:120]}) — removing the session here anyway", "warn")
    finally:
        chrome.stop("whatsapp", port)
    # only ever delete the app's own session folder (never a folder pointed to for testing)
    inside_app = os.path.realpath(profile).startswith(os.path.realpath(ws.dir) + os.sep)
    if inside_app:
        shutil.rmtree(profile, ignore_errors=True)
    ws.connections["whatsapp"] = {"state": "unknown", "checked_at": ""}   # shows as "not set up"
    tmp = ws.connections_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(ws.connections, f)
    safe_replace(tmp, ws.connections_path)
    ws._caches.pop("screens", None)
    if logged_out:
        msg = "WhatsApp is unlinked — logged out and removed from this computer. Use Link WhatsApp to link again."
    else:
        msg = ("WhatsApp is removed from this computer. To be sure, also remove it on the phone: "
               "WhatsApp → ⋮ → Linked devices → tap this computer → Log out.")
    log_append(ws, ("✅ " if logged_out else "⚠  ") + msg, "ok" if logged_out else "warn")
    return {"status": "ok", "logged_out": logged_out, "message": msg}


@app.post("/api/screen/whatsapp/unlink")
async def screen_unlink_whatsapp(ws: Workspace = Depends(workspace_for)):
    if ws.running or ws.checking:
        raise HTTPException(status_code=409, detail="A run or check is using WhatsApp — wait until it finishes")
    with ws.start_lock:              # nothing may start while unlinking
        ws.checking = True
    try:
        return await asyncio.to_thread(unlink_whatsapp, ws)
    finally:
        ws.checking = False


# ── Live stream for one advisor's dashboard ──────────────────────────────────
@app.get("/api/events")
async def stream_events(request: Request, ws: Workspace = Depends(workspace_for)):
    """
    Server-Sent Events: 'log' (one line, with id so a reconnect resumes after it)
    and 'status' (this advisor's full status whenever anything changes).
    """
    last = request.headers.get("last-event-id", "")
    after = int(last) if last.isdigit() else 0

    async def gen():
        nonlocal after
        sent_status, idle_ticks = None, 0
        while not await request.is_disconnected():
            st = json.dumps(await asyncio.to_thread(status, ws), sort_keys=True)   # off the server's main loop
            if st != sent_status:
                sent_status = st
                yield f"event: status\ndata: {st}\n\n"
            with ws.lock:
                new = [l for l in ws.logs if l["id"] > after]
            for line in new:
                after = line["id"]
                yield f"id: {line['id']}\nevent: log\ndata: {json.dumps(line)}\n\n"
            idle_ticks = 0 if new else idle_ticks + 1
            if idle_ticks and idle_ticks % 75 == 0:
                yield ": keep-alive\n\n"
            await asyncio.sleep(0.2)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# The built dashboard is served from here too (one address for everything).
# Mounted last so it never shadows an /api route.
if os.path.isdir(DASHBOARD_DIR):
    app.mount("/", StaticFiles(directory=DASHBOARD_DIR, html=True), name="dashboard")


if __name__ == "__main__":
    import uvicorn
    # HOST=0.0.0.0 inside Docker (the reverse proxy in front provides HTTPS)
    uvicorn.run(app, host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "8000")),
                server_header=False)   # don't announce the server software
