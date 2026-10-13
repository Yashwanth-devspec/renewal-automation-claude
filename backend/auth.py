"""
auth.py — dashboard sessions: a signed cookie naming the logged-in account.

  SECRET_KEY        signs the cookie; generated into DATA_DIR if not set
  COOKIE_SECURE=1   only send the cookie over HTTPS (set this on the server)
"""
import hashlib
import hmac
import os
import secrets
import threading
import time
from typing import Optional

from config import DATA_DIR

COOKIE = "sr_session"
MAX_AGE = 30 * 24 * 3600          # stay logged in for 30 days
COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "0") == "1"


def _secret() -> bytes:
    if os.environ.get("SECRET_KEY"):
        return os.environ["SECRET_KEY"].encode()
    path = os.path.join(DATA_DIR, ".secret_key")
    if not os.path.exists(path):
        with open(path, "w") as f:
            f.write(secrets.token_hex(32))
        os.chmod(path, 0o600)
    with open(path) as f:
        return f.read().strip().encode()


SECRET = _secret()


def _sign(payload: str) -> str:
    return hmac.new(SECRET, payload.encode(), hashlib.sha256).hexdigest()


def make_token(uid: str, stamp: str) -> str:
    """stamp ties the login to the account's current password (see accounts.session_stamp):
    changing the password makes every older login on every device invalid."""
    payload = f"{uid}.{stamp}.{int(time.time()) + MAX_AGE}"
    return f"{payload}.{_sign(payload)}"


def read_token(token: str) -> Optional[tuple]:
    """(account id, stamp) from a valid, unexpired cookie — else None."""
    try:
        uid, stamp, expiry, sig = token.rsplit(".", 3)
        if hmac.compare_digest(sig, _sign(f"{uid}.{stamp}.{expiry}")) and int(expiry) > time.time():
            return uid, stamp
    except (ValueError, AttributeError):
        pass
    return None


# ── Brute-force guard ────────────────────────────────────────────────────────
# Wrong passwords are counted three ways; reaching any limit means "wait":
#   pair  one address guessing one login        5 in 10 min
#   ip    one address trying many logins        20 in 15 min
#   user  one login guessed from many addresses 30 in 1 hour (high, so a
#         stranger can't easily lock an advisor out of their own account)
LIMITS = (("pair", 5, 10 * 60), ("ip", 20, 15 * 60), ("user", 30, 60 * 60))
MAX_TRACKED = 10_000               # bound memory if someone sprays random names
_failures: dict = {}               # (kind, key) → [time of each wrong password]
_flock = threading.Lock()


def _keys(ip: str, uid: str) -> dict:
    return {"pair": ("pair", f"{ip}|{uid}"), "ip": ("ip", ip), "user": ("user", uid)}


def blocked_for(ip: str, uid: str) -> int:
    """Seconds until this address may try this login again (0 = it may try now)."""
    now, wait = time.time(), 0
    keys = _keys(ip, uid)
    with _flock:
        for kind, limit, window in LIMITS:
            recent = [t for t in _failures.get(keys[kind], []) if now - t < window]
            if recent:
                _failures[keys[kind]] = recent
            else:
                _failures.pop(keys[kind], None)
            if len(recent) >= limit:   # allowed again once the oldest counted try ages out
                wait = max(wait, int(recent[-limit] + window - now) + 1)
    return wait


def record_failure(ip: str, uid: str):
    now = time.time()
    with _flock:
        for key in _keys(ip, uid).values():
            _failures.setdefault(key, []).append(now)
        if len(_failures) > MAX_TRACKED:
            longest = max(w for _, _, w in LIMITS)
            for key in [k for k, ts in _failures.items() if now - ts[-1] >= longest]:
                del _failures[key]


def record_success(ip: str, uid: str):
    """A right password clears this address's count for this login (not the others)."""
    with _flock:
        _failures.pop(_keys(ip, uid)["pair"], None)
