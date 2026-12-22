"""Small, local, privacy-safe support reports for failed/partial automation runs.

Never save/copy arbitrary log lines, exception messages, URLs, settings, names,
phone numbers, policy numbers, files or page snapshots in these reports.
"""
import json
import os
import platform
import re
import secrets
import sys
from datetime import date, datetime, timedelta

from fileutil import safe_replace

OPERATIONS = {
    ("scrape", "notice"): "Renewal notice fetch",
    ("scrape", "reminder"): "Reminder fetch",
    ("scrape", "grace"): "Grace list fetch",
    ("scrape", "book"): "Customer book fetch",
    ("scrape", "schedules"): "Renewed schedule fetch",
    ("send", "notice"): "Renewal notice sending",
    ("send", "reminder"): "Reminder sending",
    ("send", "schedules"): "Policy schedule sending",
    ("send", "birthday"): "Birthday wishes",
    ("dadlink", "dadlink"): "Call approval WhatsApp",
}
HINTS = {
    "portal_login": ("Portal login expired or required", "Log in to Star Health before retrying."),
    "whatsapp_link": ("WhatsApp needs linking", "Check the WhatsApp connection and link it again if needed."),
    "portal_navigation": ("Could not confirm the portal page", "Retry the fetch; if it repeats, copy diagnostics."),
    "portal_filter": ("The portal date filter could not be verified", "Retry fetch and apply the requested period if asked. If it repeats, copy diagnostics; saved records are kept."),
    "network": ("Connection or page load timed out", "Check the internet connection and retry a fetch."),
    "pdf_missing": ("Some policy PDFs could not be downloaded", "Retry the fetch to fill missing PDFs; completed files are reused."),
    "send_incomplete": ("Some messages were not confirmed as sent", "Check WhatsApp and review the unsent items. Never blindly resend an uncertain message."),
    "dependency": ("Application dependency or code error", "Copy diagnostics for the maintainer."),
    "storage": ("Local file or storage error", "Check available disk space and file permissions, then copy diagnostics."),
    "partial": ("The run did not finish all its work", "Already saved records are kept. Review the result before continuing."),
    "failed": ("The run could not finish", "Check the connection or copy diagnostics for the maintainer."),
}
EXCEPTIONS = {
    "TimeoutError", "RuntimeError", "PortalLoginRequired", "TargetClosedError",
    "Error", "ConnectionError", "OSError", "PermissionError", "FileNotFoundError",
    "ModuleNotFoundError", "ImportError", "AttributeError", "TypeError", "ValueError",
    "OperationalError", "IntegrityError", "KeyError", "NameError", "AssertionError",
}
FILES = {"main.py", "phase1_scraper.py", "phase2_whatsapp.py", "phase3_birthdays.py",
         "phase4_schedules.py", "phase5_dad_link.py", "browser.py", "customers.py",
         "sync.py", "fileutil.py", "updater.py", "health_check.py"}
RESULT_FIELDS = {
    "schedule_fetch": ("inspected", "ready", "downloaded", "missing"),
    "schedule_send": ("selected", "sent", "already_sent", "not_sent"),
    "renewal_send": ("selected", "sent", "not_sent", "unconfirmed"),
}
RANGES = {"today": 0, "last3Days": 3, "last7Days": 7, "last15Days": 15, "last30Days": 30}
PORTAL_PERIODS = {*RANGES, "custom", "next3Days", "next7Days", "next15Days", "next30Days", "unknown"}
FILTER_STAGES = {
    "open right-side date control": "filter_open",
    "locate date option": "filter_option",
    "open date category": "filter_category",
    "select date option": "filter_select",
    "fill custom dates": "filter_custom",
    "apply selected dates": "filter_apply",
    "verify selected period": "filter_verify",
    "manual timeout": "filter_manual",
}


def safe_portal_evidence(data):
    """Discard every field not explicitly allowed, including exception text and URLs."""
    if not isinstance(data, dict):
        return {}
    allowed = {
        "stage": set(FILTER_STAGES),
        "requested": {*RANGES, "custom"},
        "applied_period": PORTAL_PERIODS,
        "applied_tab": {"renewed", "upcoming", "grace", "expired", "unknown"},
        "sort_kind": {"renewal", "expiry", "other"},
    }
    out = {k: data[k] for k, options in allowed.items() if isinstance(data.get(k), str) and data[k] in options}
    for k in ("drawer_visible", "on_renewals", "selected"):
        if type(data.get(k)) is bool or ("selected" == k and k in data and data[k] is None):
            out[k] = data[k]
    for k in ("apply_count", "option_count", "category_count", "radio_count"):
        if type(data.get(k)) is int and 0 <= data[k] <= 10:
            out[k] = data[k]
    return out


def _count(value):
    return value if type(value) is int and 0 <= value <= 1_000_000 else 0


def schedule_retry(filter_range, start, end, today=None):
    """A retry never carries customer data or the force-redownload flag."""
    today = today or date.today()
    if filter_range in RANGES:
        start = (today - timedelta(days=RANGES[filter_range])).isoformat()
        end = today.isoformat()
    elif filter_range == "custom":
        first, last = date.fromisoformat(start), date.fromisoformat(end)
        if first > last:
            raise ValueError("Start date is after end date")
        start, end = first.isoformat(), last.isoformat()
    else:
        raise ValueError("Unknown schedule date range")
    return {"filter_range": filter_range, "from_date": start, "to_date": end, "day": today.isoformat()}


def retry_request(saved, today=None):
    """On another day keep the original dates rather than shifting a relative range."""
    today = today or date.today()
    original_day = date.fromisoformat(saved["day"])
    original = schedule_retry(saved["filter_range"], saved["from_date"], saved["to_date"], original_day)
    return {"filter_range": original["filter_range"] if today == original_day else "custom",
            "from_date": original["from_date"], "to_date": original["to_date"], "force": False}


class RunDiagnostic:
    def __init__(self):
        self.reason = ""
        self.stage = ""
        self.frames = []
        self.exception = ""
        self.exit_code = None
        self.result = {}
        self.portal_evidence = []

    def observe(self, line):
        if line.startswith("SR_PORTAL_EVIDENCE "):
            try:
                evidence = safe_portal_evidence(json.loads(line[len("SR_PORTAL_EVIDENCE "):]))
                if evidence:
                    self.portal_evidence = (self.portal_evidence + [evidence])[-3:]
            except (ValueError, TypeError):
                pass
            return True
        if line.startswith("SR_RESULT "):
            try:
                data = json.loads(line[10:])
                kind = data.get("kind")
                if kind in RESULT_FIELDS:
                    self.result = {"kind": kind, **{k: _count(data.get(k)) for k in RESULT_FIELDS[kind]}}
                    if kind == "schedule_fetch":
                        self.result["scan_complete"] = data.get("scan_complete") is True
                    else:
                        self.result["test_mode"] = data.get("test_mode") is True
            except (ValueError, TypeError, AttributeError):
                pass
            return True
        # Keep only fixed categories and source locations; never the actual text.
        low = line.lower()
        if "action required — please log in" in low or "portal login required" in low:
            self.reason = "portal_login"
        elif "whatsapp needs linking" in low or "whatsapp web failed to load" in low:
            self.reason = "whatsapp_link"
        elif "renewed navigation attempt" in low or "could not open and confirm the renewed tab" in low or "renewed view was lost" in low or "renewals page was lost" in low:
            self.reason = "portal_navigation"
        elif "portal date filter could not be applied" in low or "portal date filter attempt" in low:
            self.reason = "portal_filter"
        elif "renewed list could not be read" in low:
            self.reason = "portal_navigation"
            self.stage = "read_renewed_cards"
        elif "view details download failed" in low or "certificate of issuance download failed" in low:
            self.reason = "pdf_missing"
        elif "net::err_" in low or "connection refused" in low:
            self.reason = "network"
        elif "sends failed in a row" in low or "send not confirmed" in low:
            self.reason = "send_incomplete"
        if self.reason == "portal_login" and ("login detected" in low or "renewals page loaded" in low):
            self.reason = ""
        if self.reason == "portal_navigation" and "renewed tab opened and confirmed" in low:
            self.reason = ""
        if self.reason == "whatsapp_link" and "whatsapp web ready" in low:
            self.reason = ""
        if self.reason in {"portal_navigation", "portal_filter"} and "selected renewed filter" in low:
            self.reason = ""
        if "starting chrome for star health" in low:
            self.stage = "open_portal"
        elif "opening renewals using the portal sidebar" in low:
            self.stage = "renewals_sidebar"
        elif "renewed tab opened and confirmed" in low:
            self.stage = "renewed_tab"
        elif "renewed filter stage:" in low:
            stage = low.split("renewed filter stage:", 1)[1].strip()
            if stage in FILTER_STAGES:
                self.stage = FILTER_STAGES[stage]
        elif "selected renewed filter" in low:
            self.stage = "date_filter"
        m = re.search(r"portal date filter attempt [12]/2 failed at '[^']+' \((\w+)\)", low, re.I)
        if m:
            matching = next((name for name in EXCEPTIONS if name.lower() == m[1].lower()), "")
            if matching:
                self.exception = matching
        if "selected renewed filter" in low:
            self.exception = ""
        if "view details download failed" in low or "saved schedule pdf" in low:
            self.stage = "download_pdf"
        elif "whatsapp web ready" in low:
            self.stage = "whatsapp_ready"
        elif "starting chrome for whatsapp" in low:
            self.stage = "open_whatsapp"
        m = re.match(r'^\s*File "[^"]*[/\\]([^/\\"]+)", line (\d+)', line)
        if m and m[1] in FILES:
            frame = f"{m[1]}:{int(m[2])}"
            if frame not in self.frames:
                self.frames = (self.frames + [frame])[-8:]
        m = re.match(r"^\s*(?:[\w.]+\.)?(\w+):", line)
        if m and m[1] in EXCEPTIONS:
            self.set_exception(m[1])
        return False

    def set_exception(self, name):
        if name not in EXCEPTIONS:
            return
        self.exception = name
        if name == "PortalLoginRequired":
            self.reason = "portal_login"
        elif name in {"ModuleNotFoundError", "ImportError", "NameError", "AttributeError", "TypeError"}:
            self.reason = "dependency"
        elif name in {"OSError", "PermissionError", "FileNotFoundError"}:
            self.reason = "storage"
        elif name in {"TimeoutError", "ConnectionError", "TargetClosedError"} and not self.reason:
            self.reason = "network"

    def issue(self, phase, mode, outcome, version, extra, retry=None):
        counts = {k: _count(extra[k]) for k in ("count", "sent", "not_sent") if k in extra}
        result = dict(self.result)
        reason = self.reason or ("partial" if outcome == "partial" else "failed")
        if result.get("kind") == "schedule_fetch" and result.get("missing") and reason in {"partial", "failed", "pdf_missing"}:
            reason = "pdf_missing"
        if result.get("kind") in {"renewal_send", "schedule_send"} and result.get("not_sent") and reason in {"partial", "failed"}:
            reason = "send_incomplete"
        label, action = HINTS[reason]
        return {"id": secrets.token_hex(8), "at": datetime.now().isoformat(timespec="seconds"),
                "phase": phase, "mode": mode, "operation": OPERATIONS[(phase, mode)],
                "outcome": outcome, "reason": reason, "title": label, "action": action,
                "version": version or "development copy", "python": platform.python_version(),
                "platform": sys.platform, "stage": self.stage, "exception": self.exception,
                "locations": list(self.frames), "exit_code": self.exit_code, "counts": counts,
                "result": result, "retry": retry, "portal_evidence": list(self.portal_evidence)}


def read_issues(path):
    try:
        with open(path, encoding="utf-8") as f:
            items = json.load(f)
        return [i for i in items if isinstance(i, dict) and (i.get("phase"), i.get("mode")) in OPERATIONS][:len(OPERATIONS)]
    except (OSError, ValueError, TypeError):
        return []


def save_issues(path, issues):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(issues, f, ensure_ascii=False)
    safe_replace(tmp, path)
