"""
accounts.py — who can log in, stored in DATA_DIR/accounts.json.

  {"users": {"<id>": {"name", "role": "admin" | "advisor", "salt", "hash", "slot", "created"}}}

- The admin account comes from ADMIN_USER / ADMIN_PASSWORD and is created on
  first start (the environment stays the source of truth for its password).
- Advisors are added by the admin in the dashboard. Each advisor has a 'slot'
  that gives their Chrome its own DevTools ports, so advisors can run at once.
- Passwords are stored as salted PBKDF2-SHA256 hashes, never in plain text.
"""
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
from datetime import datetime
from typing import Optional

from config import DATA_DIR
from fileutil import safe_replace

PATH = os.path.join(DATA_DIR, "accounts.json")
ID_RE = re.compile(r"^[a-z0-9_]{2,20}$")
MIN_PASSWORD = 8
_lock = threading.Lock()


def _hash(password: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 200_000).hex()


_cache = {"mtime": None, "data": None}

def _load() -> dict:
    """accounts.json — re-read only when the file changes (it's checked on every request).
    Returns a fresh copy, so callers may modify it before _save()."""
    try:
        mtime = os.path.getmtime(PATH)
    except FileNotFoundError:
        return {"users": {}}
    if _cache["mtime"] != mtime:
        with open(PATH, encoding="utf-8") as f:
            _cache.update(mtime=mtime, data=json.load(f))
    return json.loads(json.dumps(_cache["data"]))


def _save(data: dict):
    tmp = PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
    os.chmod(tmp, 0o600)
    safe_replace(tmp, PATH)


def get(uid: str) -> Optional[dict]:
    user = _load()["users"].get((uid or "").lower())
    return {**user, "id": uid.lower()} if user else None


def session_stamp(user: dict) -> str:
    """Changes whenever the password changes (new salt) → older logins stop working."""
    return user["salt"][:12]


def advisors() -> list:
    users = _load()["users"]
    return sorted(({**u, "id": k} for k, u in users.items() if u["role"] == "advisor"), key=lambda u: u["name"].lower())


_DUMMY_SALT = secrets.token_hex(16)

def verify(uid: str, password: str) -> bool:
    user = get(uid)
    if not user:
        _hash(password, _DUMMY_SALT)   # same work as a real check: timing doesn't reveal which logins exist
        return False
    return hmac.compare_digest(user["hash"], _hash(password, user["salt"]))


def _check_new(uid: str, password: str):
    if not ID_RE.match(uid):
        raise ValueError("Login ID: 2–20 lowercase letters, digits or _ (e.g. shiva, ramesh_k)")
    if len(password) < MIN_PASSWORD:
        raise ValueError(f"Password must be at least {MIN_PASSWORD} characters")


def create(uid: str, name: str, password: str, role: str = "advisor") -> dict:
    uid = uid.strip().lower()
    _check_new(uid, password)
    with _lock:
        data = _load()
        if uid in data["users"]:
            raise ValueError(f"'{uid}' already exists")
        used = {u.get("slot") for u in data["users"].values() if u["role"] == "advisor"}
        slot = next(i for i in range(len(used) + 1) if i not in used) if role == "advisor" else None
        salt = secrets.token_hex(16)
        data["users"][uid] = {"name": name.strip() or uid, "role": role, "salt": salt,
                              "hash": _hash(password, salt), "slot": slot,
                              "created": datetime.now().isoformat(timespec="seconds")}
        _save(data)
    return get(uid)


def set_password(uid: str, password: str):
    if len(password) < MIN_PASSWORD:
        raise ValueError(f"Password must be at least {MIN_PASSWORD} characters")
    with _lock:
        data = _load()
        user = data["users"][uid]
        user["salt"] = secrets.token_hex(16)
        user["hash"] = _hash(password, user["salt"])
        _save(data)


def delete(uid: str):
    with _lock:
        data = _load()
        data["users"].pop(uid, None)
        _save(data)


def bootstrap_admin():
    """Create (or re-sync the password of) the admin account from the environment."""
    uid = os.environ.get("ADMIN_USER", "admin").strip().lower()
    password = os.environ.get("ADMIN_PASSWORD", "")
    user = get(uid)
    if user is None:
        if not password:
            password = secrets.token_urlsafe(12)
            print(f"⚠️  No ADMIN_PASSWORD set — created admin '{uid}' with password: {password}", flush=True)
        create(uid, "Admin", password, role="admin")
    elif password and not verify(uid, password):
        set_password(uid, password)
