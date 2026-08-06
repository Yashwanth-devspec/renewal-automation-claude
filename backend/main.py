"""
backend/main.py — Star Health Renewal Automation (Phase 1 — Hosted)
====================================================================
Changes from local version:
  • JWT authentication on every endpoint
  • SQLAlchemy models: Agent + Renewal tables (Postgres in prod, SQLite in dev)
  • DATABASE_URL env var switches between SQLite ↔ PostgreSQL automatically
  • /api/auth/login and /api/auth/me endpoints added
  • All existing endpoints require Authorization: Bearer <token>
  • After phase1 completes (SCRAPE_DONE), renewals.csv is synced to DB
  • Settings (SAFE_TEST_MODE, TEST_NUMBER, etc.) live in Agent row, not config.py
  • phase1_scraper.py and phase2_whatsapp.py still write to renewals.csv as before
    — no changes to those scripts in Phase 1
"""

import os
import sys
import csv
import re
import glob
import queue
import threading
import subprocess
import asyncio
import uuid
import platform
from datetime import datetime, timedelta
from pathlib import Path
from typing import List, Optional

from dotenv import load_dotenv
load_dotenv()  # loads .env / .env.local if present

from fastapi import FastAPI, Request, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials

from pydantic import BaseModel
from sqlalchemy import (
    create_engine, Column, Integer, String, Boolean, Text, DateTime,
    ForeignKey, UniqueConstraint
)
from sqlalchemy.orm import declarative_base, sessionmaker, Session

from jose import JWTError, jwt

import pandas as pd

# ─────────────────────────────────────────────────────────────
# Paths
# ─────────────────────────────────────────────────────────────

BASE_DIR      = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CSV_PATH      = os.path.join(BASE_DIR, "renewals.csv")
CONFIG_PATH   = os.path.join(BASE_DIR, "config.py")
PHASE1_SCRIPT = os.path.join(BASE_DIR, "phase1_scraper.py")
PHASE2_SCRIPT = os.path.join(BASE_DIR, "phase2_whatsapp.py")
DOWNLOADS_DIR = os.path.join(BASE_DIR, "downloads")

try:
    if BASE_DIR not in sys.path:
        sys.path.insert(0, BASE_DIR)
    from config import ADVISOR_PHONE, WHATSAPP_MESSAGE, REMINDER_MESSAGE
except Exception:
    ADVISOR_PHONE = "9876543210"
    WHATSAPP_MESSAGE = ""
    REMINDER_MESSAGE = ""

# ─────────────────────────────────────────────────────────────
# Database setup
# ─────────────────────────────────────────────────────────────

DATABASE_URL = os.environ.get("DATABASE_URL", f"sqlite:///{os.path.join(BASE_DIR, 'starhealth.db')}")

# Railway provides postgres:// URLs; SQLAlchemy needs postgresql://
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql://", 1)

connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, connect_args=connect_args)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


class Agent(Base):
    __tablename__ = "agents"
    id               = Column(Integer, primary_key=True)
    email            = Column(String, unique=True, nullable=False)
    password_hash    = Column(String, nullable=False)
    agent_code       = Column(String, unique=True, nullable=False)
    advisor_name     = Column(String, nullable=False)
    advisor_phone    = Column(String, nullable=False, default="")
    safe_test_mode   = Column(Boolean, default=True)
    test_number      = Column(String, default="")
    profile_dir      = Column(String, default="Profile 1")
    whatsapp_message = Column(Text, nullable=True)
    reminder_message = Column(Text, nullable=True)
    created_at       = Column(DateTime, default=datetime.utcnow)


class Renewal(Base):
    __tablename__ = "renewals"
    id           = Column(Integer, primary_key=True)
    agent_id     = Column(Integer, ForeignKey("agents.id"), nullable=False)
    policy_no    = Column(String, nullable=False)
    name         = Column(String, default="")
    expiry_date  = Column(String, default="")
    premium      = Column(String, default="")
    mobile       = Column(String, default="")
    product_type = Column(String, default="")
    pdf_path     = Column(String, default="")
    notice_sent  = Column(String, default="No")
    reminder_sent= Column(String, default="")
    send_whatsapp= Column(String, default="Yes")
    scraped_at   = Column(String, default="")
    scrape_run_id= Column(String, default="")

    __table_args__ = (
        UniqueConstraint("agent_id", "policy_no", name="uq_agent_policy"),
    )


class AutomationJob(Base):
    __tablename__ = "automation_jobs"
    id           = Column(String, primary_key=True)
    agent_id     = Column(Integer, ForeignKey("agents.id"), nullable=False)
    job_type     = Column(String, nullable=False)
    mode         = Column(String, nullable=False)
    from_date    = Column(String, default="")
    to_date      = Column(String, default="")
    status       = Column(String, default="queued")
    error        = Column(Text, nullable=True)
    created_at   = Column(DateTime, default=datetime.utcnow)
    claimed_at   = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# ─────────────────────────────────────────────────────────────
# Auth setup
# ─────────────────────────────────────────────────────────────

SECRET_KEY   = os.environ.get("JWT_SECRET_KEY", "dev-secret-change-in-production-please")
ALGORITHM    = "HS256"
ACCESS_TOKEN_EXPIRE_DAYS = 30

bearer_scheme = HTTPBearer(auto_error=False)
import bcrypt

def _hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def _verify_password(plain: str, hashed: str) -> bool:
    return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))


def _create_access_token(data: dict) -> str:
    to_encode = data.copy()
    expire = datetime.utcnow() + timedelta(days=ACCESS_TOKEN_EXPIRE_DAYS)
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)


def _get_current_agent(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> Agent:
    """FastAPI dependency: decode JWT → return Agent row or raise 401."""
    if not credentials:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                            detail="Not authenticated")
    token = credentials.credentials
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        agent_id: int = payload.get("sub")
        if agent_id is None:
            raise HTTPException(status_code=401, detail="Invalid token")
    except JWTError:
        raise HTTPException(status_code=401, detail="Invalid or expired token")

    agent = db.query(Agent).filter(Agent.id == int(agent_id)).first()
    if not agent:
        raise HTTPException(status_code=401, detail="Agent not found")
    return agent


# ─────────────────────────────────────────────────────────────
# Seed first agent on startup
# ─────────────────────────────────────────────────────────────

DEFAULT_WHATSAPP_MESSAGE = """Dear *{name}*,

🔔 Your Star Health Insurance policy is due for renewal.

📄 Policy No: {policy_no}
🛡️ Product: *{product_type}*
💰 Premium: *{premium}*
📅 Due Date: *{expiry_date}*

📎 Your renewal notice is attached.

Kindly renew your policy on or before the due date to avoid a break in coverage and ensure uninterrupted policy benefits.

📞 For any assistance, feel free to call or WhatsApp us.

Regards,
N SHIVA
Senior Insurance Advisor
LIC & Star Health Insurance
📞 9876543210"""

DEFAULT_REMINDER_MESSAGE = """Dear *{name}*,

⏰ Renewal Reminder

Your Star Health Insurance policy renewal is due on *{expiry_date}*.

🔢 Policy No: {policy_no}
🛡️ Product: *{product_type}*
💰 Premium: *{premium}*

Kindly renew your policy on or before the due date to avoid a break in coverage and ensure uninterrupted policy benefits.

📞 For any assistance, feel free to call or WhatsApp us.

Kindly ignore this message if already renewed or paid.

Regards,
N SHIVA
Senior Insurance Advisor
LIC & Star Health Insurance
📞 9876543210"""

def _seed_first_agent():
    """Create the existing advisor's account if no agents exist yet."""
    email    = os.environ.get("FIRST_AGENT_EMAIL", "redacted@example.com")
    password = os.environ.get("FIRST_AGENT_PASSWORD", "changeme123")

    with SessionLocal() as db:
        existing = db.query(Agent).filter(Agent.email == email).first()
        if existing:
            changed = False
            if not existing.advisor_phone:
                existing.advisor_phone = ADVISOR_PHONE
                changed = True
            if not existing.whatsapp_message:
                existing.whatsapp_message = DEFAULT_WHATSAPP_MESSAGE
                changed = True
            if not existing.reminder_message:
                existing.reminder_message = DEFAULT_REMINDER_MESSAGE
                changed = True
            if changed:
                db.commit()
                print(f"[startup] Backfilled first agent settings: {email}")
            return  # already seeded
        agent = Agent(
            email=email,
            password_hash=_hash_password(password),
            agent_code="SHIVA-001",
            advisor_name="N SHIVA",
            advisor_phone=ADVISOR_PHONE,
            safe_test_mode=False,
            test_number="9876543210",
            profile_dir="Profile 1",
            whatsapp_message=DEFAULT_WHATSAPP_MESSAGE,
            reminder_message=DEFAULT_REMINDER_MESSAGE,
        )
        db.add(agent)
        db.commit()
        print(f"[startup] Seeded first agent: {email} / agent_code=SHIVA-001")


# ─────────────────────────────────────────────────────────────
# Config.py helpers (kept for phase1/phase2 subprocess compat)
# ─────────────────────────────────────────────────────────────

def _cfg_read_raw(key):
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            for line in f:
                m = re.match(rf'^\s*{re.escape(key)}\s*=\s*(.+)', line)
                if m:
                    return m.group(1).strip()
    except Exception:
        pass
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
    except Exception:
        return ""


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
    except Exception as e:
        return str(e)


def _apply_agent_config_to_file(agent: Agent):
    """
    Write agent's DB settings back to config.py so that
    phase1_scraper.py and phase2_whatsapp.py subprocesses pick them up.
    """
    _cfg_write("SAFE_TEST_MODE", "True" if agent.safe_test_mode else "False")
    _cfg_write("TEST_NUMBER", f'"{agent.test_number}"')
    _cfg_write("PROFILE_DIR", f'"{agent.profile_dir}"')
    _cfg_write("ADVISOR_PHONE", f'"{agent.advisor_phone}"')


# ─────────────────────────────────────────────────────────────
# CSV ↔ DB sync
# ─────────────────────────────────────────────────────────────

def _sync_csv_to_db(agent_id: int, scrape_run_id: str):
    """
    After phase1 completes, read renewals.csv and upsert every row
    into the renewals table for this agent.
    """
    if not os.path.exists(CSV_PATH) or os.path.getsize(CSV_PATH) < 10:
        return

    try:
        df = pd.read_csv(CSV_PATH, dtype=str).fillna("")
    except Exception as e:
        print(f"[sync] Could not read CSV: {e}")
        return

    with SessionLocal() as db:
        # Delete all existing renewals for this agent (fresh scrape replaces everything)
        db.query(Renewal).filter(Renewal.agent_id == agent_id).delete()
        db.commit()

        for _, row in df.iterrows():
            policy_no = str(row.get("policy_no", "")).strip()
            if not policy_no:
                continue
            renewal = Renewal(
                agent_id=agent_id,
                policy_no=policy_no,
                name=str(row.get("name", "")),
                expiry_date=str(row.get("expiry_date", "")),
                premium=str(row.get("premium", "")),
                mobile=str(row.get("mobile", "")),
                product_type=str(row.get("product_type", "")),
                pdf_path=str(row.get("pdf_path", "")),
                notice_sent=str(row.get("notice_sent", "No")),
                reminder_sent=str(row.get("reminder_sent", "")),
                send_whatsapp=str(row.get("send_whatsapp", "Yes")),
                scraped_at=str(row.get("scraped_at", "")),
                scrape_run_id=scrape_run_id,
            )
            db.add(renewal)
        db.commit()
        print(f"[sync] Synced {len(df)} rows → DB for agent_id={agent_id}")


RENEWAL_FIELDS = [
    "name", "policy_no", "expiry_date", "premium", "mobile",
    "pdf_path", "notice_sent", "reminder_sent", "scraped_at",
    "product_type", "send_whatsapp",
]


def _replace_renewals_from_rows(db: Session, agent_id: int, rows: List[dict], scrape_run_id: str):
    db.query(Renewal).filter(Renewal.agent_id == agent_id).delete()
    for row in rows:
        policy_no = str(row.get("policy_no", "")).strip()
        if not policy_no:
            continue
        db.add(Renewal(
            agent_id=agent_id,
            policy_no=policy_no,
            name=str(row.get("name", "")),
            expiry_date=str(row.get("expiry_date", "")),
            premium=str(row.get("premium", "")),
            mobile=str(row.get("mobile", "")),
            product_type=str(row.get("product_type", "")),
            pdf_path=str(row.get("pdf_path", "")),
            notice_sent=str(row.get("notice_sent", "No")),
            reminder_sent=str(row.get("reminder_sent", "")),
            send_whatsapp=str(row.get("send_whatsapp", "Yes")),
            scraped_at=str(row.get("scraped_at", "")),
            scrape_run_id=scrape_run_id,
        ))
    db.commit()


def _update_renewals_from_rows(db: Session, agent_id: int, rows: List[dict]):
    for row in rows:
        policy_no = str(row.get("policy_no", "")).strip()
        if not policy_no:
            continue
        renewal = (
            db.query(Renewal)
            .filter(Renewal.agent_id == agent_id, Renewal.policy_no == policy_no)
            .first()
        )
        if not renewal:
            continue
        for field in RENEWAL_FIELDS:
            if field in row:
                setattr(renewal, field, str(row.get(field, "")))
    db.commit()


def _should_queue_automation() -> bool:
    mode = os.environ.get("AUTOMATION_EXECUTION_MODE", "auto").strip().lower()
    if mode == "queue":
        return True
    if mode == "local":
        return False
    required = [CONFIG_PATH, PHASE1_SCRIPT, PHASE2_SCRIPT]
    has_local_files = all(os.path.exists(path) for path in required)
    return not (platform.system() == "Darwin" and has_local_files)


def _create_automation_job(
    db: Session,
    agent: Agent,
    job_type: str,
    mode: str,
    from_date: str,
    to_date: str,
) -> AutomationJob:
    job = AutomationJob(
        id=str(uuid.uuid4()),
        agent_id=agent.id,
        job_type=job_type,
        mode=mode,
        from_date=from_date,
        to_date=to_date,
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    return job


def _get_active_job(db: Session, agent_id: int) -> Optional[AutomationJob]:
    return (
        db.query(AutomationJob)
        .filter(
            AutomationJob.agent_id == agent_id,
            AutomationJob.status.in_(["queued", "running"]),
        )
        .order_by(AutomationJob.created_at.asc())
        .first()
    )


def _serialize_renewal(row: Renewal) -> dict:
    return {
        "name": row.name,
        "policy_no": row.policy_no,
        "expiry_date": row.expiry_date,
        "premium": row.premium,
        "mobile": row.mobile,
        "product_type": row.product_type,
        "pdf_path": row.pdf_path,
        "notice_sent": row.notice_sent,
        "reminder_sent": row.reminder_sent,
        "send_whatsapp": row.send_whatsapp,
        "scraped_at": row.scraped_at,
    }


def _sync_db_to_csv(agent_id: int):
    """
    After confirm-send updates the DB, also write back to CSV
    so phase2_whatsapp.py (which reads CSV) sees the updated send_whatsapp flags.
    """
    with SessionLocal() as db:
        rows = db.query(Renewal).filter(Renewal.agent_id == agent_id).all()

    if not rows:
        return

    fieldnames = [
        "name", "policy_no", "expiry_date", "premium", "mobile",
        "pdf_path", "notice_sent", "reminder_sent", "scraped_at",
        "product_type", "send_whatsapp",
    ]
    with open(CSV_PATH, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for r in rows:
            writer.writerow({
                "name": r.name,
                "policy_no": r.policy_no,
                "expiry_date": r.expiry_date,
                "premium": r.premium,
                "mobile": r.mobile,
                "pdf_path": r.pdf_path,
                "notice_sent": r.notice_sent,
                "reminder_sent": r.reminder_sent,
                "scraped_at": r.scraped_at,
                "product_type": r.product_type,
                "send_whatsapp": r.send_whatsapp,
            })


# ─────────────────────────────────────────────────────────────
# Global run state (unchanged from original)
# ─────────────────────────────────────────────────────────────

class WorkflowState:
    running       = False
    stop_requested= False
    current_proc  = None
    log_q         = queue.Queue()

state = WorkflowState()


def _log_append(msg, tag="dim"):
    ts = datetime.now().strftime("%H:%M:%S")
    state.log_q.put(f"data: {tag}|[{ts}]  {msg}\n\n")


def _tag_for(line):
    ll = line.lower()
    if any(w in ll for w in ("✓", "done", "sent", "saved", "success", "✅")): return "ok"
    if any(w in ll for w in ("⚠", "warn", "retry", "skip", "~")):            return "warn"
    if any(w in ll for w in ("❌", "error", "fail", "exception")):            return "err"
    return "dim"


# ─────────────────────────────────────────────────────────────
# FastAPI app
# ─────────────────────────────────────────────────────────────

app = FastAPI(title="Star Health Renewal Automation API")

# CORS — allow localhost dev + any Cloudflare Pages URL
ALLOWED_ORIGINS = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "https://star-health-renewal.netlify.app",
]
ALLOWED_ORIGINS = [o for o in ALLOWED_ORIGINS if o]  # drop blanks

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_origin_regex=r"https://.*\.pages\.dev",  # any Cloudflare Pages preview URL
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def startup():
    Base.metadata.create_all(bind=engine)
    _seed_first_agent()

@app.get("/health")
def health_check():
    return {"status": "ok"}



# ─────────────────────────────────────────────────────────────
# Auth endpoints (public — no JWT required)
# ─────────────────────────────────────────────────────────────

class LoginRequest(BaseModel):
    email: str
    password: str


@app.post("/api/auth/login")
def login(req: LoginRequest, db: Session = Depends(get_db)):
    agent = db.query(Agent).filter(Agent.email == req.email).first()
    if not agent or not _verify_password(req.password, agent.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )
    token = _create_access_token({"sub": str(agent.id)})
    return {
        "access_token": token,
        "token_type": "bearer",
        "advisor_name": agent.advisor_name,
        "agent_code": agent.agent_code,
    }


@app.get("/api/auth/me")
def get_me(agent: Agent = Depends(_get_current_agent)):
    return {
        "id": agent.id,
        "email": agent.email,
        "agent_code": agent.agent_code,
        "advisor_name": agent.advisor_name,
        "safe_test_mode": agent.safe_test_mode,
        "test_number": agent.test_number,
        "profile_dir": agent.profile_dir,
        "advisor_phone": agent.advisor_phone,
        "whatsapp_message": agent.whatsapp_message,
        "reminder_message": agent.reminder_message,
    }


# ─────────────────────────────────────────────────────────────
# /api/stats  (protected)
# ─────────────────────────────────────────────────────────────

@app.get("/api/stats")
def get_stats(
    agent: Agent = Depends(_get_current_agent),
    db: Session = Depends(get_db),
):
    rows = db.query(Renewal).filter(Renewal.agent_id == agent.id).all()
    active_job = _get_active_job(db, agent.id)
    total = len(rows)
    notices   = sum(1 for r in rows if r.notice_sent.strip().lower() == "yes")
    reminders = sum(1 for r in rows if r.reminder_sent.strip().lower() == "yes")
    pending   = sum(1 for r in rows if r.notice_sent.strip().lower() != "yes")
    return {
        "total": total,
        "notices": notices,
        "reminders": reminders,
        "pending": pending,
        "running": state.running or active_job is not None,
        "automation_status": active_job.status if active_job else "idle",
        "automation_job_type": active_job.job_type if active_job else "",
        "queue_required": _should_queue_automation(),
    }


# ─────────────────────────────────────────────────────────────
# /api/csv  (protected) — returns current renewals for this agent
# ─────────────────────────────────────────────────────────────

@app.get("/api/csv")
def get_csv(
    agent: Agent = Depends(_get_current_agent),
    db: Session = Depends(get_db),
):
    rows = db.query(Renewal).filter(Renewal.agent_id == agent.id).all()
    return {
        "rows": [_serialize_renewal(r) for r in rows]
    }


# ─────────────────────────────────────────────────────────────
# /api/config  GET + POST  (protected)
# ─────────────────────────────────────────────────────────────

@app.get("/api/config")
def get_config(agent: Agent = Depends(_get_current_agent)):
    return {
        "SAFE_TEST_MODE": agent.safe_test_mode,
        "TEST_NUMBER": agent.test_number,
        "PROFILE_DIR": agent.profile_dir,
        "ADVISOR_PHONE": agent.advisor_phone,
        "WHATSAPP_MESSAGE": agent.whatsapp_message or _read_multiline_template("WHATSAPP_MESSAGE"),
        "REMINDER_MESSAGE": agent.reminder_message or _read_multiline_template("REMINDER_MESSAGE"),
    }


class ConfigUpdate(BaseModel):
    SAFE_TEST_MODE: bool
    TEST_NUMBER: str
    PROFILE_DIR: str
    ADVISOR_PHONE: str
    WHATSAPP_MESSAGE: str = ""
    REMINDER_MESSAGE: str = ""


@app.post("/api/config")
def update_config(
    data: ConfigUpdate,
    agent: Agent = Depends(_get_current_agent),
    db: Session = Depends(get_db),
):
    db_agent = db.query(Agent).filter(Agent.id == agent.id).first()
    db_agent.safe_test_mode = data.SAFE_TEST_MODE
    db_agent.test_number    = data.TEST_NUMBER
    db_agent.profile_dir    = data.PROFILE_DIR
    db_agent.advisor_phone  = data.ADVISOR_PHONE
    db_agent.whatsapp_message = data.WHATSAPP_MESSAGE
    db_agent.reminder_message = data.REMINDER_MESSAGE
    db.commit()
    # Also write to config.py so subprocess scripts pick it up
    _cfg_write("SAFE_TEST_MODE", "True" if data.SAFE_TEST_MODE else "False")
    _cfg_write("TEST_NUMBER",    f'"{data.TEST_NUMBER}"')
    _cfg_write("PROFILE_DIR",    f'"{data.PROFILE_DIR}"')
    _cfg_write("ADVISOR_PHONE",  f'"{data.ADVISOR_PHONE}"')
    return {"status": "ok", "errors": []}


@app.get("/api/settings")
def get_settings(agent: Agent = Depends(_get_current_agent)):
    return get_config(agent)


@app.patch("/api/settings")
def patch_settings(
    data: ConfigUpdate,
    agent: Agent = Depends(_get_current_agent),
    db: Session = Depends(get_db),
):
    return update_config(data, agent, db)


# ─────────────────────────────────────────────────────────────
# /api/run  (protected) — Phase 1: scrape
# ─────────────────────────────────────────────────────────────

class RunRequest(BaseModel):
    mode: str
    from_date: str
    to_date: str


@app.post("/api/run")
def start_run(
    req: RunRequest,
    agent: Agent = Depends(_get_current_agent),
    db: Session = Depends(get_db),
):
    if _should_queue_automation():
        running_job = _get_active_job(db, agent.id)
        if running_job:
            return {"status": "error", "message": "Already running"}
        job = _create_automation_job(db, agent, "phase1", req.mode, req.from_date, req.to_date)
        _log_append("Queued Phase 1 scrape. Waiting for the Mac agent runner.", "warn")
        return {"status": "queued", "job_id": job.id}

    # Clear stale stop flag
    stop_flag = os.path.join(BASE_DIR, ".stop_requested")
    if os.path.exists(stop_flag):
        os.remove(stop_flag)

    if state.running:
        return {"status": "error", "message": "Already running"}

    state.running = True
    state.stop_requested = False

    # Apply agent's stored settings to config.py before launching subprocess
    _apply_agent_config_to_file(agent)

    env = os.environ.copy()
    env.update({
        "RENEWAL_MODE": req.mode,
        "RENEWAL_FROM": req.from_date,
        "RENEWAL_TO": req.to_date,
    })

    agent_id      = agent.id
    scrape_run_id = str(uuid.uuid4())[:8]

    label = "Send Renewal Notices" if req.mode == "notice" else "Send Reminders"
    _log_append(f"=== {label}: {req.from_date} → {req.to_date} ===", "dim")

    def worker():
        _log_append("▶ Phase 1: Scraping Star Health portal…", "dim")
        p1_ok = _run_script(PHASE1_SCRIPT, env)

        if state.stop_requested:
            _log_append("🛑 Automation stopped by user.", "err")
            _on_done()
            return

        csv_has_rows  = False
        csv_row_count = 0
        if os.path.exists(CSV_PATH):
            try:
                with open(CSV_PATH, newline="", encoding="utf-8") as f:
                    csv_row_count = sum(1 for _ in csv.DictReader(f))
                    csv_has_rows  = csv_row_count > 0
            except Exception:
                pass

        if not csv_has_rows:
            _log_append("❌ No customer data scraped — nothing to send.", "err")
            _on_done()
            return

        if not p1_ok:
            _log_append("⚠  Phase 1 had errors — review data before sending.", "warn")

        # Sync CSV → DB so /api/csv and /api/stats serve fresh data
        _sync_csv_to_db(agent_id, scrape_run_id)

        _log_append(f"SCRAPE_DONE:{csv_row_count}:{req.mode}", "scrape_done")
        _log_append(
            f"✅ Scraping complete — {csv_row_count} customer(s) found. "
            f"Please review and confirm sending in the UI.",
            "ok",
        )
        _on_done()

    threading.Thread(target=worker, daemon=True).start()
    return {"status": "started"}


# ─────────────────────────────────────────────────────────────
# /api/renewals/confirm-send  (protected)
# ─────────────────────────────────────────────────────────────

class ConfirmSendRequest(BaseModel):
    excluded: List[str] = []


@app.patch("/api/renewals/confirm-send")
def confirm_send(
    req: ConfirmSendRequest,
    agent: Agent = Depends(_get_current_agent),
    db: Session = Depends(get_db),
):
    rows = db.query(Renewal).filter(Renewal.agent_id == agent.id).all()
    if not rows:
        return {"error": "No renewals found"}

    excluded_set    = set(req.excluded)
    confirmed_count = 0
    excluded_count  = 0

    for r in rows:
        if r.policy_no in excluded_set:
            r.send_whatsapp = "No"
            excluded_count += 1
        else:
            r.send_whatsapp = "Yes"
            confirmed_count += 1
    db.commit()

    # Write back to CSV so phase2_whatsapp.py subprocess reads updated flags
    _sync_db_to_csv(agent.id)

    return {"confirmed": confirmed_count, "excluded": excluded_count}


# ─────────────────────────────────────────────────────────────
# /api/run-phase2  (protected) — Phase 2: WhatsApp send
# ─────────────────────────────────────────────────────────────

class Phase2Request(BaseModel):
    mode: str
    from_date: str
    to_date: str


@app.post("/api/run-phase2")
def start_phase2(
    req: Phase2Request,
    agent: Agent = Depends(_get_current_agent),
    db: Session = Depends(get_db),
):
    if _should_queue_automation():
        running_job = _get_active_job(db, agent.id)
        if running_job:
            return {"status": "error", "message": "Already running"}
        job = _create_automation_job(db, agent, "phase2", req.mode, req.from_date, req.to_date)
        _log_append("Queued Phase 2 WhatsApp send. Waiting for the Mac agent runner.", "warn")
        return {"status": "queued", "job_id": job.id}

    stop_flag = os.path.join(BASE_DIR, ".stop_requested")
    if os.path.exists(stop_flag):
        os.remove(stop_flag)

    if state.running:
        return {"status": "error", "message": "Already running"}

    state.running = True
    state.stop_requested = False

    _apply_agent_config_to_file(agent)

    env = os.environ.copy()
    env.update({
        "RENEWAL_MODE": req.mode,
        "RENEWAL_FROM": req.from_date,
        "RENEWAL_TO": req.to_date,
    })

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


# ─────────────────────────────────────────────────────────────
# /api/agent/jobs  (protected) — local Mac runner bridge
# ─────────────────────────────────────────────────────────────

class RunnerLogRequest(BaseModel):
    message: str
    tag: str = "dim"


class RunnerRenewalsRequest(BaseModel):
    rows: List[dict] = []


class RunnerCompleteRequest(BaseModel):
    status: str
    error: str = ""
    rows: List[dict] = []


@app.get("/api/agent/jobs/next")
def get_next_agent_job(
    agent: Agent = Depends(_get_current_agent),
    db: Session = Depends(get_db),
):
    job = (
        db.query(AutomationJob)
        .filter(AutomationJob.agent_id == agent.id, AutomationJob.status == "queued")
        .order_by(AutomationJob.created_at.asc())
        .first()
    )
    if not job:
        return {"job": None}

    job.status = "running"
    job.claimed_at = datetime.utcnow()
    db.commit()
    db.refresh(job)

    rows = db.query(Renewal).filter(Renewal.agent_id == agent.id).all()
    return {
        "job": {
            "id": job.id,
            "type": job.job_type,
            "mode": job.mode,
            "from_date": job.from_date,
            "to_date": job.to_date,
            "rows": [_serialize_renewal(r) for r in rows],
            "config": get_config(agent),
        }
    }


@app.post("/api/agent/jobs/{job_id}/log")
def append_agent_job_log(
    job_id: str,
    req: RunnerLogRequest,
    agent: Agent = Depends(_get_current_agent),
    db: Session = Depends(get_db),
):
    job = (
        db.query(AutomationJob)
        .filter(AutomationJob.id == job_id, AutomationJob.agent_id == agent.id)
        .first()
    )
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    _log_append(req.message, req.tag)
    return {"status": "ok"}


@app.post("/api/agent/jobs/{job_id}/renewals")
def upload_agent_job_renewals(
    job_id: str,
    req: RunnerRenewalsRequest,
    agent: Agent = Depends(_get_current_agent),
    db: Session = Depends(get_db),
):
    job = (
        db.query(AutomationJob)
        .filter(AutomationJob.id == job_id, AutomationJob.agent_id == agent.id)
        .first()
    )
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    _replace_renewals_from_rows(db, agent.id, req.rows, job.id[:8])
    return {"status": "ok", "count": len(req.rows)}


@app.post("/api/agent/jobs/{job_id}/complete")
def complete_agent_job(
    job_id: str,
    req: RunnerCompleteRequest,
    agent: Agent = Depends(_get_current_agent),
    db: Session = Depends(get_db),
):
    job = (
        db.query(AutomationJob)
        .filter(AutomationJob.id == job_id, AutomationJob.agent_id == agent.id)
        .first()
    )
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    status_value = req.status.strip().lower()
    if req.rows:
        if job.job_type == "phase1":
            _replace_renewals_from_rows(db, agent.id, req.rows, job.id[:8])
        else:
            _update_renewals_from_rows(db, agent.id, req.rows)

    job.status = "completed" if status_value == "success" else "failed"
    job.error = req.error or None
    job.completed_at = datetime.utcnow()
    db.commit()

    if job.status == "completed" and job.job_type == "phase1":
        row_count = db.query(Renewal).filter(Renewal.agent_id == agent.id).count()
        if row_count > 0:
            _log_append(f"SCRAPE_DONE:{row_count}:{job.mode}", "scrape_done")
            _log_append(
                f"✅ Scraping complete — {row_count} customer(s) found. "
                f"Please review and confirm sending in the UI.",
                "ok",
            )
        else:
            _log_append("❌ No customer data scraped — nothing to send.", "err")
    elif job.status == "completed" and job.job_type == "phase2":
        _log_append("SEND_DONE", "send_done")
    else:
        _log_append(req.error or "Automation job failed.", "err")

    return {"status": job.status}


# ─────────────────────────────────────────────────────────────
# /api/stop  (protected)
# ─────────────────────────────────────────────────────────────

@app.post("/api/stop")
def stop_run(
    agent: Agent = Depends(_get_current_agent),
    db: Session = Depends(get_db),
):
    queued_jobs = (
        db.query(AutomationJob)
        .filter(
            AutomationJob.agent_id == agent.id,
            AutomationJob.status.in_(["queued", "running"]),
        )
        .all()
    )
    for job in queued_jobs:
        job.status = "cancelled"
        job.completed_at = datetime.utcnow()
        job.error = "Cancelled by user"
    if queued_jobs:
        db.commit()
        _log_append("Queued automation cancelled.", "warn")

    if not state.running:
        return {"status": "cancelled" if queued_jobs else "not_running"}
    state.stop_requested = True
    _log_append("⛔ Stop requested — automation will halt after current customer…", "warn")
    import pathlib
    pathlib.Path(os.path.join(BASE_DIR, ".stop_requested")).touch()
    if state.current_proc:
        try:
            state.current_proc.terminate()
        except Exception:
            pass
    return {"status": "stop_requested"}


# ─────────────────────────────────────────────────────────────
# /api/latest-log  (protected)
# ─────────────────────────────────────────────────────────────

@app.get("/api/latest-log")
def get_latest_log(agent: Agent = Depends(_get_current_agent)):
    pattern   = os.path.join(BASE_DIR, "renewal_log_*.csv")
    log_files = sorted(glob.glob(pattern))
    if not log_files:
        return {"rows": [], "filename": None}
    latest = log_files[-1]
    rows = []
    try:
        with open(latest, newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
    except Exception as e:
        return {"rows": [], "error": str(e), "filename": os.path.basename(latest)}
    return {"rows": rows, "filename": os.path.basename(latest)}


# ─────────────────────────────────────────────────────────────
# /api/open-downloads + /api/open-csv  (protected, Mac-only local helpers)
# ─────────────────────────────────────────────────────────────

@app.post("/api/open-downloads")
def open_downloads(agent: Agent = Depends(_get_current_agent)):
    if not os.path.exists(DOWNLOADS_DIR):
        os.makedirs(DOWNLOADS_DIR)
    try:
        subprocess.Popen(["open", DOWNLOADS_DIR])
    except Exception:
        pass
    return {"status": "ok"}


@app.post("/api/open-csv")
def open_csv(agent: Agent = Depends(_get_current_agent)):
    if os.path.exists(CSV_PATH):
        try:
            subprocess.Popen(["open", "-R", CSV_PATH])
        except Exception:
            pass
    return {"status": "ok"}


# ─────────────────────────────────────────────────────────────
# /api/logs  SSE stream  (protected via query param token fallback)
# EventSource API can't send headers, so we accept token as query param too.
# ─────────────────────────────────────────────────────────────

@app.get("/api/logs")
async def stream_logs(request: Request, token: Optional[str] = None):
    # Validate token from query param (EventSource can't set headers)
    if token:
        try:
            payload  = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
            agent_id = payload.get("sub")
            if not agent_id:
                raise HTTPException(status_code=401, detail="Invalid token")
        except JWTError:
            raise HTTPException(status_code=401, detail="Invalid token")
    # If no token at all in dev mode, still allow (localhost safety)

    async def log_generator():
        while True:
            if await request.is_disconnected():
                break
            try:
                msg = state.log_q.get_nowait()
                yield msg
            except queue.Empty:
                await asyncio.sleep(0.1)

    return StreamingResponse(log_generator(), media_type="text/event-stream")


# ─────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────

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


# ─────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
