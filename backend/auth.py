"""
auth.py — dashboard login (one account, set on the server through the environment).

  DASHBOARD_USER       login name (default "shiva")
  DASHBOARD_PASSWORD   password; if empty, login is switched off (local testing only)
  SECRET_KEY           signs the session cookie; generated into DATA_DIR if not set
  COOKIE_SECURE=1      only send the cookie over HTTPS (set this on the server)
"""
import hashlib
import hmac
import os
import secrets
import time

from config import DATA_DIR

USER = os.environ.get("DASHBOARD_USER", "shiva")
PASSWORD = os.environ.get("DASHBOARD_PASSWORD", "")
ENABLED = bool(PASSWORD)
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


def _sign(expiry: str) -> str:
    return hmac.new(SECRET, expiry.encode(), hashlib.sha256).hexdigest()


def make_token() -> str:
    expiry = str(int(time.time()) + MAX_AGE)
    return f"{expiry}.{_sign(expiry)}"


def valid(token: str) -> bool:
    try:
        expiry, sig = token.split(".", 1)
        return hmac.compare_digest(sig, _sign(expiry)) and int(expiry) > time.time()
    except (ValueError, AttributeError):
        return False


def check_password(user: str, password: str) -> bool:
    ok_user = hmac.compare_digest(user.strip().lower().encode(), USER.lower().encode())
    ok_pass = hmac.compare_digest(password.encode(), PASSWORD.encode())
    return ok_user and ok_pass


# Brute-force guard: 5 wrong passwords within 10 minutes → wait
_failures: list = []

def too_many_attempts() -> bool:
    now = time.time()
    _failures[:] = [t for t in _failures if now - t < 600]
    return len(_failures) >= 5


def record_failure():
    _failures.append(time.time())
