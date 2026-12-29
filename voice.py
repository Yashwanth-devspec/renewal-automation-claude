"""
Voice calling — the laptop's side.

The cloud helper (cloud/, a Cloudflare Worker) places the calls; this module only
  • picks the policies it needs from customers.db and sends them up (sync), and
  • relays the dashboard's Calls tab requests to it (worker_call).

Only these fields ever leave the laptop: policy_no, mobile, name, product, premium,
sum_insured, cumulative_bonus, addon_premium, members (relations only), to_date, renewed, checked_at and portal_run_at.
No dates of birth, no family members' names, no PDFs.
"""
import hashlib
import json
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone

import customers

TIMEOUT = 15            # seconds for one request to the cloud helper
SYNC_GROUP = 20         # policies per sync request
SYNC_MAX_AGE = 6 * 3600  # send unchanged data again after this long, so the cloud helper never thinks it is stale
_LAST_PUSH: dict = {}    # cloud helper address -> (fingerprint of what was sent, when)
LOOKBACK_DAYS = 30      # recently lapsed policies still go up, so renewals seen late are recorded
LANGS = ("kn", "te", "hi", "en")
MAX_BENEFIT_LINES = 3


class VoiceError(Exception):
    """The cloud helper said no, or could not be reached. `status` and `payload` are what to show the user."""

    def __init__(self, message: str, status: int = 503, payload: dict = None):
        super().__init__(message)
        self.status = status
        self.payload = payload


def is_renewed(row) -> bool:
    return bool(customers.clean(row["renewed_by"])) or customers.clean(row["manual_status"]).lower() == "renewed"


def checked_at(row) -> str:
    """Only a portal card for this term is evidence. No updated_at or first_seen fallback."""
    value = row["portal_seen_at"] if "portal_seen_at" in row.keys() else None
    try:
        stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if stamp.tzinfo is not None:
            return stamp.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    except ValueError:
        pass
    return ""


def policies_payload(conn, today: date, horizon_days: int = 30) -> list:
    """Policies due from LOOKBACK_DAYS ago to horizon_days ahead that have a usable mobile, in due-date order."""
    start = (today - timedelta(days=LOOKBACK_DAYS)).isoformat()
    end = (today + timedelta(days=horizon_days)).isoformat()
    rows = conn.execute("SELECT p.*, c.seen_at AS portal_seen_at, c.run_at AS portal_run_at "
                        "FROM policies p LEFT JOIN portal_checks c USING (policy_no, to_date) "
                        "WHERE p.to_date BETWEEN ? AND ? ORDER BY p.to_date, p.policy_no",
                        (start, end)).fetchall()
    relations = {}
    for m in conn.execute("SELECT policy_no, relation FROM members ORDER BY policy_no, n"):
        rel = customers.clean(m["relation"]).upper()
        if rel:
            relations.setdefault(m["policy_no"], []).append(rel)
    out = []
    for r in rows:
        mobile = customers.ten_digits(r["mobile"])
        if not mobile:
            continue
        excluded = customers.clean(r["exclude_addon"]).lower() in ("1", "true", "yes")
        out.append({
            "policy_no": r["policy_no"],
            "mobile": mobile,
            "name": customers.clean(r["proposer_name"]),
            "product": customers.clean(r["product"]),
            "premium": customers.effective_premium(r["premium"], r["addon_premium"], r["exclude_addon"])
                       or customers.amount(r["premium"]),
            "sum_insured": customers.amount(r["sum_insured"]),
            "cumulative_bonus": customers.amount(r["cumulative_bonus"]),
            "addon_premium": "" if excluded else customers.amount(r["addon_premium"]),
            "members": relations.get(r["policy_no"], []),
            "to_date": r["to_date"],
            "renewed": is_renewed(r),
            "checked_at": checked_at(r), "portal_run_at": r["portal_run_at"] or "",
        })
    return out


def worker_call(s: dict, method: str, path: str, body: dict = None) -> dict:
    """One JSON request to the cloud helper, authenticated with VOICE_TOKEN."""
    base = str(s.get("VOICE_WORKER_URL") or "").strip().rstrip("/")
    if not base:
        raise VoiceError("Voice calling is not set up")
    req = urllib.request.Request(
        base + path, method=method,
        data=None if body is None else json.dumps(body).encode("utf-8"),
        headers={"Authorization": f"Bearer {s.get('VOICE_TOKEN') or ''}", "Content-Type": "application/json",
                 "Accept": "application/json", "User-Agent": "StarRenewals"})
    try:
        with urllib.request.urlopen(req, timeout=35 if path == "/api/call-now" else TIMEOUT) as resp:
            status = getattr(resp, "status", 200)
            raw = resp.read()
    except urllib.error.HTTPError as e:
        try:
            payload = json.loads(e.read() or b"{}")
        except ValueError:
            payload = None
        message = (payload or {}).get("error") if isinstance(payload, dict) else None
        raise VoiceError(message or f"The voice service answered {e.code}", e.code,
                         payload if isinstance(payload, dict) else None)
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise VoiceError(f"Can't reach the voice service ({getattr(e, 'reason', e)})")
    if not 200 <= status < 300:
        raise VoiceError(f"The voice service answered {status}", status)
    try:
        return json.loads(raw or b"{}")
    except ValueError:
        raise VoiceError("The voice service sent something unreadable")


def _flag(v) -> bool:
    return v is True or str(v).strip().lower() in ("1", "true", "yes", "on")


def settings_payload(s: dict) -> dict:
    """This workspace's voice settings in the cloud helper's names."""
    own = [n for n in (customers.ten_digits(s.get("ADVISOR_PHONE")), customers.ten_digits(s.get("OPERATOR_PHONE"))) if n]
    lines = [ln.strip() for ln in str(s.get("CALL_BENEFIT_LINES") or "").splitlines() if ln.strip()]
    try:
        budget = max(0, int(float(s.get("CALL_BUDGET_INR") or 0)))
    except (TypeError, ValueError):
        budget = 3000
    out = {
        "callTestMode": _flag(s.get("CALL_TEST_MODE", True)),
        "testNumber": customers.ten_digits(s.get("TEST_NUMBER")),
        "consentRequired": _flag(s.get("CONSENT_REQUIRED", True)),
        "dadPhone": customers.ten_digits(s.get("DAD_PHONE")) or customers.ten_digits(s.get("ADVISOR_PHONE")),
        "dadLang": s.get("DAD_LANG") if s.get("DAD_LANG") in LANGS else "kn",
        "ownNumbers": list(dict.fromkeys(own)),
        "noSundayCalls": _flag(s.get("NO_SUNDAY_CALLS", False)),
        "budgetInr": budget,
        "benefitLines": lines[:MAX_BENEFIT_LINES],
    }
    for key, name in (("SARVAM_CUSTOMER_AGENT", "customerAgentId"), ("SARVAM_DAD_AGENT", "dadAgentId"),
                      ("SARVAM_CONNECTION_ID", "connectionId"), ("SARVAM_AGENT_NUMBER", "agentNumber")):
        if str(s.get(key) or "").strip():
            out[name] = str(s[key]).strip()
    for key, name in (("SARVAM_CUSTOMER_VERSION", "customerAgentVersion"), ("SARVAM_DAD_VERSION", "dadAgentVersion")):
        version = agent_version(s.get(key))
        if version:
            out[name] = version
    return out


def agent_version(raw) -> int:
    """A Sarvam agent version as the console shows it ("v9" or 9) → 9; 0 when blank or unreadable."""
    text = str(raw if raw is not None else "").strip().lower().removeprefix("v")
    return int(text) if text.isdigit() else 0


def push_settings(s: dict) -> dict:
    """Send the calling settings (test mode, consent, budget, Dad's phone…) to the cloud helper."""
    return worker_call(s, "PUT", "/api/settings", settings_payload(s))


def sync(s: dict, conn, today: date, force: bool = False) -> dict:
    """Push settings, then policies. Returns the cloud helper's {upserted, renewed_now}.

    Skipped (returns unchanged: True) when exactly the same settings and policies went to the same cloud helper
    less than SYNC_MAX_AGE ago: opening the Calls page should not upload the whole book every time.
    force=True (the Refresh button) always sends, e.g. after the cloud helper's database was reset."""
    policies = policies_payload(conn, today)
    key = str(s.get("VOICE_WORKER_URL") or "").rstrip("/")
    latest = conn.execute("SELECT run_at FROM portal_checks WHERE policy_no=''").fetchone()
    run_at = latest[0] if latest else ""
    # Replay recent range markers even after an offline or empty scrape.
    dates = dict(conn.execute("SELECT expiry,run_at FROM portal_dates WHERE run_at >= ? OR run_at=? OR expiry='*'",
                              ((today - timedelta(days=3)).isoformat(), run_at)))
    fingerprint = hashlib.sha256(json.dumps([settings_payload(s), policies, run_at, dates], sort_keys=True, default=str)
                                 .encode()).hexdigest()
    last = _LAST_PUSH.get(key)
    if not force and last and last[0] == fingerprint and time.monotonic() - last[1] < SYNC_MAX_AGE:
        return {"upserted": 0, "renewed_now": 0, "unchanged": True}
    _LAST_PUSH.pop(key, None)
    push_settings(s)
    synced_at = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    total = {"upserted": 0, "renewed_now": 0}
    # Small groups: each request stays well inside the time limit and the free plan's per-request database limit
    for i in range(0, max(len(policies), 1), SYNC_GROUP):
        r = worker_call(s, "POST", "/api/sync", {"synced_at": synced_at, "portal_run_at": run_at, "portal_dates": dates, "policies": policies[i:i + SYNC_GROUP]})
        for k in total:
            total[k] += int(r.get(k) or 0)
    _LAST_PUSH[key] = (fingerprint, time.monotonic())
    return total


# ── Dad's link / FYI, sent from the operator's own WhatsApp (phase5_dad_link.py) ──
def dad_link_text(approval_url: str, count: int) -> str:
    return f"📞 {count} call{'' if count == 1 else 's'} planned today. Tap to review and approve:\n{approval_url}"


def fyi_text(names: list) -> str:
    return "FYI — the assistant is now calling: " + ", ".join(names)


def dad_link_job(s: dict, text: str) -> dict:
    """Where the message goes: Dad (DAD_PHONE, else ADVISOR_PHONE); the test number while SAFE_TEST_MODE is on."""
    to = customers.ten_digits(s.get("DAD_PHONE")) or customers.ten_digits(s.get("ADVISOR_PHONE"))
    if _flag(s.get("SAFE_TEST_MODE", True)):
        to = customers.ten_digits(s.get("TEST_NUMBER"))
    return {"to": to, "text": text}
