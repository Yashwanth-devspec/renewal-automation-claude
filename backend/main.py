import os
import sys
import csv
import re
import queue
import threading
import subprocess
import asyncio
from datetime import datetime
from pydantic import BaseModel
from fastapi import FastAPI, Request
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
    allow_origins=["*"],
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
    
    return {"status": "ok" if not errors else "error", "errors": errors}

class RunRequest(BaseModel):
    mode: str
    from_date: str
    to_date: str

@app.post("/api/run")
def start_run(req: RunRequest):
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
        if os.path.exists(CSV_PATH):
            try:
                with open(CSV_PATH, newline="", encoding="utf-8") as f:
                    csv_has_rows = sum(1 for _ in csv.DictReader(f)) > 0
            except Exception: pass
            
        if not csv_has_rows:
            _log_append("❌ No customer data scraped — nothing to send.", "err")
            _on_done()
            return
            
        if not p1_ok:
            _log_append("⚠  Phase 1 had errors — attempting Phase 2 anyway.", "warn")
            
        import time
        for _ in range(8):
            if state.stop_requested: break
            time.sleep(0.5)
            
        if state.stop_requested:
            _log_append("🛑 Automation stopped by user.", "err")
            _on_done()
            return
            
        _log_append("▶ Phase 2: Sending WhatsApp messages…", "dim")
        p2_ok = _run_script(PHASE2_SCRIPT, env)
        
        if state.stop_requested:
            _log_append("🛑 Automation stopped by user.", "err")
            _on_done()
            return
            
        tag = "ok" if p2_ok else "err"
        msg = f"✅ {label} — all done." if p2_ok else f"❌ {label} — Phase 2 stopped early."
        _log_append(msg, tag)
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

@app.post("/api/stop")
def stop_run():
    if not state.running: return {"status": "ok"}
    state.stop_requested = True
    _log_append("Stopping automation, please wait...", "warn")
    if state.current_proc:
        try:
            state.current_proc.terminate()
        except Exception: pass
    return {"status": "stopped"}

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
    uvicorn.run(app, host="0.0.0.0", port=8000)
