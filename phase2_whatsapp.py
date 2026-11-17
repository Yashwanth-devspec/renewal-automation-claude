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
import json
import random
import shutil
import signal
import subprocess
import pyautogui
import pyperclip
from typing import Optional, Tuple, Any
from datetime import datetime
from pathlib import Path

import pandas as pd
from playwright.sync_api import sync_playwright
from playwright._impl._errors import TargetClosedError

from config import (
    CHROME_USER_DATA_DIR, PROFILE_DIR,
    BASE_DIR, CSV_PATH, WHATSAPP_MESSAGE,
    DRY_RUN_WHATSAPP, ADVISOR_PHONE,
)


def _clean_str(val: Any) -> str:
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

# Let the backend's terminate() unwind through `finally` so Chrome is closed.
signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))


# ─────────────────────────────────────────────────────────────
# WhatsApp Chrome profile builder
# ─────────────────────────────────────────────────────────────

def _build_wa_profile() -> str:
    """
    Copy dad's Chrome profile (PROFILE_DIR = 'Profile 1',
    redacted@example.com) into a dedicated temp directory for
    WhatsApp Web. This preserves the existing WhatsApp session so no
    QR code scan is needed.

    Uses the same mechanism as Phase 1's profile builder for the portal.
    Returns the path to the temp user-data-dir.
    """
    TEMP_DIR = os.path.join(BASE_DIR, "temp_chrome_profile_wa")

    if os.path.exists(TEMP_DIR):
        log("Reusing existing WhatsApp session (dad's profile already copied)")
        return TEMP_DIR

    log("Copying dad's Chrome profile for WhatsApp — this is a one-time setup...")

    src_profile = Path(CHROME_USER_DATA_DIR) / PROFILE_DIR
    if not src_profile.exists():
        raise FileNotFoundError(
            f"Chrome profile '{PROFILE_DIR}' not found at:\n  {src_profile}\n"
            f"Check PROFILE_DIR in config.py."
        )

    os.makedirs(TEMP_DIR, exist_ok=True)

    # Copy the profile as "Default" inside the new user-data-dir
    dst_profile = Path(TEMP_DIR) / "Default"
    log(f"  Copying '{PROFILE_DIR}' → temp_chrome_profile_wa/Default …")

    def copy_ignoring_missing(src, dst, *, follow_symlinks=True):
        try:
            shutil.copy2(src, dst, follow_symlinks=follow_symlinks)
        except FileNotFoundError:
            pass

    shutil.copytree(str(src_profile), str(dst_profile),
                    copy_function=copy_ignoring_missing)

    # Copy and patch Local State so Chrome opens Default profile cleanly
    local_state_src = Path(CHROME_USER_DATA_DIR) / "Local State"
    if local_state_src.exists():
        try:
            with open(local_state_src, "r", encoding="utf-8") as f:
                ls = json.load(f)
            ls.setdefault("profile", {})["last_used"] = "Default"
            ls["profile"]["last_active_profiles"] = ["Default"]
            info_cache = ls.get("profile", {}).get("info_cache", {})
            if info_cache:
                orig_info = info_cache.get(PROFILE_DIR, {})
                ls["profile"]["info_cache"] = {"Default": orig_info}
        except Exception as e:
            log(f"  ⚠️  Could not patch Local State ({e}), copying as-is")
            ls = None

        dst_ls = Path(TEMP_DIR) / "Local State"
        if ls is not None:
            with open(dst_ls, "w", encoding="utf-8") as f:
                json.dump(ls, f)
        else:
            shutil.copy2(str(local_state_src), str(dst_ls))

    log("  ✅ WhatsApp Chrome profile ready — dad's session loaded.")
    return TEMP_DIR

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

# True = pick the PDF through the macOS Finder dialog (Cmd+Shift+G + paste path).
# False = hand the file straight to WhatsApp's file picker (no Finder window).
# WhatsApp sees the same thing either way; False does not depend on keyboard focus.
try:
    from config import ATTACH_WITH_FINDER
except ImportError:
    ATTACH_WITH_FINDER = False

CHROME_BINARY = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
DEBUG_PORT    = 9223   # different port from phase1 to avoid conflicts
STOP_FLAG     = os.path.join(BASE_DIR, ".stop_requested")
SELF_CHECK_FAKE = "910000000000"   # can never be a real WhatsApp number
MAX_FAILS_IN_A_ROW = 3              # then stop: WhatsApp has probably changed or logged out
CHAT_SWITCH_SECONDS = 15            # wait this long for the clicked chat to replace the previous one
HISTORY_PATH  = os.path.join(BASE_DIR, "sent_history.csv")  # every real send, across runs

# ── Mode: "notice" (PDF + caption) or "reminder" (text only, no attachment) ───
RENEWAL_MODE  = os.environ.get("RENEWAL_MODE", "notice").strip().lower()
IS_REMINDER   = (RENEWAL_MODE == "reminder")

# Backward-compat: old CSVs used "whatsapp_sent" instead of "notice_sent"
LEGACY_COLUMN_MAP = {"whatsapp_sent": "notice_sent"}
TRACKING_COLUMN = "reminder_sent" if IS_REMINDER else "notice_sent"

# ── WhatsApp Web selectors (verified against the live page, Oct 2026) ────────
NEW_CHAT_BTN    = "[aria-label='New chat']"
DRAWER          = "[data-testid='new-chat-drawer']"
DRAWER_SEARCH   = f"{DRAWER} input[role='textbox']"
DRAWER_SPINNER  = f"{DRAWER} [data-testid='loading-spinner']"
DRAWER_ROWS     = f"{DRAWER} [data-testid='cell-frame-container']"
DRAWER_NO_RESULT = f"{DRAWER} [data-testid^='search-no-results'], {DRAWER} :text('No results found')"
DRAWER_NEW_GROUP = f"{DRAWER} [data-testid='new-chat-drawer-new-group-cell']"  # hidden once a search is applied
DRAWER_OUTSIDE  = f"{DRAWER} [data-testid='section-header']:text('Not in your contacts')"
COMPOSE_BOX     = "#main [data-testid='conversation-compose-box-input']"
ATTACH_BTN      = "#main button[aria-label='Attach']"
CAPTION_BOX     = "[data-testid='media-caption-input-container']"
PREVIEW_SEND    = "div[role='button'][aria-label^='Send']"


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

    test_digits = re.sub(r"\D", "", TEST_NUMBER or "")
    if SAFE_TEST_MODE and not (len(test_digits) == 10 or (len(test_digits) == 12 and test_digits.startswith("91"))):
        log("❌ Test mode is on but no valid test number is set — nothing was sent.")
        log("   Set the test number in Settings (or turn test mode off for real customers).")
        return False

    if SAFE_TEST_MODE:
        log("")
        log("🟡" * 20)
        log("  SAFE_TEST_MODE IS ON")
        log(f"  Every message will be redirected to: {TEST_NUMBER}")
        log("  NO real customer will receive anything during this run.")
        log("  Turn this OFF in Settings before running for real customers.")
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
            else:
                # Keep the real reason (No mobile / PDF missing / last attempt's result)
                problem = _cannot_send(r["mobile"].strip(), r.get("pdf_path", "").strip())
                if problem:
                    df.loc[idx, "send_status"] = f"{problem[0]}: {problem[1]}" if problem[1] else problem[0]
                elif not r["send_status"].strip():
                    df.loc[idx, "send_status"] = "Excluded in review"
        log(f"Skipping {excluded_mask.sum()} customer(s) unticked in the review screen.")
    pending = todo[~excluded_mask]

    # Customers confirmed in the review screen (send_whatsapp == "Yes"):
    # If any customer was sent before, the user intentionally chose to re-send
    # (e.g. customer still hasn't paid after earlier reminder). Honor user selection!
    resend_count = 0
    for idx, r in pending.iterrows():
        key = (RENEWAL_MODE, _clean_str(r["policy_no"]), _clean_str(r["expiry_date"]))
        if key in history:
            resend_count += 1
            log(f"  🔁 {r['name']} — re-sending {'reminder' if IS_REMINDER else 'notice'} (previous send: {history[key]}; confirmed in review)")
    if resend_count:
        log(f"Re-sending to {resend_count} customer(s) confirmed in the review screen.")
    _save(df)

    if pending.empty:
        log("✅ Nothing to send — everyone is up to date!")
        return True

    if DRY_RUN_WHATSAPP:
        log("🔵 DRY RUN mode — messages will NOT actually be sent.")

    try:
        TEMP_DIR = _build_wa_profile()
    except Exception as e:
        log(f"❌ Could not build WhatsApp Chrome profile: {e}")
        return False

    # Close any Chrome still on the debug port (properly first, so its login is saved)
    _close_chrome_gracefully()
    try:
        subprocess.run(
            ["pkill", "-f", f"remote-debugging-port={DEBUG_PORT}"],
            check=False, capture_output=True
        )
        time.sleep(1)
    except Exception:
        pass

    log("Launching Chrome with CDP enabled…")
    chrome_args = [
        CHROME_BINARY,
        f"--remote-debugging-port={DEBUG_PORT}",
        f"--user-data-dir={TEMP_DIR}",
        "--profile-directory=Default",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-default-apps",
        "--disable-session-crashed-bubble",
        "--disable-infobars",
        "--restore-last-session",
    ]
    chrome_proc = subprocess.Popen(
        chrome_args,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    log(f"  Chrome PID: {chrome_proc.pid}")
    time.sleep(3)

    try:
        return _run_sender_session(df, pending)
    except Exception as e:
        log(f"❌ Fatal error: {e}")
        import traceback; traceback.print_exc()
        return False
    finally:
        _close_chrome_gracefully(chrome_proc)


def _close_chrome_gracefully(chrome_proc=None):
    """Quit Chrome like Cmd+Q, so the WhatsApp login and the tab list are saved
    (a hard kill makes Chrome restore extra tabs next time). Force-quit only if it hangs."""
    try:
        import urllib.request
        from websockets.sync.client import connect
        with urllib.request.urlopen(f"http://127.0.0.1:{DEBUG_PORT}/json/version", timeout=2) as r:
            ws_url = json.loads(r.read())["webSocketDebuggerUrl"]
        with connect(ws_url, open_timeout=3) as ws:
            ws.send(json.dumps({"id": 1, "method": "Browser.close"}))
        for _ in range(40):                       # up to ~10 s to save and exit
            time.sleep(0.25)
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{DEBUG_PORT}/json/version", timeout=0.5)
            except Exception:
                return
    except Exception:
        pass
    if chrome_proc is not None:
        try:
            chrome_proc.terminate()
        except Exception:
            pass


def _save(df: pd.DataFrame):
    tmp = f"{CSV_PATH}.tmp"
    clean_df = df.copy()
    for col in clean_df.columns:
        clean_df[col] = clean_df[col].fillna("").astype(str).apply(_clean_str)
    clean_df.to_csv(tmp, index=False)
    os.replace(tmp, CSV_PATH)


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
    """Make the page behave as if its window is in front, even when your dad is using
    another window. Without this WhatsApp's 📎 menu closes as soon as Chrome isn't the
    active app (that's what made 'Document' unclickable). Never raises."""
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

            print(f"  ✅ Connected!")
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
            pane = page.locator("#pane-side")
            if pane.count() > 0 and pane.is_visible():
                print(f"  ✅ WhatsApp Web ready in {elapsed}s")
                return True

            # Check 2: QR code showing — warn user
            qr = page.locator("canvas[aria-label*='QR'], canvas[aria-label*='Scan'], div[data-testid='qrcode']")
            if qr.count() > 0 and qr.is_visible():
                if elapsed - last_print >= 10:
                    print(f"  📱 QR code detected — please scan with phone ({elapsed}s elapsed)")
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
        cdp_url = f"http://127.0.0.1:{DEBUG_PORT}"
        browser, page = _connect_with_retry(p, cdp_url, max_attempts=3)

        log("Opening WhatsApp Web…")
        page.goto("https://web.whatsapp.com", wait_until="domcontentloaded", timeout=120000)
        time.sleep(3)

        if not _wait_for_whatsapp_ready(page, max_wait_seconds=180):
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

        problem = _self_check(page)
        if problem:
            log(f"❌ WhatsApp self-check failed: {problem}")
            log("   Nothing was sent. Check WhatsApp Web (logged in? page changed?) and run again.")
            raise Exception(f"WhatsApp self-check failed: {problem}")
        log("✅ WhatsApp self-check passed (search works) — starting to send.")

        fails_in_a_row = 0
        aborted = False
        for i, (idx, row) in enumerate(pending.iterrows()):
            if _stop_requested():
                log("🛑 Stop requested — not starting any more customers.")
                break

            start = time.time()
            name         = _display_name(_clean_str(row["name"]))
            policy_no    = _clean_str(row["policy_no"])
            mobile       = _clean_str(row["mobile"]).strip()
            pdf_path     = _clean_str(row.get("pdf_path", "")).strip()

            log(f"\n→ [{i+1}/{len(pending)}] {name} ({mobile}) — Policy {policy_no}")

            status, reason = _process_customer(page, row, mobile, pdf_path)

            if status == "Sent":
                df.loc[idx, TRACKING_COLUMN] = "Yes"
                df.loc[idx, "send_status"] = "Sent"
                _record_sent(row)
                log(f"  ✅ Sent to {name}")
            else:
                df.loc[idx, "send_status"] = f"{status}: {reason}" if reason else status
                log(f"  ⚠️  {name} — {status}{': ' + reason if reason else ''}")
            df.loc[idx, "sent_at"] = datetime.now().strftime("%d-%m-%Y %H:%M")
            _save(df)

            elapsed = time.time() - start
            remaining = len(pending) - i - 1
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
    """'9876543210' → '9876543210' (left as typed if it isn't a 10-digit mobile)."""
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
    phone = re.sub(r"\D", "", mobile)
    return "91" + phone if len(phone) == 10 else phone


def _cannot_send(mobile: str, pdf_path: str) -> Optional[Tuple[str, str]]:
    """(status, reason) when this row can never be sent as it stands, else None."""
    if not mobile:
        return "No mobile", ""
    phone = _normalise_phone(mobile)
    if not (len(phone) == 12 and phone.startswith("91")):
        return "Invalid number", mobile
    if not IS_REMINDER and not (pdf_path and os.path.exists(pdf_path)):
        return "PDF missing", os.path.basename(pdf_path) if pdf_path else "not downloaded"
    return None


def _display_name(name: str) -> str:
    """'VENKAT REDDY .' → 'Venkat Reddy' — the portal's all-caps names read like shouting."""
    name = re.sub(r"[\s\-–,.]+$", "", (name or "").strip())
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

    template = REMINDER_MESSAGE if IS_REMINDER else WHATSAPP_MESSAGE
    policy_no = _clean_str(row["policy_no"])
    premium_raw = _clean_str(row.get("premium", ""))
    premium = _indian_number(premium_raw) or premium_raw.replace("₹", "").strip()
    sum_insured = _indian_number(_clean_str(row.get("sum_insured", "")))
    product_type = _clean_str(row.get("product_type", ""))
    # Unknown cover amount / plan / premium — leave out that line instead of showing empty placeholders
    for field, value in (("sum_insured", sum_insured), ("product_type", product_type), ("premium", premium)):
        if not value:
            template = "\n".join(l for l in template.split("\n") if "{" + field + "}" not in l)
    try:
        message = template.format(
            name=_display_name(_clean_str(row["name"])),
            policy_no=policy_no,
            expiry_date=_clean_str(row["expiry_date"]),
            due_in=_due_in(_clean_str(row["expiry_date"])),
            due_date=_due_date(_clean_str(row["expiry_date"])),
            premium=premium,
            product_type=product_type,
            sum_insured=sum_insured,
            advisor_phone=_display_phone(ADVISOR_PHONE),
        )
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
        page.keyboard.press("Meta+A")
        page.keyboard.press("Backspace")
        time.sleep(0.2)
    except Exception:
        pass


# Paste the way a browser does: a 'paste' event carrying the text. WhatsApp's
# editor treats it exactly like Cmd+V (same line breaks and *bold*), but it needs
# no keyboard, no clipboard and no window focus — so your dad can keep using the
# Mac while it sends, and nothing he types can land in a customer's chat.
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
    Paste the message into the box and confirm it actually landed there.
    Never appends to an old draft, retries once, and leaves the box empty if it
    still fails — so nothing half-pasted can be sent later.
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
        test = re.sub(r"\D", "", TEST_NUMBER or "")
        if len(test) == 12:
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


def _send_whatsapp_message(page, phone: str, message: str, pdf_path: Optional[str]) -> Tuple[str, str]:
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
    with open(pdf_path, "rb") as f:
        if f.read(4) != b"%PDF":
            return "Failed", "PDF file is corrupt"

    abs_path = os.path.abspath(pdf_path)
    file_name = os.path.basename(abs_path)
    log(f"  Attaching: {file_name}")

    page.locator(ATTACH_BTN).first.click(timeout=10000)
    time.sleep(1)
    # The attach menu is rendered last; a chat bubble saying "Document" must not match.
    doc_item = page.get_by_text("Document", exact=True).filter(visible=True).last

    if ATTACH_WITH_FINDER:
        doc_item.click(timeout=10000)
        time.sleep(2.5)
        subprocess.run(["osascript", "-e", 'tell application "Google Chrome" to activate'])
        pyperclip.copy(abs_path)
        pyautogui.hotkey("command", "shift", "g")
        time.sleep(0.8)
        pyautogui.hotkey("command", "v")
        time.sleep(0.5)
        pyautogui.press("return")
        time.sleep(0.8)
        pyautogui.press("return")
    else:
        with page.expect_file_chooser(timeout=10000) as fc:
            doc_item.click(timeout=10000)
        fc.value.set_files(abs_path)

    # The preview must show THIS customer's file before anything is sent.
    try:
        page.wait_for_selector(CAPTION_BOX, timeout=20000)
        preview_matched = False
        clean_pol = re.sub(r"\D", "", file_name)
        safe_name = file_name.replace("'", "\\'")

        try:
            page.wait_for_selector(f"[aria-label^='Open document, {safe_name}']", timeout=5000)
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
        return "Failed", "document preview did not show the right PDF"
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


# WhatsApp labels each of your messages Pending (clock) → Sent → Delivered → Read.
CHAT_TITLE = "#main header [data-testid='conversation-info-header-chat-title']"
_IDS_JS = "() => [...document.querySelectorAll('#main [data-id]')].map(r => r.getAttribute('data-id'))"
_NEW_STATUS_JS = """(known) => {
  const seen = new Set(known);
  return [...document.querySelectorAll('#main [data-id]')]
    .filter(r => !seen.has(r.getAttribute('data-id')))
    .map(r => ([...r.querySelectorAll('[aria-label]')].map(e => e.getAttribute('aria-label').trim())
               .find(a => /^(pending|sent|delivered|read)$/i.test(a)) || ''));
}"""


def _message_ids(page) -> list:
    try:
        return page.evaluate(_IDS_JS)
    except Exception:
        return []


def _confirm_left(page, ids_before: list, wait_seconds: int = 30) -> Tuple[str, str]:
    """'Sent' only once the NEW message in the chat shows Sent / Delivered / Read —
    i.e. it really left this computer. Still Pending (clock) means no internet:
    'Unconfirmed', which the review screen does NOT re-tick, so it can't go out twice."""
    statuses = []
    deadline = time.time() + wait_seconds
    while time.time() < deadline:
        try:
            statuses = page.evaluate(_NEW_STATUS_JS, ids_before)
        except Exception:
            statuses = []
        if any(s.lower() in ("sent", "delivered", "read") for s in statuses):
            log(f"  ✓ WhatsApp shows it as {next(s for s in statuses if s.lower() in ('sent', 'delivered', 'read'))}")
            return "Sent", ""
        time.sleep(1)
    if any(s.lower() == "pending" for s in statuses):
        return "Unconfirmed", "still pending after 30s (internet?) — check WhatsApp before re-sending"
    return "Unconfirmed", "couldn't see the message in the chat — check WhatsApp before re-sending"


# ─────────────────────────────────────────────────────────────

if __name__ == "__main__":
    # Exit code 1 tells the backend sending failed (shown in the Dashboard log)
    sys.exit(0 if run_whatsapp_sender() else 1)
