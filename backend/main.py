import os
import sys
import csv
import re
import json
import threading
import subprocess
import asyncio
import pandas as pd
from datetime import datetime
from pydantic import BaseModel
from typing import List
import io
import zipfile
import importlib.util
from fastapi import FastAPI, Request, HTTPException, Response
from fastapi.responses import StreamingResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware

# Setup paths — data (CSV, PDFs, history, browser sessions) lives in config.DATA_DIR
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE_DIR)
import config                      # noqa: E402
import browser as chrome           # noqa: E402  shared Chrome launcher
import auth                        # noqa: E402  dashboard login
import screen                      # noqa: E402  remote screen (portal OTP, WhatsApp QR)

CSV_PATH = config.CSV_PATH
CONFIG_PATH = os.path.join(BASE_DIR, "config.py")
PHASE1_SCRIPT = os.path.join(BASE_DIR, "phase1_scraper.py")
PHASE2_SCRIPT = os.path.join(BASE_DIR, "phase2_whatsapp.py")
DOWNLOADS_DIR = config.DOWNLOADS_DIR
STOP_FLAG = config.STOP_FLAG
DASHBOARD_DIR = os.path.join(BASE_DIR, "frontend", "dist")  # built by `npm run build`
HISTORY_PATH = config.HISTORY_PATH   # written by phase 2 on every real send
SCREEN_URLS = {"portal": config.STARHEALTH_URL, "whatsapp": "https://web.whatsapp.com"}

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"https?://(localhost|127\.0\.0\.1)(:\d+)?",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Content-Disposition"],  # lets the UI read the download file name
)

# ── Global state — the backend is the single source of truth for the UI ──────
# Everything the dashboard shows (log, run status, progress, counts) comes from
# here through /api/events, so a refresh or a second tab always sees the same.
class WorkflowState:
    running = False
    stop_requested = False
    current_proc = None
    phase = None            # "scrape" | "send" while running
    mode = None             # "notice" | "reminder" | "grace"
    started_at = None       # ISO time the current phase started
    progress = {"done": 0, "total": 0}
    last_event = None       # how the last phase ended (see _finish)
    attention = None        # {"screen", "reason"} while the portal / WhatsApp waits for a person
    event_seq = 0
    logs = []               # [{"id", "tag", "text"}], newest last
    log_seq = 0
    lock = threading.Lock()

state = WorkflowState()
MAX_LOG_LINES = 2000

def _log_append(msg, tag="dim"):
    ts = datetime.now().strftime("%H:%M:%S")
    with state.lock:
        state.log_seq += 1
        state.logs.append({"id": state.log_seq, "tag": tag, "text": f"[{ts}]  {msg}"})
        del state.logs[:-MAX_LOG_LINES]


def _begin(phase: str, mode: str):
    state.running, state.stop_requested = True, False
    state.phase, state.mode = phase, mode
    state.started_at = datetime.now().isoformat(timespec="seconds")
    state.progress = {"done": 0, "total": 0}
    state.attention = None


def _finish(kind: str, message: str, **extra):
    """
    End the current phase. kind: scrape_done | grace_done | send_done | failed | stopped.
    The UI reacts to a new last_event id (e.g. opens the review screen after scrape_done).
    """
    state.event_seq += 1
    state.last_event = {"id": state.event_seq, "type": kind, "mode": state.mode, "phase": state.phase,
                        "message": message, "at": datetime.now().isoformat(timespec="seconds"), **extra}
    state.running, state.phase, state.current_proc = False, None, None
    state.attention = None


# Progress parsed from the scripts' own log lines
_RE_CARD = re.compile(r"Processing card #(\d+)")
_RE_SEND = re.compile(r"→ \[(\d+)/(\d+)\]")

def _track_progress(line: str):
    # Steps that need a person, announced by the scripts' own log lines
    if "ACTION REQUIRED — Please log in to Star Health portal" in line:
        state.attention = {"screen": "portal",
                           "reason": "The Star Health portal needs you to log in (user ID, OTP, security question)."}
    elif "WhatsApp needs linking" in line:
        state.attention = {"screen": "whatsapp",
                           "reason": "WhatsApp needs linking — scan the QR code with your phone."}
    elif "Login detected" in line or "WhatsApp Web ready" in line:
        state.attention = None
    m = _RE_CARD.search(line)
    if m:
        state.progress = {"done": int(m.group(1)), "total": 0}
        return
    m = _RE_SEND.search(line)
    if m:
        state.progress = {"done": int(m.group(1)), "total": int(m.group(2))}

def _tag_for(line):
    ll = line.lower()
    if any(w in ll for w in ("✓", "done", "sent", "saved", "success", "✅")): return "ok"
    if any(w in ll for w in ("⚠", "warn", "retry", "skip", "~")): return "warn"
    if any(w in ll for w in ("❌", "error", "fail", "exception")): return "err"
    return "dim"

# ── Settings: config.py defaults + overrides saved in DATA_DIR/settings.json ──
_settings_cache = {"key": None, "value": None}

def _settings() -> dict:
    """Effective editable settings (exactly what the scripts will see)."""
    key = tuple(os.path.getmtime(p) if os.path.exists(p) else 0 for p in (CONFIG_PATH, config.SETTINGS_PATH))
    if _settings_cache["key"] != key:
        spec = importlib.util.spec_from_file_location("_cfg_live", CONFIG_PATH)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _settings_cache.update(key=key, value={k: getattr(mod, k, "") for k in config.EDITABLE_SETTINGS})
    return _settings_cache["value"]


def _save_settings(values: dict):
    saved = {}
    if os.path.exists(config.SETTINGS_PATH):
        with open(config.SETTINGS_PATH, encoding="utf-8") as f:
            saved = json.load(f)
    saved.update({k: v for k, v in values.items() if k in config.EDITABLE_SETTINGS})
    tmp = config.SETTINGS_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(saved, f, ensure_ascii=False, indent=1)
    os.replace(tmp, config.SETTINGS_PATH)


@app.get("/health")
def health_check():
    return {"status": "ok"}


# ── Dashboard login: every /api route needs the session cookie (when a password is set) ──
OPEN_PATHS = {"/api/auth/login", "/api/auth/status", "/api/auth/logout"}

@app.middleware("http")
async def require_login(request: Request, call_next):
    path = request.url.path
    if (auth.ENABLED and path.startswith("/api/") and path not in OPEN_PATHS
            and request.method != "OPTIONS" and not auth.valid(request.cookies.get(auth.COOKIE, ""))):
        return JSONResponse({"detail": "Please log in"}, status_code=401)
    return await call_next(request)


class LoginRequest(BaseModel):
    username: str
    password: str

@app.post("/api/auth/login")
def login(req: LoginRequest, response: Response):
    if not auth.ENABLED:
        return {"status": "ok"}
    if auth.too_many_attempts():
        raise HTTPException(status_code=429, detail="Too many wrong attempts — try again in 10 minutes")
    if not auth.check_password(req.username, req.password):
        auth.record_failure()
        raise HTTPException(status_code=401, detail="Wrong name or password")
    response.set_cookie(auth.COOKIE, auth.make_token(), max_age=auth.MAX_AGE, httponly=True,
                        samesite="lax", secure=auth.COOKIE_SECURE)
    return {"status": "ok"}


@app.post("/api/auth/logout")
def logout(response: Response):
    response.delete_cookie(auth.COOKIE)
    return {"status": "ok"}


@app.get("/api/auth/status")
def auth_status(request: Request):
    ok = (not auth.ENABLED) or auth.valid(request.cookies.get(auth.COOKIE, ""))
    return {"authenticated": ok, "login_required": auth.ENABLED, "user": auth.USER if auth.ENABLED else ""}


def _run_label(rows) -> str:
    """Which button produced renewals.csv — read from the flags phase 1 writes."""
    def has(col):
        return any(str(r.get(col) or "").strip() for r in rows)
    # reminder_sent first: CSVs from older versions also set notice_sent in reminder runs
    if has("reminder_sent"): return "Reminder"
    if has("notice_sent"):   return "Renewal"
    if has("grace_expiry"):  return "Grace"
    return "Renewals"


def _read_rows():
    if not os.path.exists(CSV_PATH):
        return []
    try:
        with open(CSV_PATH, newline="", encoding="utf-8") as f:
            return list(csv.DictReader(f))
    except Exception:
        return []


def _csv_version() -> float:
    try:
        return os.path.getmtime(CSV_PATH)
    except OSError:
        return 0.0


_summary_cache = {"version": None, "value": None}

def _csv_summary() -> dict:
    """Counts shown on the dashboard — recomputed only when renewals.csv changes."""
    version = _csv_version()
    if _summary_cache["version"] == version:
        return _summary_cache["value"]
    rows = _read_rows()
    notices = reminders = pending = sent = not_sent = 0
    for row in rows:
        nv = str(row.get("notice_sent", row.get("whatsapp_sent", "")) or "").strip().lower()
        rv = str(row.get("reminder_sent", "") or "").strip().lower()
        if nv == "yes": notices += 1
        if rv == "yes": reminders += 1
        # "No" = still to be sent in this run's mode ("" = not applicable)
        if "no" in (nv, rv): pending += 1
        st = (row.get("send_status") or "").strip()
        if st == "Sent": sent += 1
        elif st: not_sent += 1
    pend_mode = "reminder" if any((r.get("reminder_sent") or "").strip().lower() == "no" for r in rows) else "notice"
    flag = "reminder_sent" if pend_mode == "reminder" else "notice_sent"
    scraped = [r.get("scraped_at") or "" for r in rows if (r.get(flag) or "").strip().lower() == "no"]
    value = {
        "total": len(rows), "notices": notices, "reminders": reminders, "pending": pending,
        "sent": sent, "not_sent": not_sent,
        "run_label": _run_label(rows) if rows else "",
        "scraped_at": max((r.get("scraped_at") or "" for r in rows), default=""),
        "pending_mode": pend_mode, "pending_scraped_at": max(scraped, default=""),
        "version": version,
    }
    _summary_cache.update(version=version, value=value)
    return value


def _status() -> dict:
    """Everything the dashboard needs, pushed to the page by /api/events."""
    return {
        "running": state.running, "phase": state.phase, "mode": state.mode,
        "started_at": state.started_at, "progress": state.progress,
        "stopping": state.stop_requested and state.running,
        "last_event": state.last_event,
        "csv": _csv_summary(),
        "safe_test_mode": bool(_settings()["SAFE_TEST_MODE"]),
        "test_number": str(_settings()["TEST_NUMBER"]),
        "attention": state.attention,
        "screens": {name: _screen_open(name) for name in SCREEN_URLS},
        "user": auth.USER if auth.ENABLED else "",
    }


@app.get("/api/status")
def get_status():
    return _status()


@app.get("/api/stats")
def get_stats():
    return {**_csv_summary(), "running": state.running}

@app.get("/api/csv")
def get_csv():
    rows = []
    if os.path.exists(CSV_PATH):
        try:
            with open(CSV_PATH, newline="", encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
        except Exception: pass
    return {"rows": rows}

_history_cache = {"version": None, "value": {}}

def _sent_history() -> dict:
    """{(mode, policy_no, expiry_date): sent_at} for every real send so far."""
    try:
        version = os.path.getmtime(HISTORY_PATH)
    except OSError:
        return {}
    if _history_cache["version"] != version:
        value = {}
        with open(HISTORY_PATH, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                value[(r["mode"], r["policy_no"], r["expiry_date"])] = r["sent_at"]
        _history_cache.update(version=version, value=value)
    return _history_cache["value"]


def _pending_note(row: dict, mode: str):
    """(note shown in the review screen, ticked by default?) for one unsent customer."""
    mobile = (row.get("mobile") or "").strip()
    pdf = (row.get("pdf_path") or "").strip()
    status = (row.get("send_status") or "").strip()
    if not mobile:
        return "No mobile number", False
    if mode == "notice" and not (pdf and os.path.exists(pdf)):
        return "No renewal PDF", False
    sent_before = _sent_history().get((mode, row.get("policy_no", ""), row.get("expiry_date", "")))
    if sent_before:
        what = "Reminder" if mode == "reminder" else "Notice"
        return f"{what} already sent {sent_before}", False
    if (row.get("send_whatsapp") or "").strip().lower() == "no":
        return "Excluded earlier", False
    if status.startswith("Not on WhatsApp"):
        return "Not on WhatsApp last time", False
    if status.startswith("Failed"):
        return "Failed last time — will retry", True
    return "", True


@app.get("/api/renewals/pending")
def get_pending_renewals():
    """
    Customers scraped but not sent yet — feeds the review screen both right
    after a scrape and later via "Send Pending …". Mode comes from the CSV.
    """
    rows = _read_rows()  # csv module → every value stays text (policy numbers, mobiles)
    mode = "reminder" if any((r.get("reminder_sent") or "").strip().lower() == "no" for r in rows) else "notice"
    flag = "reminder_sent" if mode == "reminder" else "notice_sent"
    customers = []
    for r in rows:
        if (r.get(flag) or "").strip().lower() != "no":
            continue
        note, ticked = _pending_note(r, mode)
        customers.append({**r, "note": note, "preselected": ticked})
    scraped_at = max((c.get("scraped_at") or "" for c in customers), default="")
    return {"mode": mode, "count": len(customers), "scraped_at": scraped_at, "customers": customers}


def _build_export_df():
    """renewals.csv → user-facing columns only (what dad reads). None if no data."""
    if not os.path.exists(CSV_PATH):
        return None
    # dtype=str keeps mobile / policy numbers exact (no 9876543210.0)
    try:
        df = pd.read_csv(CSV_PATH, dtype=str).fillna("")
    except pd.errors.EmptyDataError:
        return None
    if df.empty:
        # Header only (a scrape just started) — nothing to format
        return pd.DataFrame(columns=["sl_no", "name", "expiry_date", "premium", "mobile",
                                     "product_type", "sum_insured", "policy_no"])

    # Auto-fill missing DOB from PDF if available
    if "dob" in df.columns and "pdf_path" in df.columns:
        def fill_dob(row):
            current_dob = str(row.get("dob", "")).strip()
            if current_dob and current_dob.lower() not in ["nan", "none", ""]:
                return current_dob
            pdf_p = str(row.get("pdf_path", "")).strip()
            if pdf_p and os.path.exists(pdf_p):
                try:
                    import pypdf
                    reader = pypdf.PdfReader(pdf_p)
                    text = "\n".join([page.extract_text() or "" for page in reader.pages])
                    match = re.search(r"^\s*1\s+[A-Z0-9\.\s]+?\s+(\d{2}-[A-Za-z]{3}-\d{4})", text, re.MULTILINE)
                    if match:
                        dob_str = match.group(1)
                        dt = datetime.strptime(dob_str, "%d-%b-%Y")
                        return dt.strftime("%d/%m/%Y")
                    match2 = re.search(r"(\d{2}-[A-Za-z]{3}-\d{4})\s+\d+\s+(?:Self|\d+)", text)
                    if match2:
                        dob_str = match2.group(1)
                        dt = datetime.strptime(dob_str, "%d-%b-%Y")
                        return dt.strftime("%d/%m/%Y")
                except Exception:
                    pass
            return ""
        df["dob"] = df.apply(fill_dob, axis=1)

    # Only keep user-facing columns in correct order
    export_cols = [
        "sl_no", "name", "expiry_date", "grace_expiry",
        "premium", "mobile", "product_type", "sum_insured",
        "policy_no", "dob", "send_status", "sent_at",
    ]
    # Columns that only some modes fill (grace_expiry: grace, dob: notice,
    # send_status/sent_at: after WhatsApp) are dropped when entirely empty.
    optional_cols = {"grace_expiry", "dob", "send_status", "sent_at"}

    available = [
        c for c in export_cols
        if c in df.columns and not (c in optional_cols and (df[c].str.strip() == "").all())
    ]
    export_df = df[available].copy()
    
    # Format sum_insured nicely in Indian number format (e.g. 10 lakhs -> 10,00,000)
    if "sum_insured" in export_df.columns:
        def format_sum(val):
            try:
                clean = str(val).replace("₹", "").replace(",", "").strip()
                v = int(float(clean))
                s = str(v)
                if len(s) <= 3:
                    return s
                last3 = s[-3:]
                rest = s[:-3]
                groups = []
                while len(rest) > 2:
                    groups.insert(0, rest[-2:])
                    rest = rest[:-2]
                if rest:
                    groups.insert(0, rest)
                prefix = ",".join(groups)
                return f"{prefix},{last3}"
            except Exception:
                return str(val)
        export_df["sum_insured"] = export_df["sum_insured"].apply(format_sum)
    return export_df


@app.get("/api/renewals/export")
def export_renewals_clean():
    """Export clean CSV with only user-facing columns."""
    export_df = _build_export_df()
    if export_df is None:
        raise HTTPException(status_code=404, detail="No renewals data")
    csv_content = export_df.to_csv(index=False)
    return Response(
        content=csv_content,
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="{_run_label(_read_rows())}_{datetime.now().strftime("%Y-%m-%d")}.csv"'
        }
    )


@app.get("/api/config")
def get_config():
    return _settings()

class ConfigUpdate(BaseModel):
    SAFE_TEST_MODE: bool
    TEST_NUMBER: str
    ADVISOR_PHONE: str
    WHATSAPP_MESSAGE: str = ""
    REMINDER_MESSAGE: str = ""

@app.post("/api/config")
def update_config(data: ConfigUpdate):
    values = data.model_dump()
    # empty templates mean "keep the current one"
    values = {k: v for k, v in values.items() if not (k.endswith("_MESSAGE") and not v)}
    try:
        _save_settings(values)
        return {"status": "ok", "errors": []}
    except Exception as e:
        return {"status": "error", "errors": [str(e)]}

class RunRequest(BaseModel):
    mode: str
    from_date: str
    to_date: str

@app.post("/api/run")
def start_run(req: RunRequest):
    if state.running: return {"status": "error", "message": "Already running"}
    _clear_stop_flag()
    _begin("scrape", req.mode)

    env = os.environ.copy()
    env.update({"RENEWAL_MODE": req.mode, "RENEWAL_FROM": req.from_date, "RENEWAL_TO": req.to_date})
    
    if req.mode == "grace":
        _log_append("=== Grace Period scrape (whole Grace tab) ===", "dim")
    else:
        label = "Send Renewal Notices" if req.mode == "notice" else "Send Reminders"
        _log_append(f"=== {label}: {req.from_date} → {req.to_date} ===", "dim")
    
    def worker():
        _log_append("▶ Phase 1: Scraping Star Health portal…", "dim")
        p1_ok = _run_script(PHASE1_SCRIPT, env)

        if state.stop_requested:
            _log_append("🛑 Scrape stopped by user.", "err")
            _finish("stopped", "Scrape stopped — customers scraped so far are kept.")
            return

        csv_has_rows = False
        csv_row_count = 0
        if os.path.exists(CSV_PATH):
            try:
                with open(CSV_PATH, newline="", encoding="utf-8") as f:
                    rows = list(csv.DictReader(f))
                    csv_row_count = len(rows)
                    csv_has_rows  = csv_row_count > 0
            except Exception: pass
            
        if not csv_has_rows:
            if p1_ok:
                msg = "No customers found for this date range — nothing to send."
                _log_append("ℹ️  " + msg, "warn")
                _finish("scrape_done", msg, count=0)
            else:
                msg = "Scraping failed — see the log (portal login timed out, Chrome or the portal not reachable…)."
                _log_append("❌ " + msg, "err")
                _finish("failed", msg)
            return
            
        if not p1_ok:
            _log_append("⚠  Phase 1 had errors — review data before sending.", "warn")

        if req.mode == "grace":
            # Grace mode: scrape only — no WhatsApp, no review screen.
            msg = f"Grace period scrape complete — {csv_row_count} customer(s). Download the CSV."
            _log_append("✅ " + msg, "ok")
            _finish("grace_done", msg, count=csv_row_count)
        else:
            # Notice / Reminder: the UI opens the review screen on scrape_done
            msg = f"Scraping complete — {csv_row_count} customer(s). Review and confirm sending."
            _log_append("✅ " + msg, "ok")
            _finish("scrape_done", msg, count=csv_row_count)

    threading.Thread(target=worker, daemon=True).start()
    return {"status": "started"}

def _run_script(path, env):
    if not os.path.exists(path):
        _log_append(f"Cannot find {os.path.basename(path)}", "err")
        return False
    try:
        state.current_proc = subprocess.Popen(
            [sys.executable, path],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            # Unbuffered: each log line reaches the dashboard immediately, not in 8 KB bursts
            text=True, bufsize=1, env={**env, "PYTHONUNBUFFERED": "1"}, cwd=BASE_DIR,
        )
        # Keep the Mac (and its display) awake while this script runs — a sleeping
        # Mac or locked screen breaks scraping and WhatsApp pasting. caffeinate
        # exits by itself when the script's process ends.
        if sys.platform == "darwin":
            try:
                subprocess.Popen(["caffeinate", "-dis", "-w", str(state.current_proc.pid)],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except OSError:
                pass
        for line in state.current_proc.stdout:
            line = line.rstrip()
            if line:
                _track_progress(line)
                _log_append(line, _tag_for(line))
        state.current_proc.wait()
        ret = state.current_proc.returncode
        state.current_proc = None
        return ret == 0
    except Exception as ex:
        state.current_proc = None
        if not state.stop_requested:
            _log_append(f"Error: {ex}", "err")
        return False

def _clear_stop_flag():
    if os.path.exists(STOP_FLAG):
        os.remove(STOP_FLAG)


class ConfirmSendRequest(BaseModel):
    excluded: List[str] = []


@app.patch("/api/renewals/confirm-send")
def confirm_send(req: ConfirmSendRequest):
    """
    Update send_whatsapp column in renewals.csv:
    - "No"  for every policy_no in req.excluded
    - "Yes" for all others (resets any previous review)
    Returns { confirmed: N, excluded: N }
    """
    if not os.path.exists(CSV_PATH):
        return {"error": "renewals.csv not found"}

    try:
        rows = []
        with open(CSV_PATH, newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            fieldnames = reader.fieldnames or []
            # Ensure send_whatsapp column exists in fieldnames
            if "send_whatsapp" not in fieldnames:
                fieldnames = list(fieldnames) + ["send_whatsapp"]
            for row in reader:
                rows.append(row)

        excluded_set = set(req.excluded)
        confirmed_count = 0
        excluded_count  = 0

        for row in rows:
            if row.get("policy_no", "") in excluded_set:
                row["send_whatsapp"] = "No"
                excluded_count += 1
            else:
                row["send_whatsapp"] = "Yes"
                confirmed_count += 1

        with open(CSV_PATH, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)

        return {"confirmed": confirmed_count, "excluded": excluded_count}

    except Exception as e:
        return {"error": str(e)}


class Phase2Request(BaseModel):
    mode: str
    from_date: str
    to_date: str


@app.post("/api/run-phase2")
def start_phase2(req: Phase2Request):
    """Trigger Phase 2 (WhatsApp sender) as a background task."""
    if state.running:
        return {"status": "error", "message": "Already running"}
    _clear_stop_flag()
    _begin("send", req.mode)

    env = os.environ.copy()
    env.update({"RENEWAL_MODE": req.mode, "RENEWAL_FROM": req.from_date, "RENEWAL_TO": req.to_date})

    _log_append("▶ Phase 2: Sending WhatsApp messages…", "dim")

    def worker():
        p2_ok = _run_script(PHASE2_SCRIPT, env)
        summary = _csv_summary()
        counts = {"sent": summary["sent"], "not_sent": summary["not_sent"]}
        if state.stop_requested:
            _log_append("🛑 Sending stopped by user.", "err")
            _finish("stopped", "Sending stopped — customers not reached yet are still pending.", **counts)
        elif p2_ok:
            msg = f"WhatsApp sending complete — {counts['sent']} sent, {counts['not_sent']} not sent."
            _log_append("✅ " + msg, "ok")
            _finish("send_done", msg, **counts)
        else:
            msg = "WhatsApp sending failed — see the log (WhatsApp Web didn't load, session expired…)."
            _log_append("❌ " + msg, "err")
            _finish("failed", msg, **counts)

    threading.Thread(target=worker, daemon=True).start()
    return {"status": "started"}


@app.post("/api/stop")
def stop_run():
    if not state.running: return {"status": "not_running"}
    state.stop_requested = True
    _log_append("⛔ Stop requested — automation will halt after current customer…", "warn")
    # The scripts run in separate processes, so a file flag is the signal.
    # Both check it before each customer and exit cleanly (closing Chrome).
    open(STOP_FLAG, "a").close()

    proc = state.current_proc
    if proc:
        def force_stop_if_stuck():
            # Still running after 90s (e.g. stuck on a portal login wait) → terminate.
            # The scripts turn SIGTERM into a normal exit so Chrome is still closed.
            try:
                proc.wait(timeout=90)
            except subprocess.TimeoutExpired:
                _log_append("⛔ Still running after 90s — forcing stop.", "warn")
                proc.terminate()
        threading.Thread(target=force_stop_if_stuck, daemon=True).start()
    return {"status": "stop_requested"}

@app.get("/api/renewals/pdfs")
def download_pdfs():
    """All renewal notice PDFs of the current list, as one zip."""
    pdfs = [r.get("pdf_path", "") for r in _read_rows()]
    pdfs = [p for p in pdfs if p and os.path.exists(p)]
    if not pdfs:
        raise HTTPException(status_code=404, detail="No renewal PDFs in the current list")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for p in pdfs:
            z.write(p, arcname=os.path.join(os.path.basename(os.path.dirname(p)), os.path.basename(p)))
    name = f"Renewal_PDFs_{datetime.now().strftime('%Y-%m-%d')}.zip"
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ── Remote screen: see and operate the server's Chrome (portal login, WhatsApp QR) ──
def _screen_open(name: str) -> bool:
    return chrome.is_running(name)


def _screen_port(name: str) -> int:
    if name not in SCREEN_URLS:
        raise HTTPException(status_code=404, detail="Unknown screen")
    if not chrome.is_running(name):
        raise HTTPException(status_code=409, detail="That browser isn't open")
    return chrome.PORTS[name]


@app.post("/api/screen/{name}/open")
async def screen_open(name: str):
    """Open the portal / WhatsApp browser outside a run (to log in or link WhatsApp)."""
    if name not in SCREEN_URLS:
        raise HTTPException(status_code=404, detail="Unknown screen")
    if state.running:
        if (name == "portal" and state.phase == "scrape") or (name == "whatsapp" and state.phase == "send"):
            return {"status": "ok"}  # the run already has it open
        raise HTTPException(status_code=409, detail="A run is in progress — wait for it to finish")
    if not chrome.is_running(name):
        await asyncio.to_thread(chrome.launch, name)
        await asyncio.sleep(1)
        await screen.navigate(chrome.PORTS[name], SCREEN_URLS[name])
    return {"status": "ok"}


@app.post("/api/screen/{name}/close")
async def screen_close(name: str):
    if state.running and ((name == "portal" and state.phase == "scrape") or (name == "whatsapp" and state.phase == "send")):
        raise HTTPException(status_code=409, detail="The run is using this browser")
    await asyncio.to_thread(chrome.stop, name)
    return {"status": "ok"}


@app.get("/api/screen/{name}/shot")
async def screen_shot(name: str):
    try:
        img = await screen.screenshot(_screen_port(name))
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"Screen not ready: {e}")
    return Response(img, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


class ClickRequest(BaseModel):
    x: float
    y: float

@app.post("/api/screen/{name}/click")
async def screen_click(name: str, req: ClickRequest):
    await screen.click(_screen_port(name), min(max(req.x, 0), 1), min(max(req.y, 0), 1))
    return {"status": "ok"}


class TypeRequest(BaseModel):
    text: str

@app.post("/api/screen/{name}/type")
async def screen_type(name: str, req: TypeRequest):
    await screen.type_text(_screen_port(name), req.text[:500])
    return {"status": "ok"}


class KeyRequest(BaseModel):
    key: str

@app.post("/api/screen/{name}/key")
async def screen_key(name: str, req: KeyRequest):
    if req.key not in screen.KEYS:
        raise HTTPException(status_code=400, detail="Unsupported key")
    await screen.press_key(_screen_port(name), req.key)
    return {"status": "ok"}


@app.get("/api/events")
async def stream_events(request: Request):
    """
    Live stream for the dashboard (Server-Sent Events):
      event: log    — one log line (with id, so a reconnect resumes after the last one)
      event: status — the full _status() whenever anything changes
    A fresh page gets the whole recent log, so a refresh never loses it, and any
    number of tabs see the same thing.
    """
    last = request.headers.get("last-event-id", "")
    after = int(last) if last.isdigit() else 0

    async def gen():
        nonlocal after
        sent_status, idle_ticks = None, 0
        while not await request.is_disconnected():
            status = json.dumps(_status(), sort_keys=True)
            if status != sent_status:
                sent_status = status
                yield f"event: status\ndata: {status}\n\n"
            with state.lock:
                new = [l for l in state.logs if l["id"] > after]
            for line in new:
                after = line["id"]
                yield f"id: {line['id']}\nevent: log\ndata: {json.dumps(line)}\n\n"
            idle_ticks = 0 if new else idle_ticks + 1
            if idle_ticks and idle_ticks % 75 == 0:
                yield ": keep-alive\n\n"
            await asyncio.sleep(0.2)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

# The built dashboard is served from here too, so one server runs everything
# (http://localhost:8000). Mounted last so it never shadows an /api route.
if os.path.isdir(DASHBOARD_DIR):
    app.mount("/", StaticFiles(directory=DASHBOARD_DIR, html=True), name="dashboard")


if __name__ == "__main__":
    import uvicorn
    # HOST=0.0.0.0 inside Docker (the reverse proxy in front provides HTTPS)
    uvicorn.run(app, host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "8000")))
