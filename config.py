"""
config.py — Central configuration for Star Health Automation
Edit the values here before running any script.
"""
import os

# ─────────────────────────────────────────────
# PORTAL SETTINGS
# ─────────────────────────────────────────────
STARHEALTH_URL = "https://atompro.starhealth.in"
RENEWAL_DAYS_AHEAD = 30        # scrape renewals due within this many days

# ─────────────────────────────────────────────
# DATA & BROWSER (hosted)
# ─────────────────────────────────────────────
# Everything the server writes — renewals.csv, the renewal PDFs, the send
# history and the logged-in browser sessions — lives under DATA_DIR, so on
# the server it is one persistent volume (set DATA_DIR=/data in Docker).
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("DATA_DIR", os.path.join(BASE_DIR, "data"))
DOWNLOADS_DIR = os.path.join(DATA_DIR, "downloads")       # renewal PDFs, one folder per month
CSV_PATH = os.path.join(DATA_DIR, "renewals.csv")         # the current list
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
# Available placeholders: {name}, {policy_no}, {expiry_date}, {premium}, {product_type}, {sum_insured},
# {advisor_name}, {advisor_title}, {advisor_company}, {advisor_phone}
# ({advisor_phone} is ADVISOR_PHONE below, shown as 9876543210)
# ({sum_insured} is shown as 5,00,000; a line with it is left out when the amount is unknown)
# Short, form-style format (like a standard LIC payment reminder) — a
# greeting, the due date, a one-line action, "ignore if already paid",
# and the signature. No paragraphs, nothing to read past a glance.

# The advisor's own details, used in the message signature. Each advisor sets
# these in Settings (saved per advisor); these are only the starting values.
ADVISOR_NAME    = "Advisor"
ADVISOR_TITLE   = "Insurance Advisor"
ADVISOR_COMPANY = "Star Health Insurance"
# Phone number shown in messages for customers who need help — usually the
# same number this WhatsApp sends from.
ADVISOR_PHONE   = ""

SIGNATURE = (
    "Regards,\n"
    "N SHIVA\n"
    "Senior Insurance Advisor\n"
    "LIC & Star Health Insurance\n"
    f"📞 +91 {ADVISOR_PHONE}"
)

# Sent during "Send Renewal Notices" — includes the PDF attachment.
WHATSAPP_MESSAGE = '🔔 *RENEWAL DUE — Star Health Insurance*\n\nDear *{name}*,\nyour health cover is due for renewal 👇\n\n📅 Due date: *{expiry_date}*\n💰 Premium: *₹{premium}*\n🏥 Cover: *₹{sum_insured}*\n🛡️ Plan: {product_type}\n📄 Policy No: {policy_no}\n\n📎 Your renewal notice is attached.\n✅ Renew before the due date to keep your cover and benefits running without a break.\n\nRegards,\n*{advisor_name}* · {advisor_title}\n{advisor_company} · 📞 {advisor_phone}'

# Sent during "Send Reminders" (~15 days later) — text only, no attachment,
# since the customer already received the renewal notice + PDF earlier.
# Only sent to customers who still appear on the portal's renewal list
# (i.e. haven't paid yet).
REMINDER_MESSAGE = '⏰ Reminder, *{name}*\n\nYour Star Health policy expires on *{expiry_date}* — only a few days left!\n\n💰 Premium: *₹{premium}*\n📄 Policy: {policy_no}\n\nRenew now to keep your cover active 🛡️\nAlready paid? Please ignore this 🙏\n\n— {advisor_name} 📞 {advisor_phone}'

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
EDITABLE_SETTINGS = ("SAFE_TEST_MODE", "TEST_NUMBER", "ADVISOR_NAME", "ADVISOR_TITLE", "ADVISOR_COMPANY",
                     "ADVISOR_PHONE", "WHATSAPP_MESSAGE", "REMINDER_MESSAGE")
try:
    with open(SETTINGS_PATH, encoding="utf-8") as _f:
        _saved = _json.load(_f)
    for _k in EDITABLE_SETTINGS:
        if _k in _saved:
            globals()[_k] = _saved[_k]
except (FileNotFoundError, ValueError):
    pass
