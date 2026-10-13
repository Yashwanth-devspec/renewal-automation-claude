"""
config.py — Central configuration for Star Health Automation
Edit the values here before running any script.
"""
import os

# ─────────────────────────────────────────────
# CHROME PROFILE
# ─────────────────────────────────────────────
# Which Chrome profile is your dad's Star Health / WhatsApp session?
# Found profiles on this Mac:
#   "Default"   → redacted@example.com
#   "Profile 1" → redacted@example.com   ← likely your dad's agent account
#   "Profile 9" → redacted@example.com
#
# Change PROFILE_DIR to the profile that is already logged into
# atompro.starhealth.in AND WhatsApp Web.

HOME = os.path.expanduser("~")
CHROME_USER_DATA_DIR = f"{HOME}/Library/Application Support/Google/Chrome"
PROFILE_DIR = "Profile 1"

# ─────────────────────────────────────────────
# PORTAL SETTINGS
# ─────────────────────────────────────────────
STARHEALTH_URL = "https://atompro.starhealth.in"
RENEWAL_DAYS_AHEAD = 30        # scrape renewals due within this many days

# ─────────────────────────────────────────────
# FILE PATHS
# ─────────────────────────────────────────────
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DOWNLOADS_DIR = os.path.join(BASE_DIR, "downloads")       # renamed PDFs land here
CSV_PATH = os.path.join(BASE_DIR, "renewals.csv")         # master data file

# ─────────────────────────────────────────────
# WHATSAPP MESSAGE TEMPLATES
# ─────────────────────────────────────────────
# Available placeholders: {name}, {policy_no}, {expiry_date}, {due_date}, {due_in}, {premium}, {product_type}, {sum_insured}, {advisor_phone}
# ({due_in} is "in 6 days" / "tomorrow" / "today", counted on the day the message is SENT;
#  {due_date} is the expiry date written out, e.g. "Tue, 20 Oct 2026")
# ({name} is shown in normal case: "VENKAT REDDY" → "Venkat Reddy"; a {product_type} line is left out when unknown)
# ({advisor_phone} is ADVISOR_PHONE below, shown as 9876543210)
# ({sum_insured} is shown as 5,00,000; a line with it is left out when the amount is unknown)
# Short, form-style format (like a standard LIC payment reminder) — a
# greeting, the due date, a one-line action, "ignore if already paid",
# and the signature. No paragraphs, nothing to read past a glance.

# Phone number shown in messages for customers who need help — same number
# this WhatsApp bot sends from. Set it in the dashboard's Settings page: it is
# saved to local_settings.json (never committed), not to this file.
ADVISOR_PHONE = ""

SIGNATURE = (
    "Regards,\n"
    "N SHIVA\n"
    "Senior Insurance Advisor\n"
    "LIC & Star Health Insurance\n"
    f"📞 +91 {ADVISOR_PHONE}"
)

# Sent during "Send Renewal Notices" — includes the PDF attachment.
WHATSAPP_MESSAGE = "🔔 *RENEWAL DUE {due_in}* · Star Health\n\n*{name}*, your health policy is due for renewal.\n\n> 📅 Due date: *{due_date}*\n> 💰 Premium: *₹{premium}*\n> 🛡️ Cover: *₹{sum_insured}*\n> 📋 Plan: {product_type}\n\n👉 Reply *YES* and I'll send your renewal link.\n📎 Renewal notice attached.\n\n_N Shiva · Senior Insurance Advisor_\n_LIC & Star Health Insurance · 📞 {advisor_phone}_"

# Sent during "Send Reminders" (~15 days later) — text only, no attachment,
# since the customer already received the renewal notice + PDF earlier.
# Only sent to customers who still appear on the portal's renewal list
# (i.e. haven't paid yet).
REMINDER_MESSAGE = "⏰ *REMINDER · Renewal due {due_in}*\n\n*{name}*, your Star Health policy is still pending renewal.\n\n> 📅 Due date: *{due_date}*\n> 💰 Premium: *₹{premium}*\n> 📄 Policy No: {policy_no}\n\n👉 Reply *YES* and I'll send your renewal link.\nAlready renewed? Please ignore this 🙏\n\n_N Shiva · Senior Insurance Advisor · 📞 {advisor_phone}_"

# ─────────────────────────────────────────────
# BEHAVIOUR FLAGS
# ─────────────────────────────────────────────
HEADLESS = False          # False = you can watch the browser; True = invisible
SLOW_MO_MS = 200          # ms pause between actions (helps avoid bot detection)
DRY_RUN_WHATSAPP = False  # True = go through motions but don't actually send

# Random pause (seconds) between customers while sending on WhatsApp.
# Keeps the pace human-like so the free WhatsApp number isn't flagged as spam.
SEND_DELAY_SECONDS = (3, 6)

# How the renewal PDF is picked after Attach → Document:
#   False = hand the file straight to WhatsApp's file picker (no Finder window,
#           does not depend on keyboard focus — recommended)
#   True  = open the macOS Finder dialog, Cmd+Shift+G, paste the path, Return
# WhatsApp receives the same file either way.
ATTACH_WITH_FINDER = False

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
TEST_NUMBER    = ""   # set in Settings → saved to local_settings.json, never in git


# ─────────────────────────────────────────────
# SETTINGS SAVED FROM THE DASHBOARD
# ─────────────────────────────────────────────
# The Settings page writes local_settings.json next to this file (git-ignored,
# readable only by you), so real phone numbers never end up in git. Values
# there override the defaults above.
import json as _json
LOCAL_SETTINGS_PATH = os.path.join(BASE_DIR, "local_settings.json")
EDITABLE_SETTINGS = ("SAFE_TEST_MODE", "TEST_NUMBER", "PROFILE_DIR", "ADVISOR_PHONE",
                     "WHATSAPP_MESSAGE", "REMINDER_MESSAGE")
try:
    with open(LOCAL_SETTINGS_PATH, encoding="utf-8") as _f:
        _saved = _json.load(_f)
    for _k in EDITABLE_SETTINGS:
        if _k in _saved:
            globals()[_k] = _saved[_k]
except (FileNotFoundError, ValueError):
    pass
