"""
config.py — Central configuration for Star Health Automation
Edit the values here before running any script.
"""
import os

# ─────────────────────────────────────────────
# PORTAL SETTINGS
# ─────────────────────────────────────────────
from sites import PORTAL_URL as STARHEALTH_URL  # noqa: E402  (kept for older imports)

# ─────────────────────────────────────────────
# DATA & BROWSER (hosted)
# ─────────────────────────────────────────────
# Everything the server writes — renewals.csv, the renewal PDFs, the send
# history and the logged-in browser sessions — lives under DATA_DIR, so on
# the server it is one persistent volume (set DATA_DIR=/data in Docker).
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("DATA_DIR", os.path.join(BASE_DIR, "data"))
DOWNLOADS_DIR = os.path.join(DATA_DIR, "downloads")       # renewal PDFs, one folder per month
# the current list — a "book" scrape (customer book only) writes its own file so the send list is never wiped
CSV_PATH = os.environ.get("RENEWALS_CSV") or os.path.join(DATA_DIR, "renewals.csv")
HISTORY_PATH = os.path.join(DATA_DIR, "sent_history.csv") # every real WhatsApp send
STOP_FLAG = os.path.join(DATA_DIR, ".stop_requested")
PROFILES_DIR = os.path.join(DATA_DIR, "profiles")         # portal/ and whatsapp/ Chrome sessions
os.makedirs(DATA_DIR, exist_ok=True)

# Chrome is found automatically (Google Chrome on a Mac for testing, Chromium
# on the server); set CHROME_BINARY to override. HEADLESS=1 runs it without a
# window (on the server); the dashboard's remote screen shows the page instead.
CHROME_BINARY = os.environ.get("CHROME_BINARY", "")
HEADLESS = os.environ.get("HEADLESS", "0") == "1"

# ─────────────────────────────────────────────
# WHATSAPP MESSAGE TEMPLATES
# ─────────────────────────────────────────────
# Available placeholders: {name}, {policy_no}, {expiry_date}, {due_date}, {due_in}, {premium}, {product_type},
# {sum_insured}, {advisor_name}, {advisor_title}, {advisor_company}, {advisor_phone}
# ({due_in} is "in 6 days" / "tomorrow" / "today", counted on the day the message is SENT;
#  {due_date} is the expiry date written out, e.g. "Tue, 20 Oct 2026")
# ({name} is shown in normal case: "VENKAT REDDY" → "Venkat Reddy"; a {product_type} line is left out when unknown)
# ({advisor_phone} is ADVISOR_PHONE below, shown as +91 98765 43210)
# ({sum_insured} is shown as 5,00,000; a line with it is left out when the amount is unknown)
# The first line is the headline (it's all a phone notification shows): what
# it's about and how soon. Then the key facts in a highlighted block and the
# advisor's signature. Nothing to read past a glance.

# The advisor's own details, used in the message signature. Each advisor sets
# these in Settings (saved per advisor); these are only the starting values.
ADVISOR_NAME    = "Advisor"
ADVISOR_TITLE   = "Insurance Advisor"
ADVISOR_COMPANY = "Star Health Insurance"
# Phone number shown in messages for customers who need help — usually the
# same number this WhatsApp sends from.
ADVISOR_PHONE   = ""


# Sent during "Send Renewal Notices" — includes the PDF attachment.
_LEGACY_WHATSAPP_MESSAGE = "🔔 *RENEWAL DUE {due_in}* · Star Health\n\n*{name}*, your health policy is due for renewal.\n\n> 📅 Due date: *{due_date}*\n> 💰 Premium: *₹{premium}*\n> 🛡️ Cover: *₹{sum_insured}*\n> 📋 Plan: {product_type}\n\n📎 Renewal notice attached.\n\n_{advisor_name} · {advisor_title}_\n_{advisor_company} · 📞 {advisor_phone}_"
DEFAULT_WHATSAPP_MESSAGE = WHATSAPP_MESSAGE = """🔔 *Star Health | Renewal Notice*

Hi {name}, your health insurance policy is due for renewal *{due_in}*.

📅 Due date: *{due_date}*
💰 Premium: *₹{premium}*
🛡️ Cover: *₹{sum_insured}*
📋 Plan: {product_type}

📎 Renewal notice attached.
Please let me know if you need any assistance.

*{advisor_name} | {advisor_title}*"""

# Sent during "Send Reminders" (~15 days later) — text only, no attachment,
# since the customer already received the renewal notice + PDF earlier.
# Only sent to customers who still appear on the portal's renewal list
# (i.e. haven't paid yet).
_LEGACY_REMINDER_MESSAGE = "⏰ *REMINDER · Renewal due {due_in}*\n\n*{name}*, your Star Health policy is still pending renewal.\n\n> 📅 Due date: *{due_date}*\n> 💰 Premium: *₹{premium}*\n> 📄 Policy No: {policy_no}\n\nAlready renewed? Please ignore this 🙏\n\n_{advisor_name} · {advisor_title} · 📞 {advisor_phone}_"
DEFAULT_REMINDER_MESSAGE = REMINDER_MESSAGE = """⏰ *Star Health | Renewal Reminder*

Hi {name}, your policy renewal is due *{due_in}*.

📅 Due date: *{due_date}*
💰 Premium: *₹{premium}*

Already renewed? Please ignore this message. 🙏

*{advisor_name}*"""

REMINDER_TOMORROW = """🔔 *Policy Renewal Due Tomorrow*

Hi {name}, your Star Health policy is due for renewal tomorrow.

📅 *{due_date}*
💰 Premium: *₹{premium}*

Kindly renew if still pending. 🙏

*{advisor_name}*"""

REMINDER_TODAY = """⏰ *Policy Renewal Due Today*

Hi {name}, your Star Health policy is due for renewal *today*.

💰 Premium: *₹{premium}*

Please renew today if still pending. 🙏

*{advisor_name}*"""

FAMILY_NOTICE_MESSAGE = """🔔 *Star Health | Renewal Notices*

{policies}

📎 One renewal notice PDF per policy.

*{advisor_name} | {advisor_title}*"""
FAMILY_REMINDER_MESSAGE = """🔔 *Star Health | Renewal Reminder*

The following policies are due for renewal.

{policies}

Already renewed? Please ignore this message. 🙏

*{advisor_name}*"""


def upgrade_setting(key, value):
    """Only migrate unchanged built-in templates, including CRLF copies."""
    defaults = {
        "WHATSAPP_MESSAGE": (_LEGACY_WHATSAPP_MESSAGE, DEFAULT_WHATSAPP_MESSAGE),
        "REMINDER_MESSAGE": (_LEGACY_REMINDER_MESSAGE, DEFAULT_REMINDER_MESSAGE),
    }
    if key in defaults and isinstance(value, str):
        old, new = defaults[key]
        if value.replace("\r\n", "\n").strip() == old:
            return new
    return value


def rupees(value):
    """Read a nonnegative INR amount without collapsing paise into rupees."""
    from decimal import Decimal
    import re
    raw = str(value if value is not None else "").strip().removeprefix("₹").strip()
    if re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{2})*,[0-9]{3}|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]{1,2})?", raw):
        return Decimal(raw.replace(",", ""))
    return None


def format_inr(value):
    amount = rupees(value)
    if amount is None:
        return ""
    whole, fraction = format(amount, ".2f").split(".")
    head, result = whole[:-3], whole[-3:]
    while head:
        result = head[-2:] + "," + result
        head = head[:-2]
    return result if fraction == "00" else result + "." + fraction


# ─────────────────────────────────────────────
# BEHAVIOUR FLAGS
# ─────────────────────────────────────────────
DRY_RUN_WHATSAPP = False  # True = go through motions but don't actually send

# Random pause (seconds) between customers while sending on WhatsApp.
# Keeps the pace human-like so the free WhatsApp number isn't flagged as spam.
SEND_DELAY_SECONDS = (3, 6)

# ─────────────────────────────────────────────
# SAFE TESTING — redirect every WhatsApp send to your own number
# ─────────────────────────────────────────────
# While SAFE_TEST_MODE is True, every customer's real mobile number is
# IGNORED and every message + PDF is sent to TEST_NUMBER instead.
# This lets you test the FULL real flow (search chat, paste message,
# attach the real PDF, hit send) without any risk of a real customer
# getting a message.
#
# ⚠️  Before going live with real customers, you MUST set this back to False.
# The UI's log will print a loud warning on every run while this is True,
# so you don't forget to turn it off.
SAFE_TEST_MODE = True
TEST_NUMBER    = ""

# ─────────────────────────────────────────────
# SETTINGS SAVED FROM THE DASHBOARD
# ─────────────────────────────────────────────
# The Settings page writes DATA_DIR/settings.json (not this file), so saved
# settings survive redeploys. Values there override the defaults above.
import json as _json
SETTINGS_PATH = os.path.join(DATA_DIR, "settings.json")
# Birthday wishes go from ONE computer only (dad's laptop), so nobody is wished twice
# from two computers — each computer's "already wished" list is its own.
BIRTHDAY_SENDER = False

# ─────────────────────────────────────────────
# VOICE CALLING (the cloud helper in cloud/ places the calls)
# ─────────────────────────────────────────────
# VOICE_WORKER_URL / VOICE_TOKEN: the helper's address and the operator token you set with
# `wrangler secret put OPERATOR_TOKEN`. While CALL_TEST_MODE is True every call — customers
# and Dad — goes to TEST_NUMBER. CONSENT_REQUIRED: only customers marked "agreed to calls".
VOICE_WORKER_URL   = ""
VOICE_TOKEN        = ""
CALL_TEST_MODE     = True
CONSENT_REQUIRED   = True
DAD_PHONE          = ""      # blank: ADVISOR_PHONE
DAD_LANG           = "kn"    # kn / te / hi / en
OPERATOR_PHONE     = ""      # your own number: never called as a customer
NO_SUNDAY_CALLS    = False
CALL_BUDGET_INR    = 3000    # per calendar month
CALL_BENEFIT_LINES = ""      # up to 3 advisor-approved sentences, one per line
SARVAM_CUSTOMER_AGENT = ""   # Sarvam agent (app) ids, from the Sarvam console
SARVAM_DAD_AGENT      = ""
SARVAM_CUSTOMER_VERSION = ""  # each agent's published version, e.g. v9 (Sarvam → agent)
SARVAM_DAD_VERSION      = ""
SARVAM_CONNECTION_ID    = ""  # Sarvam → Deploy → Phone Numbers: the connection the calls go out on
SARVAM_AGENT_NUMBER     = ""  # the rented number, e.g. 080…

EDITABLE_SETTINGS = ("SAFE_TEST_MODE", "TEST_NUMBER", "ADVISOR_NAME", "ADVISOR_TITLE", "ADVISOR_COMPANY",
                     "ADVISOR_PHONE", "WHATSAPP_MESSAGE", "REMINDER_MESSAGE", "BIRTHDAY_SENDER",
                     "VOICE_WORKER_URL", "VOICE_TOKEN", "CALL_TEST_MODE", "CONSENT_REQUIRED", "DAD_PHONE", "DAD_LANG",
                     "OPERATOR_PHONE", "NO_SUNDAY_CALLS", "CALL_BUDGET_INR", "CALL_BENEFIT_LINES",
                     "SARVAM_CUSTOMER_AGENT", "SARVAM_DAD_AGENT", "SARVAM_CUSTOMER_VERSION", "SARVAM_DAD_VERSION",
                     "SARVAM_CONNECTION_ID", "SARVAM_AGENT_NUMBER")
try:
    with open(SETTINGS_PATH, encoding="utf-8") as _f:
        _saved = _json.load(_f)
    for _k in EDITABLE_SETTINGS:
        if _k in _saved:
            globals()[_k] = upgrade_setting(_k, _saved[_k])
except (FileNotFoundError, ValueError):
    pass
