import os
import sys
import csv
import re
import glob
import queue
import threading
import subprocess
import asyncio
import pandas as pd
from datetime import datetime
from pydantic import BaseModel
from typing import List
from fastapi import FastAPI, Request, HTTPException, Response
from fastapi.responses import StreamingResponse
from fastapi.middleware.cors import CORSMiddleware

# Setup paths
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CSV_PATH = os.path.join(BASE_DIR, "renewals.csv")
CONFIG_PATH = os.path.join(BASE_DIR, "config.py")
PHASE1_SCRIPT = os.path.join(BASE_DIR, "phase1_scraper.py")
PHASE2_SCRIPT = os.path.join(BASE_DIR, "phase2_whatsapp.py")
DOWNLOADS_DIR = os.path.join(BASE_DIR, "downloads")

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:5174",
        "http://127.0.0.1:5174",
        "http://localhost:5175",
        "http://127.0.0.1:5175",
        "http://localhost:3000",
        "https://star-health-renewal.netlify.app",
    ],
    allow_origin_regex=r"https?://(localhost|127\.0\.0\.1)(:\d+)?",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Global State
class WorkflowState:
    running = False
    stop_requested = False
    current_proc = None
    log_q = queue.Queue()

state = WorkflowState()

def _log_append(msg, tag="dim"):
    ts = datetime.now().strftime("%H:%M:%S")
    state.log_q.put(f"data: {tag}|[{ts}]  {msg}\n\n")

def _tag_for(line):
    ll = line.lower()
    if any(w in ll for w in ("✓", "done", "sent", "saved", "success", "✅")): return "ok"
    if any(w in ll for w in ("⚠", "warn", "retry", "skip", "~")): return "warn"
    if any(w in ll for w in ("❌", "error", "fail", "exception")): return "err"
    return "dim"

# Config helpers
def _cfg_read_raw(key):
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            for line in f:
                m = re.match(rf'^\s*{re.escape(key)}\s*=\s*(.+)', line)
                if m: return m.group(1).strip()
    except Exception: pass
    return ""

def _cfg_clean(raw):
    return re.sub(r'\s+#.*$', '', raw).strip().strip("\"'")

def _read_multiline_template(key):
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location("_cfgtmp", CONFIG_PATH)
        mod  = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return getattr(mod, key, "")
    except Exception: return ""

def _cfg_write(key, literal):
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            lines = f.readlines()
        out = []
        for line in lines:
            m = re.match(rf'^(\s*{re.escape(key)}\s*=\s*)(.+)', line)
            out.append(f"{m.group(1)}{literal}\n" if m else line)
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            f.writelines(out)
        return True
    except Exception as e: return str(e)

def _write_template_assignment(key: str, text: str):
    try:
        if not os.path.exists(CONFIG_PATH):
            return "config.py not found"
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            lines = f.readlines()
        pattern = re.compile(rf"^(\s*{re.escape(key)}\s*=\s*)(.*)")
        for idx, line in enumerate(lines):
            m = pattern.match(line)
            if m:
                rest = m.group(2).strip()
                end = idx + 1
                if rest.startswith("("):
                    depth = rest.count("(") - rest.count(")")
                    while depth > 0 and end < len(lines):
                        depth += lines[end].count("(") - lines[end].count(")")
                        end += 1
                lines = lines[:idx] + [f"{m.group(1)}{repr(text)}\n"] + lines[end:]
                with open(CONFIG_PATH, "w", encoding="utf-8") as f:
                    f.writelines(lines)
                return True
        lines.append(f"{key} = {repr(text)}\n")
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            f.writelines(lines)
        return True
    except Exception as e:
        return str(e)


@app.get("/health")
def health_check():
    return {"status": "ok"}


@app.get("/api/stats")
def get_stats():
    total = notices = reminders = pending = 0
    if os.path.exists(CSV_PATH):
        try:
            with open(CSV_PATH, newline="", encoding="utf-8") as f:
                for row in csv.DictReader(f):
                    total += 1
                    nv = str(row.get("notice_sent", row.get("whatsapp_sent", ""))).strip().lower()
                    rv = str(row.get("reminder_sent", "")).strip().lower()
                    if nv == "yes": notices += 1
                    if rv == "yes": reminders += 1
                    if nv != "yes": pending += 1
        except Exception: pass
    return {"total": total, "notices": notices, "reminders": reminders, "pending": pending, "running": state.running}

@app.get("/api/csv")
def get_csv():
    rows = []
    if os.path.exists(CSV_PATH):
        try:
            with open(CSV_PATH, newline="", encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
        except Exception: pass
    return {"rows": rows}

@app.get("/api/renewals/pending")
def get_pending_renewals():
    """Returns customers scraped but not yet sent."""
    if not os.path.exists(CSV_PATH):
        return {"count": 0, "customers": []}
    try:
        df = pd.read_csv(CSV_PATH)
        if len(df) == 0:
            return {"count": 0, "customers": []}
        notice_sent = df["notice_sent"].fillna("No").astype(str).str.strip().str.lower()
        pending = df[notice_sent.isin(["no", ""])]
        return {
            "count": len(pending),
            "customers": pending.fillna("").to_dict(orient="records")
        }
    except Exception as e:
        return {"count": 0, "customers": [], "error": str(e)}


@app.get("/api/renewals/export")
def export_renewals_clean():
    """Export clean CSV with only user-facing columns."""
    if not os.path.exists(CSV_PATH):
        raise HTTPException(status_code=404, detail="No renewals data")
    
    df = pd.read_csv(CSV_PATH)
    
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
    # grace_expiry is included when present (grace mode CSV will have it)
    export_cols = [
        "sl_no", "name", "expiry_date", "grace_expiry",
        "premium", "mobile", "product_type", "sum_insured",
        "policy_no", "dob"
    ]
    
    # Keep only columns that exist
    available = [c for c in export_cols if c in df.columns]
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
    
    csv_content = export_df.to_csv(index=False)
    return Response(
        content=csv_content,
        media_type="text/csv",
        headers={
            "Content-Disposition": f"attachment; filename=renewals_export_{datetime.now().strftime('%Y%m%d')}.csv"
        }
    )


@app.get("/api/config")
def get_config():
    keys = ["SAFE_TEST_MODE", "TEST_NUMBER", "PROFILE_DIR", "ADVISOR_PHONE"]
    res = {}
    for k in keys:
        raw = _cfg_read_raw(k)
        if k == "SAFE_TEST_MODE":
            res[k] = "True" in raw
        else:
            res[k] = _cfg_clean(raw)
    
    # We skip updating WHATSAPP_MESSAGE and REMINDER_MESSAGE via UI for now to avoid regex complexity
    # We can still read them though
    res["WHATSAPP_MESSAGE"] = _read_multiline_template("WHATSAPP_MESSAGE")
    res["REMINDER_MESSAGE"] = _read_multiline_template("REMINDER_MESSAGE")
    return res

class ConfigUpdate(BaseModel):
    SAFE_TEST_MODE: bool
    TEST_NUMBER: str
    PROFILE_DIR: str
    ADVISOR_PHONE: str
    WHATSAPP_MESSAGE: str = ""
    REMINDER_MESSAGE: str = ""

@app.post("/api/config")
def update_config(data: ConfigUpdate):
    errors = []
    # simple fields
    for k in ["SAFE_TEST_MODE", "TEST_NUMBER", "PROFILE_DIR", "ADVISOR_PHONE"]:
        val = getattr(data, k)
        if k == "SAFE_TEST_MODE":
            literal = "True" if val else "False"
        else:
            literal = f'"{val}"'
        r = _cfg_write(k, literal)
        if r is not True: errors.append(f"{k}: {r}")

    if data.WHATSAPP_MESSAGE:
        r = _write_template_assignment("WHATSAPP_MESSAGE", data.WHATSAPP_MESSAGE)
        if r is not True: errors.append(f"WHATSAPP_MESSAGE: {r}")

    if data.REMINDER_MESSAGE:
        r = _write_template_assignment("REMINDER_MESSAGE", data.REMINDER_MESSAGE)
        if r is not True: errors.append(f"REMINDER_MESSAGE: {r}")

    return {"status": "ok" if not errors else "error", "errors": errors}

class RunRequest(BaseModel):
    mode: str
    from_date: str
    to_date: str

@app.post("/api/run")
def start_run(req: RunRequest):
    # Clear any stale stop flag from previous runs
    stop_flag = os.path.join(BASE_DIR, ".stop_requested")
    if os.path.exists(stop_flag):
        os.remove(stop_flag)
        print("🧹 Cleared stale stop flag from previous run")

    if state.running: return {"status": "error", "message": "Already running"}
    
    state.running = True
    state.stop_requested = False
    
    env = os.environ.copy()
    env.update({"RENEWAL_MODE": req.mode, "RENEWAL_FROM": req.from_date, "RENEWAL_TO": req.to_date})
    
    label = "Send Renewal Notices" if req.mode == "notice" else "Send Reminders"
    _log_append(f"=== {label}: {req.from_date} → {req.to_date} ===", "dim")
    
    def worker():
        _log_append("▶ Phase 1: Scraping Star Health portal…", "dim")
        p1_ok = _run_script(PHASE1_SCRIPT, env)
        
        if state.stop_requested:
            _log_append("🛑 Automation stopped by user.", "err")
            _on_done()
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
            _log_append("❌ No customer data scraped — nothing to send.", "err")
            _on_done()
            return
            
        if not p1_ok:
            _log_append("⚠  Phase 1 had errors — review data before sending.", "warn")

        if req.mode == "grace":
            # Grace mode: scrape only — no WhatsApp, no review modal.
            _log_append(f"GRACE_DONE:{csv_row_count}", "grace_done")
            _log_append(
                f"✅ Grace period scrape complete — {csv_row_count} customer(s) found. "
                f"Download the CSV using the button above.", "ok"
            )
        else:
            # Notice / Reminder: show Review modal → Phase 2
            _log_append(f"SCRAPE_DONE:{csv_row_count}:{req.mode}", "scrape_done")
            _log_append(f"✅ Scraping complete — {csv_row_count} customer(s) found. "
                        f"Please review and confirm sending in the UI.", "ok")
        _on_done()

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
            text=True, bufsize=1, env=env, cwd=BASE_DIR,
        )
        for line in state.current_proc.stdout:
            line = line.rstrip()
            if line:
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

def _on_done():
    state.running = False
    state.current_proc = None


# ── New: store the last-run env so Phase 2 can reuse it ────────────────────────────────
_last_run_env: dict = {}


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
    # Clear any stale stop flag from previous runs
    stop_flag = os.path.join(BASE_DIR, ".stop_requested")
    if os.path.exists(stop_flag):
        os.remove(stop_flag)
        print("🧹 Cleared stale stop flag from previous run")

    if state.running:
        return {"status": "error", "message": "Already running"}

    state.running = True
    state.stop_requested = False

    env = os.environ.copy()
    env.update({"RENEWAL_MODE": req.mode, "RENEWAL_FROM": req.from_date, "RENEWAL_TO": req.to_date})

    _log_append("▶ Phase 2: Sending WhatsApp messages…", "dim")

    def worker():
        p2_ok = _run_script(PHASE2_SCRIPT, env)
        if state.stop_requested:
            _log_append("🛑 Sending stopped by user.", "err")
        else:
            tag = "ok" if p2_ok else "err"
            msg = "✅ WhatsApp sending complete." if p2_ok else "❌ WhatsApp sending stopped early."
            _log_append(msg, tag)
            if p2_ok:
                _log_append("SEND_DONE", "send_done")
        _on_done()

    threading.Thread(target=worker, daemon=True).start()
    return {"status": "started"}


@app.get("/api/latest-log")
def get_latest_log():
    """Return the most recent renewal_log_*.csv as a JSON array of row dicts."""
    pattern = os.path.join(BASE_DIR, "renewal_log_*.csv")
    log_files = sorted(glob.glob(pattern))
    if not log_files:
        return {"rows": [], "filename": None}

    latest = log_files[-1]  # sorted alphabetically = chronologically
    rows = []
    try:
        with open(latest, newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
    except Exception as e:
        return {"rows": [], "error": str(e), "filename": os.path.basename(latest)}

    return {"rows": rows, "filename": os.path.basename(latest)}

@app.post("/api/stop")
def stop_run():
    if not state.running: return {"status": "not_running"}
    state.stop_requested = True
    _log_append("⛔ Stop requested — automation will halt after current customer…", "warn")
    # Write a file flag that phase1/phase2 subprocesses can detect.
    # Shared memory (state.stop_requested) is NOT visible to subprocesses —
    # they run in a separate Python interpreter. The file flag is the only
    # reliable cross-process signal.
    import pathlib
    pathlib.Path(os.path.join(BASE_DIR, ".stop_requested")).touch()
    if state.current_proc:
        # For phase1: also terminate the subprocess so the scraper stops
        # immediately if it is blocked waiting for a long Playwright operation.
        # phase2 will see the file flag at the top of its next iteration.
        try:
            state.current_proc.terminate()
        except Exception:
            pass
    return {"status": "stop_requested"}

@app.post("/api/open-downloads")
def open_downloads():
    if not os.path.exists(DOWNLOADS_DIR):
        os.makedirs(DOWNLOADS_DIR)
    subprocess.Popen(["open", DOWNLOADS_DIR])
    return {"status": "ok"}

@app.post("/api/open-csv")
def open_csv():
    if os.path.exists(CSV_PATH):
        subprocess.Popen(["open", "-R", CSV_PATH])
    return {"status": "ok"}

@app.get("/api/logs")
async def stream_logs(request: Request):
    async def log_generator():
        while True:
            if await request.is_disconnected():
                break
            try:
                # get_nowait wouldn't block, allowing us to yield
                msg = state.log_q.get_nowait()
                yield msg
            except queue.Empty:
                await asyncio.sleep(0.1)
    return StreamingResponse(log_generator(), media_type="text/event-stream")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)
