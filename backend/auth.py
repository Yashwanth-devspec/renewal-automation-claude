"""
auth.py — dashboard sessions: a signed cookie naming the logged-in account.

  SECRET_KEY        signs the cookie; generated into DATA_DIR if not set
  COOKIE_SECURE=1   only send the cookie over HTTPS (set this on the server)
"""
import hashlib
import hmac
import os
import secrets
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


# Brute-force guard: 5 wrong passwords for one login within 10 minutes → wait
_failures: dict = {}

def too_many_attempts(uid: str) -> bool:
    now = time.time()
    _failures[uid] = [t for t in _failures.get(uid, []) if now - t < 600]
    return len(_failures[uid]) >= 5


def record_failure(uid: str):
    _failures.setdefault(uid, []).append(time.time())
