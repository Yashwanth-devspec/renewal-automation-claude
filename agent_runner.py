"""
agent_runner.py
────────────────
Runs desktop automation jobs queued by the hosted FastAPI backend.

Usage:
    python3.11 agent_runner.py

Optional:
    AGENT_EMAIL=redacted@example.com
    AGENT_PASSWORD=...
    AGENT_API_BASE=https://star-renewal-automation-production.up.railway.app
    AGENT_TOKEN=...        # use an existing JWT instead of email/password
    POLL_SECONDS=5
"""

import csv
import getpass
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent
CSV_PATH = BASE_DIR / "renewals.csv"
CONFIG_PATH = BASE_DIR / "config.py"
PHASE1_SCRIPT = BASE_DIR / "phase1_scraper.py"
PHASE2_SCRIPT = BASE_DIR / "phase2_whatsapp.py"

API_BASE = os.environ.get(
    "AGENT_API_BASE",
    "https://star-renewal-automation-production.up.railway.app",
).rstrip("/")
POLL_SECONDS = int(os.environ.get("POLL_SECONDS", "5"))

RENEWAL_FIELDS = [
    "name", "policy_no", "expiry_date", "premium", "mobile",
    "pdf_path", "notice_sent", "reminder_sent", "scraped_at",
    "product_type", "send_whatsapp",
]


def log(message: str):
    print(message, flush=True)


def _request(method: str, path: str, token: str | None = None, payload: dict | None = None):
    data = None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")

    req = urllib.request.Request(
        f"{API_BASE}{path}",
        data=data,
        headers=headers,
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            body = response.read().decode("utf-8")
            return json.loads(body) if body else {}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"{method} {path} failed: HTTP {exc.code} {body}") from exc


def _login() -> str:
    token = os.environ.get("AGENT_TOKEN", "").strip()
    if token:
        return token

    email = os.environ.get("AGENT_EMAIL", "redacted@example.com").strip()
    password = os.environ.get("AGENT_PASSWORD", "").strip()
    if not password:
        log(f"Agent email: {email}")
        password = getpass.getpass("Agent password: ").strip()
    if not email or not password:
        raise RuntimeError("Set AGENT_PASSWORD, enter it when prompted, or set AGENT_TOKEN.")

    data = _request("POST", "/api/auth/login", payload={"email": email, "password": password})
    return data["access_token"]


def _tag_for(line: str) -> str:
    lower = line.lower()
    if any(word in lower for word in ("done", "sent", "saved", "success")):
        return "ok"
    if any(word in lower for word in ("warn", "retry", "skip")):
        return "warn"
    if any(word in lower for word in ("error", "fail", "exception")):
        return "err"
    return "dim"


def _post_log(token: str, job_id: str, message: str, tag: str = "dim"):
    _request("POST", f"/api/agent/jobs/{job_id}/log", token, {"message": message, "tag": tag})


def _replace_assignment(lines: list[str], key: str, literal: str) -> list[str]:
    pattern = re.compile(rf"^(\s*{re.escape(key)}\s*=\s*)(.*)")
    for index, line in enumerate(lines):
        match = pattern.match(line)
        if not match:
            continue

        rest = match.group(2)
        end = index + 1
        if rest.lstrip().startswith("("):
            depth = rest.count("(") - rest.count(")")
            while depth > 0 and end < len(lines):
                depth += lines[end].count("(") - lines[end].count(")")
                end += 1

        return lines[:index] + [f"{match.group(1)}{literal}\n"] + lines[end:]

    return lines + [f"{key} = {literal}\n"]


def _apply_config(config: dict):
    if not CONFIG_PATH.exists():
        raise FileNotFoundError(f"Cannot find {CONFIG_PATH}")

    lines = CONFIG_PATH.read_text(encoding="utf-8").splitlines(keepends=True)
    replacements = {
        "SAFE_TEST_MODE": "True" if config.get("SAFE_TEST_MODE") else "False",
        "TEST_NUMBER": repr(config.get("TEST_NUMBER", "")),
        "PROFILE_DIR": repr(config.get("PROFILE_DIR", "")),
        "ADVISOR_PHONE": repr(config.get("ADVISOR_PHONE", "")),
        "WHATSAPP_MESSAGE": repr(config.get("WHATSAPP_MESSAGE", "")),
        "REMINDER_MESSAGE": repr(config.get("REMINDER_MESSAGE", "")),
    }
    for key, literal in replacements.items():
        lines = _replace_assignment(lines, key, literal)
    CONFIG_PATH.write_text("".join(lines), encoding="utf-8")


def _read_csv_rows() -> list[dict]:
    if not CSV_PATH.exists() or CSV_PATH.stat().st_size == 0:
        return []
    with CSV_PATH.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def _write_csv_rows(rows: list[dict]):
    with CSV_PATH.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=RENEWAL_FIELDS)
        writer.writeheader()
        for row in rows:
            writer.writerow({field: row.get(field, "") for field in RENEWAL_FIELDS})


def _run_script(token: str, job_id: str, script: Path, env: dict) -> bool:
    if not script.exists():
        _post_log(token, job_id, f"Cannot find {script.name}", "err")
        return False

    proc = subprocess.Popen(
        [sys.executable, str(script)],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
        cwd=str(BASE_DIR),
        env=env,
    )

    assert proc.stdout is not None
    for line in proc.stdout:
        line = line.rstrip()
        if line:
            log(line)
            _post_log(token, job_id, line, _tag_for(line))

    proc.wait()
    return proc.returncode == 0


def _run_job(token: str, job: dict):
    job_id = job["id"]
    job_type = job["type"]
    mode = job["mode"]

    _post_log(token, job_id, f"Agent runner claimed {job_type} job {job_id[:8]}", "ok")
    _apply_config(job.get("config") or {})

    env = os.environ.copy()
    env.update({
        "RENEWAL_MODE": mode,
        "RENEWAL_FROM": job.get("from_date", ""),
        "RENEWAL_TO": job.get("to_date", ""),
        "WHATSAPP_MESSAGE": job.get("config", {}).get("WHATSAPP_MESSAGE", ""),
        "REMINDER_MESSAGE": job.get("config", {}).get("REMINDER_MESSAGE", ""),
    })

    try:
        if job_type == "phase1":
            ok = _run_script(token, job_id, PHASE1_SCRIPT, env)
            rows = _read_csv_rows()
            if rows:
                _request("POST", f"/api/agent/jobs/{job_id}/renewals", token, {"rows": rows})
            status = "success" if ok and rows else "failed"
            error = "" if status == "success" else "Phase 1 finished without customer rows."
            _request("POST", f"/api/agent/jobs/{job_id}/complete", token, {
                "status": status,
                "error": error,
                "rows": rows,
            })
            return

        if job_type == "phase2":
            _write_csv_rows(job.get("rows") or [])
            ok = _run_script(token, job_id, PHASE2_SCRIPT, env)
            rows = _read_csv_rows()
            _request("POST", f"/api/agent/jobs/{job_id}/complete", token, {
                "status": "success" if ok else "failed",
                "error": "" if ok else "Phase 2 script failed.",
                "rows": rows,
            })
            return

        _request("POST", f"/api/agent/jobs/{job_id}/complete", token, {
            "status": "failed",
            "error": f"Unknown job type: {job_type}",
        })
    except Exception as exc:
        _request("POST", f"/api/agent/jobs/{job_id}/complete", token, {
            "status": "failed",
            "error": str(exc),
        })
        raise


def main():
    token = _login()
    log(f"Connected to {API_BASE}")
    log("Waiting for hosted dashboard jobs...")

    while True:
        try:
            data = _request("GET", "/api/agent/jobs/next", token)
            job = data.get("job")
            if job:
                _run_job(token, job)
            else:
                time.sleep(POLL_SECONDS)
        except KeyboardInterrupt:
            log("Agent runner stopped.")
            return
        except Exception as exc:
            log(f"Runner error: {exc}")
            time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()
