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
PROFILE_DIR = "Profile 1"   # ← CHANGE THIS if needed"   # ← CHANGE THIS if needed"   # ← CHANGE THIS if needed"   # ← CHANGE THIS if needed"   # ← CHANGE THIS if needed"   # ← CHANGE THIS if needed"   # ← CHANGE THIS if needed"   # ← CHANGE THIS if needed"   # ← CHANGE THIS if needed"   # ← CHANGE THIS if needed"   # ← CHANGE THIS if needed"   # ← CHANGE THIS if needed"   # ← CHANGE THIS if needed"   # ← CHANGE THIS if needed"   # ← CHANGE THIS if needed"   # ← CHANGE THIS if needed"   # ← CHANGE THIS if needed"   # ← CHANGE THIS if needed"   # ← CHANGE THIS if needed"   # ← CHANGE THIS if needed"   # ← CHANGE THIS if needed"   # ← CHANGE THIS if needed"   # ← CHANGE THIS if needed"   # ← CHANGE THIS if needed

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
# Available placeholders: {name}, {policy_no}, {expiry_date}, {premium}
# Short, form-style format (like a standard LIC payment reminder) — a
# greeting, the due date, a one-line action, "ignore if already paid",
# and the signature. No paragraphs, nothing to read past a glance.

# Phone number shown in messages for customers who need help — same number
# this WhatsApp bot sends from.
ADVISOR_PHONE = "9876543210"

SIGNATURE = (
    "Regards,\n"
    "N SHIVA\n"
    "Senior Insurance Advisor\n"
    "LIC & Star Health Insurance\n"
    f"📞 +91 {ADVISOR_PHONE}"
)

# Sent during "Send Renewal Notices" — includes the PDF attachment.
WHATSAPP_MESSAGE = (
    "Dear *{name}*,\n\n"
    "🔔 Your Star Health Insurance policy is due for renewal.\n\n"
    "📄 Policy No: {policy_no}\n"
    "🛡️ Product: *{product_type}*\n"
    "💰 Premium: *{premium}*\n"
    "📅 Due Date: *{expiry_date}*\n\n"
    "📎 Your renewal notice is attached.\n\n"
    "Kindly renew your policy on or before the due date to avoid a break in coverage and ensure uninterrupted policy benefits.\n\n"
    "📞 For any assistance, feel free to call or WhatsApp us.\n\n"
    f"{SIGNATURE}"
)

# Sent during "Send Reminders" (~15 days later) — text only, no attachment,
# since the customer already received the renewal notice + PDF earlier.
# Only sent to customers who still appear on the portal's renewal list
# (i.e. haven't paid yet).
REMINDER_MESSAGE = (
    "Dear *{name}*,\n\n"
    "⏰ Renewal Reminder\n\n"
    "Your Star Health Insurance policy renewal is due on *{expiry_date}*.\n\n"
    "🔢 Policy No: {policy_no}\n"
    "🛡️ Product: *{product_type}*\n"
    "💰 Premium: *{premium}*\n\n"
    "Kindly renew your policy on or before the due date to avoid a break in coverage and ensure uninterrupted policy benefits.\n\n"
    "📞 For any assistance, feel free to call or WhatsApp us.\n\n"
    "Kindly ignore this message if already renewed or paid.\n\n"
    f"{SIGNATURE}"
)

# ─────────────────────────────────────────────
# BEHAVIOUR FLAGS
# ─────────────────────────────────────────────
HEADLESS = False          # False = you can watch the browser; True = invisible
SLOW_MO_MS = 200          # ms pause between actions (helps avoid bot detection)
DRY_RUN_WHATSAPP = False  # True = go through motions but don't actually send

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
TEST_NUMBER    = "9876543210"   # ← your own WhatsApp number, with country code, no +/spaces"   # ← your own WhatsApp number, with country code, no +/spaces"   # ← your own WhatsApp number, with country code, no +/spaces"   # ← your own WhatsApp number, with country code, no +/spaces"   # ← your own WhatsApp number, with country code, no +/spaces"   # ← your own WhatsApp number, with country code, no +/spaces"   # ← your own WhatsApp number, with country code, no +/spaces"   # ← your own WhatsApp number, with country code, no +/spaces"   # ← your own WhatsApp number, with country code, no +/spaces"   # ← your own WhatsApp number, with country code, no +/spaces"   # ← your own WhatsApp number, with country code, no +/spaces"   # ← your own WhatsApp number, with country code, no +/spaces"   # ← your own WhatsApp number, with country code, no +/spaces"   # ← your own WhatsApp number, with country code, no +/spaces"   # ← your own WhatsApp number, with country code, no +/spaces"   # ← your own WhatsApp number, with country code, no +/spaces"   # ← your own WhatsApp number, with country code, no +/spaces"   # ← your own WhatsApp number, with country code, no +/spaces"   # ← your own WhatsApp number, with country code, no +/spaces"   # ← your own WhatsApp number, with country code, no +/spaces"   # ← your own WhatsApp number, with country code, no +/spaces"   # ← your own WhatsApp number, with country code, no +/spaces"   # ← your own WhatsApp number, with country code, no +/spaces"   # ← your own WhatsApp number, with country code, no +/spaces
