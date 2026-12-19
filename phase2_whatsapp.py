"""
phase2_whatsapp.py
──────────────────
Reads renewals.csv produced by phase1_scraper.py,
opens WhatsApp Web in your existing Chrome profile,
and sends each customer their renewal notice / reminder.

Run:
    python3 phase2_whatsapp.py

Modes (set via RENEWAL_MODE env var, defaults to "notice"):
    notice    → ONE message per customer: the renewal notice PDF with the
                renewal message as its caption. Sends to rows with notice_sent=No.
    reminder  → short text-only reminder (NO attachment). Sends to rows with
                reminder_sent=No.

Policies that share one mobile number (own, parents', children's) go TOGETHER:
one message listing them all (FAMILY_*_MESSAGE) — for a notice it's the caption
of the first PDF, and the other PDFs follow in the same chat with a one-line
label each. Every policy is still tracked and recorded on its own.

Per-customer flow (same steps a person would do on free WhatsApp):
    New chat → type number → wait for WhatsApp's lookup → pick the result
    → (notice) Attach → Document → pick PDF → paste message as caption → Send
    → (reminder) paste message → Send

Safety checks — a message is only sent when:
    • the search result is unambiguous (one row, or one row showing the number)
    • the opened chat is the one that was clicked
    • (notice) the preview shows THIS customer's PDF file name
    • the pasted text actually landed in the caption / message box
Anything else is recorded as failed in the CSV and nothing is sent.

Every row gets a send_status + sent_at in renewals.csv, so the final CSV
shows exactly what happened to each customer.

Safe to re-run — rows already marked Yes are skipped.
Set DRY_RUN_WHATSAPP=True in config.py to test without actually sending.
"""

import os
import re
import csv
import sys
import time
import random
import signal
from typing import Optional, Tuple
from datetime import datetime

import pandas as pd
from playwright.sync_api import sync_playwright
from playwright._impl._errors import TargetClosedError

from config import (
    CSV_PATH, WHATSAPP_MESSAGE, STOP_FLAG, HISTORY_PATH,
    DRY_RUN_WHATSAPP, ADVISOR_PHONE, ADVISOR_NAME, ADVISOR_TITLE, ADVISOR_COMPANY,
    FAMILY_NOTICE_MESSAGE, FAMILY_REMINDER_MESSAGE,
)
import browser as chrome  # shared Chrome launcher (browser.py)
from fileutil import safe_replace  # Windows: retry if the dashboard is reading the file

# Let the backend's terminate() unwind through `finally` so Chrome is closed.
signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))


def _clean_str(val) -> str:
    """Strip Excel formula wrapper (='...', ="..."), apostrophes, or quotes, keeping pure numbers/text."""
    if val is None or pd.isna(val):
        return ""
    s = str(val).strip()
    if s.startswith('="') and s.endswith('"'):
        return s[2:-1].strip()
    if s.startswith("='") and s.endswith("'"):
        return s[2:-1].strip()
    if s.startswith('"') and s.endswith('"'):
        return s[1:-1].strip()
    if s.startswith("'") and s.endswith("'"):
        return s[1:-1].strip()
    if s.startswith("'"):
        return s[1:].strip()
    return s


# Optional: define REMINDER_MESSAGE in config.py to customize.
# Falls back to a sensible default if not present.
try:
    from config import REMINDER_MESSAGE
except ImportError:
    REMINDER_MESSAGE = (
        "Dear {name}, this is a reminder that your Star Health policy "
        "(No: {policy_no}, Product: {product_type}) expires on {expiry_date} and is still pending renewal. "
        "Please renew at the earliest to stay covered."
    )

# Optional safety switch: redirect every send to your own number for testing.
try:
    from config import SAFE_TEST_MODE, TEST_NUMBER
except ImportError:
    SAFE_TEST_MODE = False
    TEST_NUMBER    = ""

# Random pause between customers (seconds) — keeps the pace human-like so the
# free WhatsApp number is less likely to be flagged for spam.
try:
    from config import SEND_DELAY_SECONDS
except ImportError:
    SEND_DELAY_SECONDS = (3, 6)

SELF_CHECK_FAKE = "910000000000"   # can never be a real WhatsApp number
MAX_FAILS_IN_A_ROW = 3              # then stop: WhatsApp has probably changed or logged out
CHAT_SWITCH_SECONDS = 15            # wait this long for the clicked chat to replace the previous one

# ── Mode: "notice" (PDF + caption) or "reminder" (text only, no attachment) ───
RENEWAL_MODE  = os.environ.get("RENEWAL_MODE", "notice").strip().lower()
IS_REMINDER   = (RENEWAL_MODE == "reminder")

# Backward-compat: old CSVs used "whatsapp_sent" instead of "notice_sent"
LEGACY_COLUMN_MAP = {"whatsapp_sent": "notice_sent"}
TRACKING_COLUMN = "reminder_sent" if IS_REMINDER else "notice_sent"

# WhatsApp Web selectors live in sites.py (the one file to update when WhatsApp changes)
from sites import (  # noqa: E402
    NEW_CHAT_BTN, DRAWER_SEARCH, DRAWER_SPINNER, DRAWER_ROWS, DRAWER_NO_RESULT,
    DRAWER_NEW_GROUP, DRAWER_OUTSIDE, COMPOSE_BOX, ATTACH_BTN, CAPTION_BOX,
    PREVIEW_DOC, PREVIEW_SEND, WA_CHAT_LIST, WA_QR, WHATSAPP_URL, WHATSAPP_DISMISS_POPUP_JS,
    CHAT_TITLE, MESSAGE_ROW, MESSAGE_LEFT_STATUSES, MESSAGE_PENDING_STATUS, ATTACH_DOCUMENT, ATTACH_PHOTOS,
)


def log(msg: str):
    ts = datetime.now().strftime("%H:%M:%S")
    print(f"[{ts}] {msg}", flush=True)


def _stop_requested() -> bool:
    return os.path.exists(STOP_FLAG)


# ─────────────────────────────────────────────────────────────
# Main sender
# ─────────────────────────────────────────────────────────────

def run_whatsapp_sender() -> bool:
    """Returns False when sending could not run (WhatsApp didn't load, profile error…)."""
    if not os.path.exists(CSV_PATH) or os.path.getsize(CSV_PATH) == 0:
        log(f"❌ {CSV_PATH} not found or empty.")
        log("   This usually means no customers were found for the selected "
            "date range in Phase 1 — nothing to send.")
        return True

    try:
        df = pd.read_csv(CSV_PATH, dtype=str).fillna("")
    except pd.errors.EmptyDataError:
        log(f"❌ {CSV_PATH} has no data — nothing to send.")
        return True

    if df.empty:
        log("✅ No customers in the CSV for this run — nothing to send.")
        return True

    # Sanitize all string fields, unwrap Excel formulas like ="..."
    for col in df.columns:
        df[col] = df[col].apply(_clean_str)

    # Migrate legacy column name if present
    for old, new in LEGACY_COLUMN_MAP.items():
        if old in df.columns and new not in df.columns:
            df = df.rename(columns={old: new})

    for col in ("notice_sent", "reminder_sent", "send_whatsapp", "send_status", "sent_at"):
        if col not in df.columns:
            df[col] = ""

    log(f"Mode: {RENEWAL_MODE}")

    if SAFE_TEST_MODE and not _valid_phone(TEST_NUMBER):
        log("❌ Test mode is on but no valid test number is set — nothing was sent.")
        log("   Set the test number in Settings (or turn test mode off for real customers).")
        return False

    if SAFE_TEST_MODE:
        log("")
        log("🟡" * 20)
        log("  SAFE_TEST_MODE IS ON")
        log(f"  Every message will be redirected to: {TEST_NUMBER}")
        log("  NO real customer will receive anything during this run.")
        log("  Turn this OFF in config.py before running for real customers.")
        log("🟡" * 20)
        log("")

    # Rows this mode still has to send (phase 1 sets the flag to "No").
    todo = df[df[TRACKING_COLUMN].str.strip().str.lower() == "no"]
    log(f"Customers to message: {len(todo)}  "
        f"(skipping {len(df) - len(todo)} already sent or not part of this mode)")

    history = _sent_history()

    # Customers unticked in the UI review screen
    excluded_mask = todo["send_whatsapp"].str.strip().str.lower() == "no"
    if excluded_mask.any():
        for idx, r in todo[excluded_mask].iterrows():
            key = (RENEWAL_MODE, _clean_str(r["policy_no"]), _clean_str(r["expiry_date"]))
            if key in history:
                df.loc[idx, "send_status"] = f"Already sent {history[key]}"
                df.loc[idx, TRACKING_COLUMN] = "Yes"
                continue
            # Keep the real reason (No mobile / PDF missing / last attempt's result)
            problem = _cannot_send(r["mobile"].strip(), r.get("pdf_path", "").strip())
            if problem:
                df.loc[idx, "send_status"] = f"{problem[0]}: {problem[1]}" if problem[1] else problem[0]
            elif not r["send_status"].strip():
                df.loc[idx, "send_status"] = "Excluded in review"
        log(f"Skipping {excluded_mask.sum()} customer(s) unticked in the review screen.")
    pending = todo[~excluded_mask]

    # Customers who were already sent in an earlier run, but deliberately re-ticked
    # by the user in the review modal, proceed so they can be re-sent cleanly.
    resending = [idx for idx, r in pending.iterrows()
                 if (RENEWAL_MODE, _clean_str(r["policy_no"]), _clean_str(r["expiry_date"])) in history]
    if resending:
        log(f"Re-sending {'reminder' if IS_REMINDER else 'notice'} to {len(resending)} previously sent customer(s) as selected.")
    _save(df)

    if pending.empty:
        log("✅ Nothing to send — everyone is up to date!")
        return True

    if DRY_RUN_WHATSAPP:
        log("🔵 DRY RUN mode — messages will NOT actually be sent.")

    log("Starting Chrome for WhatsApp Web…")
    try:
        chrome.launch("whatsapp")
    except Exception as e:
        log(f"❌ Could not start Chrome: {e}")
        return False

    try:
        return _run_sender_session(df, pending)
    except Exception as e:
        log(f"❌ Fatal error: {e}")
        import traceback; traceback.print_exc()
        return False
    finally:
        try:
            chrome.stop("whatsapp")   # graceful quit, so the login is saved
        except Exception:
            pass


def _save(df: pd.DataFrame):
    tmp = f"{CSV_PATH}.tmp"
    clean_df = df.copy()
    for col in clean_df.columns:
        clean_df[col] = clean_df[col].fillna("").astype(str).apply(_clean_str)
    clean_df.to_csv(tmp, index=False)
    safe_replace(tmp, CSV_PATH)


def _print_whatsapp_load_error():
    print("\n" + "="*60)
    print("  ❌ WHATSAPP WEB FAILED TO LOAD")
    print("="*60)
    print("  Possible reasons:")
    print("  1. WhatsApp session expired — open WhatsApp Web manually")
    print("     and scan QR code, then run again")
    print("  2. Slow internet connection — try again")
    print("  3. Chrome profile issue — check temp_chrome_profile_wa/")
    print("="*60 + "\n")


def _keep_page_active(page):
    """Make the page behave as if its window is in front (needed when Chrome has a
    window, e.g. testing on a Mac: WhatsApp's 📎 menu closes when Chrome isn't the
    active app). Harmless when headless. Never raises."""
    try:
        page.context.new_cdp_session(page).send("Emulation.setFocusEmulationEnabled", {"enabled": True})
    except Exception as e:
        log(f"  ⚠️  Could not keep the page active in the background: {e}")


def _connect_with_retry(p, cdp_url: str, max_attempts: int = 3) -> tuple:
    """Connect to Chrome CDP with retries."""
    for attempt in range(1, max_attempts + 1):
        try:
            print(f"  🔌 Connecting to Chrome (attempt {attempt}/{max_attempts})...")
            browser = p.chromium.connect_over_cdp(cdp_url)
            if browser.contexts:
                ctx = browser.contexts[0]
            else:
                ctx = browser.new_context()

            if ctx.pages:
                page = ctx.pages[0]
            else:
                page = ctx.new_page()
            _keep_page_active(page)

            print("  ✅ Connected!")
            return browser, page
        except Exception as e:
            print(f"  ⚠️  Connection attempt {attempt} failed: {e}")
            if attempt < max_attempts:
                time.sleep(5)
            else:
                raise Exception(f"Failed to connect after {max_attempts} attempts: {e}")


def _wait_for_whatsapp_ready(page, max_wait_seconds: int = 180) -> bool:
    """
    Waits for WhatsApp Web to be fully loaded and ready.
    Handles slow connections, QR scan, and cold starts.
    Returns True if ready, False if timed out.
    """
    print(f"  ⏳ Waiting for WhatsApp Web to load (max {max_wait_seconds}s)...")

    start = time.time()
    check_interval = 3  # check every 3 seconds
    last_print = 0

    while time.time() - start < max_wait_seconds:
        elapsed = int(time.time() - start)

        try:
            # Check 1: Main chat interface loaded
            pane = page.locator(WA_CHAT_LIST)
            if pane.count() > 0 and pane.is_visible():
                print(f"  ✅ WhatsApp Web ready in {elapsed}s")
                return True

            # Check 2: QR code showing — warn user
            qr = page.locator(WA_QR)
            if qr.count() > 0 and qr.is_visible():
                if elapsed - last_print >= 10:
                    print("  📱 ACTION REQUIRED — WhatsApp needs linking: open the WhatsApp screen in the dashboard "
                          f"and scan the QR code with your phone ({elapsed}s elapsed)", flush=True)
                    last_print = elapsed

            # Check 3: Loading screen
            loading = page.locator("text=Loading").first
            if loading.count() > 0:
                if elapsed - last_print >= 15:
                    print(f"  ⏳ WhatsApp loading... ({elapsed}s)")
                    last_print = elapsed

        except Exception:
            pass

        time.sleep(check_interval)

    print(f"  ❌ WhatsApp Web did not load after {max_wait_seconds}s")
    return False


def _preflight_check(page) -> bool:
    """Verify the New chat button is there before starting to send."""
    try:
        btn = page.locator(NEW_CHAT_BTN).first
        if btn.count() > 0 and btn.is_visible():
            print("  ✅ Pre-flight: WhatsApp UI is interactive")
            return True
        print("  ⚠️  Pre-flight: New chat button not found")
        return False
    except Exception as e:
        print(f"  ⚠️  Pre-flight check failed: {e}")
        return False


def _run_sender_session(df: pd.DataFrame, pending: pd.DataFrame):
    with sync_playwright() as p:
        browser, page = _connect_with_retry(p, chrome.cdp_url("whatsapp"), max_attempts=3)

        log("Opening WhatsApp Web…")
        page.goto(WHATSAPP_URL, wait_until="domcontentloaded", timeout=120000)
        time.sleep(3)

        if not _wait_for_whatsapp_ready(page, max_wait_seconds=600):
            chrome.save_snapshot(page, "whatsapp did not load")
            _print_whatsapp_load_error()
            raise Exception("WhatsApp Web failed to load after 3 minutes")

        if not _preflight_check(page):
            print("  ⚠️  WhatsApp UI not interactive — waiting 30 more seconds...")
            time.sleep(30)
            if not _preflight_check(page):
                _print_whatsapp_load_error()
                raise Exception("WhatsApp UI not ready after extended wait")

        log("✅ WhatsApp Web ready.")
        time.sleep(3)  # let the chat list finish settling

        _dismiss_popups(page)
        problem = _self_check(page)
        if problem:
            log(f"❌ WhatsApp self-check failed: {problem}")
            log("   Nothing was sent. Check WhatsApp Web (logged in? page changed?) and run again.")
            chrome.save_snapshot(page, "whatsapp self-check failed")
            raise Exception(f"WhatsApp self-check failed: {problem}")
        log("✅ WhatsApp self-check passed (search works) — starting to send.")

        fails_in_a_row = 0
        aborted = False
        snapshots_taken = 0
        groups = _group_by_number(pending)
        if len(groups) < len(pending):
            log(f"📦 {len(pending)} policies go to {len(groups)} WhatsApp number(s) — "
                "policies on the same number are sent together in one message.")
        for i, (group, part, parts, total) in enumerate(groups):
            if _stop_requested():
                log("🛑 Stop requested — not starting any more customers.")
                break

            start = time.time()
            rows = [(idx, pending.loc[idx]) for idx in group]
            first = rows[0][1]
            mobile = first["mobile"].strip()
            if len(rows) == 1 and parts == 1:
                log(f"\n→ [{i+1}/{len(groups)}] {first['name']} ({mobile}) — Policy {first['policy_no']}")
            else:
                log(f"\n→ [{i+1}/{len(groups)}] {mobile} — {len(rows)} policies together"
                    + (f" (part {part} of {parts})" if parts > 1 else "") + ": "
                    + ", ".join(f"{r['name']} ({r['policy_no']})" for _, r in rows))
            _dismiss_popups(page)

            if len(rows) == 1 and parts == 1:
                results = [(group[0], *_process_customer(page, first, mobile, first.get("pdf_path", "").strip()))]
            else:
                results = _process_family(page, rows, part, parts, total)

            for idx, status, reason in results:
                row = pending.loc[idx]
                df.loc[idx, "send_target"] = "test" if SAFE_TEST_MODE or DRY_RUN_WHATSAPP else "customer"
                if status == "Sent":
                    df.loc[idx, TRACKING_COLUMN] = "Yes"
                    df.loc[idx, "send_status"] = "Sent"      # exactly "Sent": the dashboard counts it
                    _record_sent(row)
                    log(f"  ✅ Sent to {row['name']} — Policy {row['policy_no']}"
                        + (" (together with the others on this number)" if len(rows) > 1 else ""))
                else:
                    df.loc[idx, "send_status"] = f"{status}: {reason}" if reason else status
                    if status == "Unconfirmed":
                        # it may still go out (WhatsApp sends queued messages when the internet is
                        # back): remember it, so neither this nor the other computer sends it again
                        _record_sent(row)
                    log(f"  ⚠️  {row['name']} — {status}{': ' + reason if reason else ''}")
                df.loc[idx, "sent_at"] = datetime.now().strftime("%d-%m-%Y %H:%M")
            _save(df)
            statuses = [st for _, st, _ in results]
            status = next((st for st in statuses if st in ("Failed", "Unconfirmed")), None) \
                or ("Sent" if "Sent" in statuses else statuses[0])
            if status in ("Failed", "Unconfirmed") and snapshots_taken < 3:   # what WhatsApp showed
                reason = next(r for _, st, r in results if st == status)
                chrome.save_snapshot(page, f"send failed {reason}"[:60])
                snapshots_taken += 1

            elapsed = time.time() - start
            remaining = len(groups) - i - 1
            log(f"  ⏱ done in {elapsed:.1f}s — {remaining} left")

            # "Failed" = WhatsApp misbehaved (not a data issue like Not on WhatsApp)
            fails_in_a_row = fails_in_a_row + 1 if status in ("Failed", "Unconfirmed") else 0
            if fails_in_a_row >= MAX_FAILS_IN_A_ROW and remaining > 0:
                log(f"❌ {MAX_FAILS_IN_A_ROW} sends failed in a row — stopping so WhatsApp can be checked.")
                log("   Customers not reached are still pending — use Review & send to continue.")
                aborted = True
                break

            if remaining > 0 and status in ("Sent", "Failed", "Unconfirmed") and not DRY_RUN_WHATSAPP:
                pause = random.uniform(*SEND_DELAY_SECONDS)
                log(f"  ⏸  waiting {pause:.0f}s before next customer")
                time.sleep(pause)

        try:
            browser.close()
        except Exception:
            pass

    # ── End of run summary ────────────────────────────────────
    statuses = df.loc[pending.index, "send_status"].fillna("")
    log(f"\n{'='*50}")
    log(f"✅ Phase 2 complete! ({RENEWAL_MODE} mode)")
    log(f"   ✅ Sent            : {(statuses == 'Sent').sum()} / {len(pending)}")
    for label in ("Not on WhatsApp", "No mobile", "Invalid number", "PDF missing", "Failed"):
        rows = df.loc[pending.index][statuses.str.startswith(label)]
        if not rows.empty:
            log(f"\n   ⚠️  {label} ({len(rows)}):")
            for _, r in rows.iterrows():
                log(f"      • {r['name']} ({r['mobile']}) — {r['send_status']}")
    log(f"{'='*50}\n")
    return not aborted


def _display_phone(raw: str) -> str:
    """'9876543210' → '+91 98765 43210' (left as typed if it isn't a 10-digit mobile)."""
    digits = re.sub(r"\D", "", raw)[-10:]
    return f"+91 {digits[:5]} {digits[5:]}" if len(digits) == 10 else raw


def _indian_number(raw: str) -> str:
    """500000 → '5,00,000'; '' for missing / zero."""
    try:
        f = float(str(raw).replace(",", "").replace("₹", "").strip())
        n = int(f + 0.5) if f >= 0 else int(f - 0.5)
    except (ValueError, TypeError):
        return ""
    if n <= 0:
        return ""
    s = str(n)
    if len(s) <= 3:
        return s
    head, tail = s[:-3], s[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return ",".join([head] + groups + [tail]) if head else ",".join(groups + [tail])


def _normalise_phone(mobile: str) -> str:
    """'98765 43210' / '+91-98765-43210' / '098765 43210' / '0091…' → '919876543210'."""
    phone = re.sub(r"\D", "", mobile)
    if len(phone) == 14 and phone.startswith("0091"):
        phone = phone[2:]
    elif len(phone) == 11 and phone.startswith("0"):
        phone = phone[1:]
    return "91" + phone if len(phone) == 10 else phone


def _valid_phone(number: str) -> bool:
    """An Indian mobile: 10 digits (or 91 + 10 digits)."""
    phone = _normalise_phone(number or "")
    return len(phone) == 12 and phone.startswith("91")


def _cannot_send(mobile: str, pdf_path: str) -> Optional[Tuple[str, str]]:
    """(status, reason) when this row can never be sent as it stands, else None."""
    if not mobile:
        return "No mobile", ""
    phone = _normalise_phone(mobile)
    if not (len(phone) == 12 and phone.startswith("91")):
        return "Invalid number", mobile
    if _valid_phone(ADVISOR_PHONE) and phone == _normalise_phone(ADVISOR_PHONE):
        # agents often fill in their own number when the customer gave none
        return "Advisor's own number", "the portal has your number, not the customer's"
    if not IS_REMINDER and not (pdf_path and os.path.exists(pdf_path)):
        return "PDF missing", os.path.basename(pdf_path) if pdf_path else "not downloaded"
    return None


def _display_name(name: str) -> str:
    """'VENKAT REDDY .' → 'Venkat Reddy', 'MRS.A.SRIVIDYA' → 'Mrs. A. Srividya' — the portal's
    all-caps names read like shouting."""
    name = re.sub(r"[\s\-–,.]+$", "", (name or "").strip())
    name = re.sub(r"\.(?=\S)", ". ", name)              # initials: 'V.KRISHNA' → 'V. KRISHNA'
    name = re.sub(r"\s+", " ", name)
    return name.title() if name.isupper() else name


def _due_in(expiry_date: str) -> str:
    """'in 6 days' / 'tomorrow' / 'today' / '2 days ago' — counted on the day the message is SENT,
    so it's right even when the list was scraped days earlier."""
    try:
        due = datetime.strptime(expiry_date.strip(), "%d-%m-%Y").date()
    except ValueError:
        return f"on {expiry_date}"
    days = (due - datetime.now().date()).days
    if days > 1:
        return f"in {days} days"
    if days == 1:
        return "tomorrow"
    if days == 0:
        return "today"
    return f"{-days} day{'s' if days < -1 else ''} ago"


def _due_date(expiry_date: str) -> str:
    """'20-10-2026' → 'Tue, 20 Oct 2026' (left as it is if it isn't a date)."""
    try:
        return datetime.strptime(expiry_date.strip(), "%d-%m-%Y").strftime("%a, %d %b %Y")
    except ValueError:
        return expiry_date


def _process_customer(page, row, mobile: str, pdf_path: str) -> Tuple[str, str]:
    """Validate the row, then send. Returns (status, reason)."""
    problem = _cannot_send(mobile, pdf_path)
    if problem:
        return problem
    phone = _normalise_phone(mobile)

    if SAFE_TEST_MODE:
        log(f"  🟡 [SAFE TEST] Redirecting {phone} → {TEST_NUMBER}")
        phone = _normalise_phone(TEST_NUMBER)

    try:
        message = _fill(REMINDER_MESSAGE if IS_REMINDER else WHATSAPP_MESSAGE, row)
    except (KeyError, IndexError, ValueError) as e:
        return "Failed", f"message template error ({e})"

    if DRY_RUN_WHATSAPP:
        log(f"  [DRY RUN] Would send to +{phone}" + (f" with {os.path.basename(pdf_path)}" if not IS_REMINDER else ""))
        return "Sent", ""

    try:
        return _send_whatsapp_message(page, phone, message, None if IS_REMINDER else pdf_path)
    except TargetClosedError as e:
        return "Failed", f"browser closed ({e})"
    except Exception as e:
        _reset_ui(page)
        return "Failed", f"unexpected error ({e})"


def _signature() -> dict:
    return {"advisor_phone": _display_phone(ADVISOR_PHONE), "advisor_name": ADVISOR_NAME,
            "advisor_title": ADVISOR_TITLE, "advisor_company": ADVISOR_COMPANY}


def _fill(template: str, row) -> str:
    """One policy's message from the Settings template (raises on a broken template)."""
    sum_insured = _indian_number(_clean_str(row.get("sum_insured", "")))
    product_type = _clean_str(row.get("product_type", ""))
    premium_raw = _clean_str(row.get("premium", ""))
    premium = _indian_number(premium_raw) or premium_raw.replace("₹", "").strip()
    policy_no = re.sub(r"_split\d*$", "", _clean_str(row.get("policy_no", "")), flags=re.IGNORECASE)
    # Unknown cover amount / plan / premium — leave out that line instead of showing empty placeholders
    template_lines = template.replace("\r\n", "\n").split("\n")
    for field, value in (("sum_insured", sum_insured), ("product_type", product_type), ("premium", premium)):
        if not value:
            template_lines = [l for l in template_lines if "{" + field + "}" not in l]
    return "\n".join(template_lines).format(
        name=_display_name(_clean_str(row["name"])),
        policy_no=policy_no,
        expiry_date=_clean_str(row["expiry_date"]),
        due_in=_due_in(_clean_str(row["expiry_date"])),
        due_date=_due_date(_clean_str(row["expiry_date"])),
        premium=premium,
        product_type=product_type,
        sum_insured=sum_insured,
        **_signature(),
    )


# ─────────────────────────────────────────────────────────────
# Several policies on one number → one message
# ─────────────────────────────────────────────────────────────

MAX_PER_MESSAGE = 4   # more policies on one number (a shop owner's number on every worker's
                      # policy) are split into parts — a caption holds at most 1024 characters


def _group_by_number(pending: pd.DataFrame) -> list:
    """[(idx list, part, parts, total), …] — rows sharing a valid mobile number together
    (soonest due first), in the order the numbers first appear, at most MAX_PER_MESSAGE
    per message. A row without a usable number stays on its own."""
    groups = {}
    for idx, r in pending.iterrows():
        mobile = r["mobile"].strip()
        key = _normalise_phone(mobile) if _valid_phone(mobile) else f"row-{idx}"
        groups.setdefault(key, []).append(idx)
    out = []
    for g in groups.values():
        g = sorted(g, key=lambda i: (_expiry_key(pending.loc[i, "expiry_date"]), str(pending.loc[i, "policy_no"])))
        count = -(-len(g) // MAX_PER_MESSAGE)            # even parts: 5 → 3 + 2, never 4 + 1
        size, extra = divmod(len(g), count)
        parts, start = [], 0
        for n in range(count):
            end = start + size + (1 if n < extra else 0)
            parts.append(g[start:end])
            start = end
        out += [(part, n, len(parts), len(g)) for n, part in enumerate(parts, 1)]
    return out


def _expiry_key(expiry_date: str):
    try:
        return datetime.strptime(str(expiry_date).strip(), "%d-%m-%Y")
    except ValueError:
        return datetime.max


def _family_message(rows: list, part: int = 1, parts: int = 1, total: int = 0) -> str:
    """The one message for several policies on one number (rows: soonest due first).
    Each policy is its own numbered block, matching the numbered PDFs that follow.
    Long names/plans switch to one line per policy so it always fits a caption."""
    for style in ("full", "short", "shortest"):
        text = _family_text(rows, style, part, parts, total or len(rows))
        if len(text) <= CAPTION_LIMIT:
            break
    return text


CAPTION_LIMIT = 1024


def _family_text(rows: list, style: str, part: int, parts: int, total: int) -> str:
    names = {_display_name(r["name"]) for r in rows}
    one_person = len(names) == 1
    blocks = []
    for n, r in enumerate(rows, 1):
        premium = r.get("premium", "").strip()
        title = _policy_title(r, one_person)
        disp_pno = re.sub(r"_split\d*$", "", _clean_str(r['policy_no']), flags=re.IGNORECASE)
        if style == "full":
            block = [f"*{_number_emoji(n)} {title}*",
                     f"> 📅 Due: *{_due_date(r['expiry_date'])}* ({_due_in(r['expiry_date'])})"]
            if premium:
                block.append(f"> 💰 Premium: *₹{premium}*")
            block.append(f"> 📄 Policy No: {disp_pno}")
        elif style == "short":
            block = [f"*{_number_emoji(n)} {title}*",
                     f"> 📅 *{_due_date(r['expiry_date'])}*" + (f" · ₹{premium}" if premium else "")
                     + f" · No. {disp_pno}"]
        else:   # very long names: name only, the PDFs carry the rest
            block = [f"*{_number_emoji(n)} {_display_name(r['name'])[:40]}* · {_due_date(r['expiry_date'])}"]
        blocks.append("\n".join(block))
    policies = ("\n\n" if style == "full" else "\n").join(blocks)
    if parts > 1:
        policies += f"\n\n_Part {part} of {parts} — {total} policies in all; the rest come in the next message._"
    template = FAMILY_REMINDER_MESSAGE if IS_REMINDER else FAMILY_NOTICE_MESSAGE
    return template.replace("\r\n", "\n").format(
        greeting=names.pop() if one_person else "Hello",
        about=(f"{total} of your health policies are" if one_person
               else f"{total} health policies on this number are"),
        count=len(rows),
        headline=f"{total} POLICIES" + (f" (PART {part} OF {parts})" if parts > 1 else ""),
        policies=policies,
        due_in=_due_in(rows[0]["expiry_date"]),
        **_signature(),
    )


def _number_emoji(n: int) -> str:
    return f"{n}\ufe0f\u20e3" if 1 <= n <= 9 else f"{n}."


TOP_UP_WORDS = ("SURPLUS", "TOP UP", "TOP-UP", "TOPUP")   # Star Health's top-up plans (Super Surplus…)


def _plan_name(row) -> str:
    """'SUPER SURPLUS' → 'Super Surplus (top-up)'; '' when the plan is unknown."""
    product = row.get("product_type", "").strip()
    if not product:
        return ""
    name = product.title() if product.isupper() else product
    if any(w in product.upper() for w in TOP_UP_WORDS) and "top" not in name.lower():
        name += " (top-up)"
    return name


def _policy_title(row, one_person: bool) -> str:
    """How a policy is named in a message for several policies.
    Different people: 'Lakshmi Devi — Senior Citizens Red Carpet'.
    One person with several policies (e.g. a base policy + a top-up): the PLAN tells
    them apart — 'Family Health Optima', 'Super Surplus (top-up)'."""
    plan = _plan_name(row)
    if one_person:
        disp_pno = re.sub(r"_split\d*$", "", _clean_str(row["policy_no"]), flags=re.IGNORECASE)
        return plan or f"Policy {disp_pno}"
    return _display_name(row["name"]) + (f" — {plan}" if plan else "")


def _notice_label(n: int, total: int, row, one_person: bool) -> str:
    """Caption of PDF 2, 3… so each file clearly says which policy it is."""
    disp_pno = re.sub(r"_split\d*$", "", _clean_str(row["policy_no"]), flags=re.IGNORECASE)
    return (f"📄 *Renewal notice {n} of {total}*\n"
            f"*{_number_emoji(n)} {_policy_title(row, one_person)}*\n"
            f"Policy No: {disp_pno} · Due {_due_date(row['expiry_date'])}")


def _process_family(page, rows: list, part: int = 1, parts: int = 1, total: int = 0) -> list:
    """Send several policies on one number together. rows: [(idx, row)], soonest due first.
    Returns [(idx, status, reason)] — one result per policy.

    Notice: the first PDF carries the whole message as its caption; each other PDF
    follows in the SAME (already verified) chat with a one-line label. If the first
    one doesn't go, the others aren't tried — they stay pending for the next run."""
    results, ready = [], []
    for idx, row in rows:
        problem = _cannot_send(row["mobile"].strip(), row.get("pdf_path", "").strip())
        if problem:
            results.append((idx, *problem))
        else:
            ready.append((idx, row))
    if len(ready) == 1:
        idx, row = ready[0]
        return results + [(idx, *_process_customer(page, row, row["mobile"].strip(), row.get("pdf_path", "").strip()))]
    if not ready:
        return results

    phone = _normalise_phone(ready[0][1]["mobile"])
    if SAFE_TEST_MODE:
        log(f"  🟡 [SAFE TEST] Redirecting {phone} → {TEST_NUMBER}")
        phone = _normalise_phone(TEST_NUMBER)
    one_person = len({_display_name(r["name"]) for _, r in ready}) == 1
    try:
        # policies that can't go (no PDF…) aren't counted in the message — it only lists what it sends
        message = _family_message([r for _, r in ready], part, parts, (total or len(rows)) - len(results))
    except (KeyError, IndexError, ValueError) as e:
        return results + [(idx, "Failed", f"family message template error ({e})") for idx, _ in ready]

    if DRY_RUN_WHATSAPP:
        log(f"  [DRY RUN] Would send {len(ready)} policies together to +{phone}")
        return results + [(idx, "Sent", "") for idx, _ in ready]

    try:
        first_idx, first = ready[0]
        status, reason = _send_whatsapp_message(page, phone, message,
                                                None if IS_REMINDER else first.get("pdf_path", "").strip())
        if status == "Not on WhatsApp":    # the same number for all of them
            return results + [(idx, status, reason) for idx, _ in ready]
        if IS_REMINDER or status != "Sent":
            # a reminder is one text for all of them; a notice whose first part didn't go stops here
            later = (status, reason) if IS_REMINDER else \
                ("Failed", f"not sent — the first message to this number {status.lower()}; will go together next time")
            return results + [(first_idx, status, reason)] + [(idx, *later) for idx, _ in ready[1:]]
        results.append((first_idx, "Sent", ""))
        for n, (idx, row) in enumerate(ready[1:], 2):
            time.sleep(random.uniform(1, 2))
            caption = _notice_label(n, len(ready), row, one_person)
            status, reason = _send_pdf_with_caption(page, row.get("pdf_path", "").strip(), caption)
            results.append((idx, status, reason))
            if status != "Sent":
                results += [(i, "Failed", "not sent — an earlier notice to this number didn't go")
                            for i, _ in ready[n:]]
                break
        return results
    except TargetClosedError as e:
        done = {i for i, _, _ in results}
        return results + [(idx, "Failed", f"browser closed ({e})") for idx, _ in ready if idx not in done]
    except Exception as e:
        _reset_ui(page)
        done = {i for i, _, _ in results}
        return results + [(idx, "Failed", f"unexpected error ({e})") for idx, _ in ready if idx not in done]


# ─────────────────────────────────────────────────────────────
# WhatsApp send logic
# ─────────────────────────────────────────────────────────────


def _opened_chat(page, phone: str, title: str) -> Optional[str]:
    """None when the open chat is `title` / `phone` — the search was by number, so it
    must be that exact result, by WhatsApp's own name for it (never the portal's
    spelling). Otherwise the name of the chat that IS showing."""
    aria = _compose_label(page)
    try:
        header = page.locator(CHAT_TITLE).first.inner_text(timeout=2000).strip()
    except Exception:
        header = ""
    if bool(title) and (title in aria or header == title) \
            or phone[-10:] in re.sub(r"\D", "", aria + " " + header):
        return None
    return header or aria


def _reset_ui(page):
    """Close a stuck document preview / dialog so the next customer starts clean."""
    try:
        if page.locator(CAPTION_BOX).count() > 0:
            page.keyboard.press("Escape")
            time.sleep(1)
        discard = page.get_by_role("button", name="Discard")
        if discard.count() > 0 and discard.first.is_visible():
            discard.first.click(timeout=3000)
            time.sleep(1)
    except Exception:
        pass


def _box_text(box) -> str:
    try:
        return box.inner_text(timeout=2000).replace("*", "").strip()
    except Exception:
        return ""


def _clear_box(page, box):
    """Empty a WhatsApp message/caption box (select all + delete inside it)."""
    try:
        box.click(timeout=3000)
        page.keyboard.press("ControlOrMeta+A")
        page.keyboard.press("Backspace")
        time.sleep(0.2)
    except Exception:
        pass


# Paste the way a browser does: a 'paste' event carrying the text. WhatsApp's
# editor treats it exactly like Ctrl/Cmd+V (verified: identical result), but it
# needs no OS keyboard or clipboard — so it works on a headless server and the
# keyboard/mouse can't interfere.
_PASTE_JS = """([sel, text]) => {
  const el = document.querySelector(sel);
  if (!el) return false;
  el.focus();
  const dt = new DataTransfer();
  dt.setData('text/plain', text);
  el.dispatchEvent(new ClipboardEvent('paste', {clipboardData: dt, bubbles: true, cancelable: true}));
  return true;
}"""


def _paste_into(page, box_selector: str, message: str) -> bool:
    """
    Paste the message into the box (keeps line breaks and *bold* exactly as in
    the template) and confirm it actually landed there. Never appends to an old
    draft, retries once, and leaves the box empty if it still fails — so
    nothing half-pasted can be sent later.
    """
    box = page.locator(box_selector).first
    first_line = next((l for l in message.splitlines() if l.strip()), "").replace("*", "").strip()
    expected = first_line[:20]
    if not expected:
        return False

    for attempt in (1, 2):
        if _box_text(box):
            _clear_box(page, box)
        box.click(timeout=5000)
        time.sleep(0.3)
        page.evaluate(_PASTE_JS, [box_selector, message])

        deadline = time.time() + 2.5
        while time.time() < deadline:
            if expected in _box_text(box):
                return True
            time.sleep(0.25)
        log(f"  ⚠️  Paste didn't land (attempt {attempt}/2)" + (" — retrying" if attempt == 1 else ""))

    if _box_text(box):
        _clear_box(page, box)
    return False


def _sent_history() -> dict:
    """{(mode, policy_no, expiry_date): sent_at} for every real send so far (test sends aren't recorded)."""
    out = {}
    try:
        with open(HISTORY_PATH, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                pol = _clean_str(r.get("policy_no", ""))
                exp = _clean_str(r.get("expiry_date", ""))
                mode = _clean_str(r.get("mode", ""))
                out[(mode, pol, exp)] = _clean_str(r.get("sent_at", ""))
    except FileNotFoundError:
        pass
    return out


def _record_sent(row):
    """
    Append a real send to sent_history.csv. The review screen uses it to flag
    customers who already got this notice/reminder for the same expiry (e.g.
    when two months' date ranges overlap). Test-mode and dry-run sends never
    reached the customer, so they are not recorded.
    """
    if SAFE_TEST_MODE or DRY_RUN_WHATSAPP:
        return
    new_file = not os.path.exists(HISTORY_PATH)
    with open(HISTORY_PATH, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new_file:
            w.writerow(["sent_at", "mode", "policy_no", "expiry_date", "name", "mobile"])
        w.writerow([
            datetime.now().strftime("%d-%m-%Y %H:%M"),
            RENEWAL_MODE,
            _clean_str(row["policy_no"]),
            _clean_str(row["expiry_date"]),
            _clean_str(row["name"]),
            _clean_str(row["mobile"]),
        ])


# WhatsApp Web sometimes opens an announcement over everything ("What's new on
# WhatsApp Web", tips) — especially right after linking. It hides the New chat
# button, so close it the way a person would: its own Continue / OK / close button.
# (The script lives in browser.py — the dashboard's WhatsApp screen uses it too.)


def _dismiss_popups(page):
    """Close WhatsApp announcement pop-ups (up to 3 stacked); never raises."""
    try:
        for _ in range(3):
            clicked = page.evaluate(WHATSAPP_DISMISS_POPUP_JS)
            if not clicked:
                return
            log(f"  ℹ️  Closed a WhatsApp pop-up ({clicked})")
            time.sleep(1)
    except Exception:
        pass


def _self_check(page) -> Optional[str]:
    """
    Before messaging anyone, prove WhatsApp search still behaves the way this
    script expects: a number that can't exist must come back "not found", and
    the test number (if set) must be found. Only searches — nothing is opened
    or sent. Returns a problem description, or None when all is well.
    """
    try:
        result, _, info = _search_new_chat(page, SELF_CHECK_FAKE)
        if result != "not_found":
            return f"a fake number wasn't reported as 'not found' ({result} {info})".strip()
        test = _normalise_phone(TEST_NUMBER or "")
        if _valid_phone(test):
            result, _, info = _search_new_chat(page, test)
            if result != "found":
                return f"the test number {TEST_NUMBER} wasn't found ({result} {info})".strip()
        page.locator(DRAWER_SEARCH).first.fill("")
        return None
    except Exception as e:
        return f"WhatsApp search didn't work ({e})"


def _compose_label(page) -> str:
    try:
        box = page.locator(COMPOSE_BOX)
        return (box.first.get_attribute("aria-label", timeout=1000) or "") if box.count() else ""
    except Exception:
        return ""


def _search_new_chat(page, phone: str):
    """
    Open New chat, enter the number, and wait until the result is certain:
      • saved contact  → one contact row, steady for a moment (no need to wait
                         for "Looking outside your contacts…" — that lookup can't
                         turn up a different person for the same number)
      • unsaved number → WhatsApp's outside-contacts lookup finishes
      • not on WhatsApp → "No results found"

    Returns ("found", row_locator, title) | ("not_found", None, "") |
            ("ambiguous", None, reason)
    """
    if page.locator(DRAWER_SEARCH).count() == 0:
        page.locator(NEW_CHAT_BTN).first.click(timeout=10000)
        page.wait_for_selector(DRAWER_SEARCH, timeout=10000)

    box = page.locator(DRAWER_SEARCH).first
    box.fill(phone)   # whole number at once (typing digit-by-digit only cost time)

    deadline = time.time() + 25
    steady_title, steady_since = None, 0.0
    while time.time() < deadline:
        time.sleep(0.3)
        if page.locator(DRAWER_NEW_GROUP).count() > 0:
            continue  # search not applied yet — still the default contact list
        searching = page.locator(DRAWER_SPINNER).count() > 0
        # "No results" only counts once the outside-contacts lookup is over
        if not searching and page.locator(DRAWER_NO_RESULT).count() > 0:
            return "not_found", None, ""
        rows = page.locator(DRAWER_ROWS)
        count = rows.count()
        if not searching:
            if count > 0:
                time.sleep(0.5)  # let late rows render
                break
            continue
        # Lookup still running: accept early only for a single saved-contact row
        if count == 1 and page.locator(DRAWER_OUTSIDE).count() == 0:
            title = rows.first.inner_text()
            if title != steady_title:
                steady_title, steady_since = title, time.time()
            elif time.time() - steady_since >= 0.6:
                break
        else:
            steady_title = None
    else:
        return "ambiguous", None, "WhatsApp search did not finish in 25s"

    if page.locator(DRAWER_NO_RESULT).count() > 0:
        return "not_found", None, ""

    rows = page.locator(DRAWER_ROWS)
    count = rows.count()
    last10 = phone[-10:]
    number_matches = [i for i in range(count)
                      if last10 in re.sub(r"\D", "", rows.nth(i).inner_text())]

    if len(number_matches) == 1:
        pick = number_matches[0]
    elif count == 1:
        pick = 0          # saved contact — row shows the name only
    else:
        return "ambiguous", None, f"{count} search results — check manually"

    row = rows.nth(pick)
    title_el = row.locator("[data-testid='cell-frame-title'] span[title]").first
    title = title_el.get_attribute("title") if title_el.count() else row.inner_text().split("\n")[0]
    return "found", row, (title or "").strip()


def _send_whatsapp_message(page, phone: str, message: str, pdf_path: Optional[str],
                           image_path: Optional[str] = None) -> Tuple[str, str]:
    """
    Open the chat for `phone` and send `message` (as the PDF's caption when
    pdf_path is given). Returns (status, reason).
    """
    _reset_ui(page)
    log(f"  Searching for: +{phone}")

    for attempt in (1, 2):
        result, row, info = _search_new_chat(page, phone)
        if result == "not_found":
            page.locator(DRAWER_SEARCH).first.fill("")
            return "Not on WhatsApp", ""
        if result == "ambiguous":
            page.locator(DRAWER_SEARCH).first.fill("")
            return "Failed", info

        title = info   # WhatsApp's name for this number's search result (the saved name, or the number)
        log(f"  Opening chat: {title}")
        row.click(timeout=5000)

        # Confirm the chat that opened is the one we clicked — the compose box is
        # labelled "Type a message to <name>". This stops a message going into the
        # previous customer's chat if the click didn't open the new one.
        try:
            page.wait_for_selector(COMPOSE_BOX, timeout=10000)
        except Exception:
            return "Failed", "chat did not open"
        # The previous customer's chat stays on screen until the new one has loaded —
        # on a slow laptop that takes a few seconds, so wait for the switch.
        deadline = time.time() + CHAT_SWITCH_SECONDS
        while True:
            shown = _opened_chat(page, phone, title)
            if shown is None or time.time() > deadline:
                break
            time.sleep(0.5)
        if shown is None:
            break
        if attempt == 1:
            log(f"  ↻ '{shown}' is still showing — searching again")
            _reset_ui(page)
    else:
        return "Failed", f"opened chat '{shown}' is not the search result '{title}'"

    if image_path:
        return _send_file_with_caption(page, image_path, message, photo=True)
    if not pdf_path:
        if not _paste_into(page, COMPOSE_BOX, message):
            return "Failed", "message did not paste into the chat box"
        ids_before = _message_ids(page)
        page.keyboard.press("Enter")
        time.sleep(2)
        leftover = page.locator(COMPOSE_BOX).first.inner_text().strip()
        if leftover:
            return "Failed", "message stayed in the chat box after Enter"
        return _confirm_left(page, ids_before)

    return _send_pdf_with_caption(page, pdf_path, message)


def _send_pdf_with_caption(page, pdf_path: str, message: str) -> Tuple[str, str]:
    """Attach → Document → pick PDF → paste caption → Send (one message)."""
    return _send_file_with_caption(page, pdf_path, message, photo=False)


def _send_file_with_caption(page, pdf_path: str, message: str, photo: bool) -> Tuple[str, str]:
    """Attach → Document (a PDF) or Photos & videos (a card image) → pick the file →
    paste caption → Send (one message)."""
    with open(pdf_path, "rb") as f:
        head = f.read(8)
    if not photo and head[:4] != b"%PDF":
        return "Failed", "PDF file is corrupt"
    if photo and head != b"\x89PNG\r\n\x1a\n":
        return "Failed", "card image is missing or damaged"
    menu_item = ATTACH_PHOTOS if photo else ATTACH_DOCUMENT

    abs_path = os.path.abspath(pdf_path)
    file_name = os.path.basename(abs_path)
    log(f"  Attaching: {file_name}")

    # The attach menu is rendered last; a chat bubble saying "Document" must not match.
    # Two tries: right after WhatsApp opens, a tooltip (e.g. "Now you can make voice and
    # video calls") can appear by the chat header and the first click opens nothing.
    doc_item = None
    for attempt in (1, 2):
        _dismiss_popups(page)
        page.locator(ATTACH_BTN).first.click(timeout=10000)
        item = page.get_by_text(menu_item, exact=True).filter(visible=True).last
        try:
            item.wait_for(state="visible", timeout=6000)
            doc_item = item
            break
        except Exception:
            log(f"  ⚠️  Attach menu didn't open (try {attempt}/2)")
            time.sleep(1)     # no Escape: with no menu open it would close the (verified) chat
    if doc_item is None:
        return "Failed", "the attach menu didn't open — nothing was sent"

    with page.expect_file_chooser(timeout=10000) as fc:
        doc_item.click(timeout=10000)
    fc.value.set_files(abs_path)

    # The preview must show THIS customer's file before anything is sent.
    try:
        page.wait_for_selector(CAPTION_BOX, timeout=20000)
        if not photo:      # a photo preview has no file name to check — the editor opening is enough
            preview_matched = False
            clean_pol = re.sub(r"\D", "", file_name)
            css_name = file_name.replace("\\", "\\\\").replace("'", "\\'")   # e.g. D'SOUZA_123.pdf
            try:
                page.wait_for_selector(PREVIEW_DOC.format(file_name=css_name), timeout=5000)
                preview_matched = True
            except Exception:
                pass

            if not preview_matched and clean_pol:
                try:
                    page.wait_for_selector(f"[aria-label*='{clean_pol}']", timeout=5000)
                    preview_matched = True
                except Exception:
                    pass

            if not preview_matched:
                has_match = page.evaluate("""(name, pol) => {
                    const els = document.querySelectorAll("[aria-label*='Open document'], [data-testid='media-caption-input-container']");
                    for (const el of els) {
                        const label = el.getAttribute("aria-label") || "";
                        const text = el.innerText || "";
                        if (label.includes(name) || text.includes(name) || (pol && (label.includes(pol) || text.includes(pol)))) {
                            return true;
                        }
                    }
                    return false;
                }""", file_name, clean_pol)
                if has_match:
                    preview_matched = True

            if not preview_matched:
                _reset_ui(page)
                return "Failed", "document preview did not show the right PDF"
    except Exception:
        _reset_ui(page)
        return "Failed", "the photo editor did not open" if photo else "document preview did not show the right PDF"
    time.sleep(1)

    if not _paste_into(page, CAPTION_BOX, message):
        _reset_ui(page)
        return "Failed", "message did not paste into the caption"

    ids_before = _message_ids(page)
    send_btn = page.locator(PREVIEW_SEND).last
    send_btn.click(timeout=5000)
    try:
        page.wait_for_selector(CAPTION_BOX, state="detached", timeout=20000)
    except Exception:
        _reset_ui(page)
        return "Failed", "preview did not close after Send"
    return _confirm_left(page, ids_before)


_IDS_JS = "(sel) => [...document.querySelectorAll(sel)].map(r => r.getAttribute('data-id'))"
_NEW_STATUS_JS = """([sel, known, labels]) => {
  const seen = new Set(known);
  const re = new RegExp('^(' + labels.join('|') + ')$', 'i');
  return [...document.querySelectorAll(sel)]
    .filter(r => !seen.has(r.getAttribute('data-id')))
    .map(r => ([...r.querySelectorAll('[aria-label]')].map(e => e.getAttribute('aria-label').trim())
               .find(a => re.test(a)) || ''));
}"""


def _message_ids(page) -> list:
    try:
        return page.evaluate(_IDS_JS, MESSAGE_ROW)
    except Exception:
        return []


def _confirm_left(page, ids_before: list, wait_seconds: int = 30) -> Tuple[str, str]:
    """'Sent' only once the NEW message in the chat shows Sent / Delivered / Read —
    i.e. it really left. Still Pending (clock) means no internet: 'Unconfirmed',
    which the review screen does NOT re-tick, so it can't go out twice."""
    labels = list(MESSAGE_LEFT_STATUSES) + [MESSAGE_PENDING_STATUS]
    statuses = []
    deadline = time.time() + wait_seconds
    while time.time() < deadline:
        try:
            statuses = [s.lower() for s in page.evaluate(_NEW_STATUS_JS, [MESSAGE_ROW, ids_before, labels])]
        except Exception:
            statuses = []
        left = [s for s in statuses if s in MESSAGE_LEFT_STATUSES]
        if left:
            log(f"  ✓ WhatsApp shows it as {left[0].capitalize()}")
            return "Sent", ""
        time.sleep(1)
    if MESSAGE_PENDING_STATUS in statuses:
        return "Unconfirmed", "still pending after 30s (internet?) — check WhatsApp before re-sending"
    return "Unconfirmed", "couldn't see the message in the chat — check WhatsApp before re-sending"


# ─────────────────────────────────────────────────────────────

if __name__ == "__main__":
    # Exit code 1 tells the backend sending failed (shown in the Dashboard log)
    sys.exit(0 if run_whatsapp_sender() else 1)
