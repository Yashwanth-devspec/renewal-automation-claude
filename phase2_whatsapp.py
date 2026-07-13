"""
phase2_whatsapp.py
──────────────────
Reads renewals.csv produced by phase1_scraper.py,
opens WhatsApp Web in your existing Chrome profile,
and sends each customer their renewal notice PDF.

Run:
    python3 phase2_whatsapp.py --mode notice
    python3 phase2_whatsapp.py --mode reminder

Modes:
    notice    → send the full renewal notice message + PDF attachment.
                Skips anyone already marked notice_sent=Yes.
    reminder  → send a short text-only reminder (NO attachment), since the
                customer already received the PDF during the notice run.
                Skips anyone already marked reminder_sent=Yes or "Paid"
                (Phase 1 marks a customer "Paid" automatically once they
                drop off the portal's renewal list).

Safe to re-run — already-sent customers are skipped based on the mode above.
Set DRY_RUN_WHATSAPP=True in config.py to test without actually sending.
"""

import os
import re
import time
import csv
import json
import shutil
import argparse
import subprocess
import pyautogui
import pyperclip
import urllib.parse
from typing import Optional, Tuple
from datetime import datetime
from pathlib import Path

import pandas as pd
from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout
from playwright._impl._errors import TargetClosedError

from config import (
    CHROME_USER_DATA_DIR, PROFILE_DIR,
    BASE_DIR, CSV_PATH, WHATSAPP_MESSAGE,
    HEADLESS, SLOW_MO_MS,
    DRY_RUN_WHATSAPP,
)


# ─────────────────────────────────────────────────────────────
# Custom exceptions
# ─────────────────────────────────────────────────────────────

class NoWhatsAppError(Exception):
    """Raised when a phone number is not registered on WhatsApp."""
    pass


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
        "(No: {policy_no}, Product: {product_type}) expired on {expiry_date} and is still pending renewal. "
        "Please renew at the earliest to stay covered. "
        "Reply here if you'd like help completing the payment."
    )

# Optional safety switch: redirect every send to your own number for testing.
try:
    from config import SAFE_TEST_MODE, TEST_NUMBER
except ImportError:
    SAFE_TEST_MODE = False
    TEST_NUMBER    = ""

CHROME_BINARY = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
DEBUG_PORT    = 9223   # different port from phase1 to avoid conflicts

# ── P1 FIX: Mode via --mode CLI arg OR RENEWAL_MODE env var ──────────────────
# CLI arg takes priority, so manual runs with --mode reminder work correctly.
# env var is used when launched by the backend (sets RENEWAL_MODE in subprocess env).
_parser = argparse.ArgumentParser(add_help=False)
_parser.add_argument("--mode", choices=["notice", "reminder"], default=None)
_args, _ = _parser.parse_known_args()
RENEWAL_MODE  = (_args.mode or os.environ.get("RENEWAL_MODE", "notice")).strip().lower()
IS_REMINDER   = (RENEWAL_MODE == "reminder")

# Backward-compat: old CSVs used "whatsapp_sent" instead of "notice_sent"
LEGACY_COLUMN_MAP = {"whatsapp_sent": "notice_sent"}
TRACKING_COLUMN = "reminder_sent" if IS_REMINDER else "notice_sent"


def log(msg: str):
    ts = datetime.now().strftime("%H:%M:%S")
    print(f"[{ts}] {msg}")




# ─────────────────────────────────────────────────────────────
# Main sender
# ─────────────────────────────────────────────────────────────

def run_whatsapp_sender():
    if not os.path.exists(CSV_PATH) or os.path.getsize(CSV_PATH) == 0:
        log(f"❌ {CSV_PATH} not found or empty.")
        log("   This usually means no customers were found for the selected "
            "date range in Phase 1 — nothing to send.")
        return

    try:
        df = pd.read_csv(CSV_PATH, dtype=str).fillna("")
    except pd.errors.EmptyDataError:
        log(f"❌ {CSV_PATH} has no data — nothing to send.")
        return

    if df.empty:
        log("✅ No customers in the CSV for this run — nothing to send.")
        return

    # Migrate legacy column name if present
    for old, new in LEGACY_COLUMN_MAP.items():
        if old in df.columns and new not in df.columns:
            df = df.rename(columns={old: new})

    # Ensure both tracking columns exist regardless of mode
    for col in ("notice_sent", "reminder_sent"):
        if col not in df.columns:
            df[col] = ""

    log(f"Mode: {RENEWAL_MODE}")

    if SAFE_TEST_MODE:
        log("")
        log("🟡" * 20)
        log("  SAFE_TEST_MODE IS ON")
        log(f"  Every message will be redirected to: {TEST_NUMBER}")
        log("  NO real customer will receive anything during this run.")
        log("  Turn this OFF in config.py before running for real customers.")
        log("🟡" * 20)
        log("")

    if IS_REMINDER:
        # Reminder mode: send to anyone not yet reminder_sent=Yes, and not
        # already marked "Paid" (Phase 1 sets this when a customer drops off
        # the portal's renewal list, meaning they've already paid).
        already_done = df["reminder_sent"].str.strip().str.lower().isin(["yes", "paid"])
        pending = df[~already_done]
        log(f"Reminders to send: {len(pending)}  "
            f"(skipping {len(df) - len(pending)} already reminded or already paid)")
    else:
        # Notice mode: send to anyone not yet notice_sent=Yes AND send_whatsapp=Yes.
        not_sent = df["notice_sent"].str.strip().str.lower() != "yes"
        # Respect send_whatsapp flag if the column exists (set by frontend review step)
        if "send_whatsapp" in df.columns:
            approved = df["send_whatsapp"].str.strip().str.lower().isin(["yes", ""])
            # Empty string also means approved (backward compat before column existed)
            pending = df[not_sent & approved]
            excluded_count = (df[not_sent & ~approved]).shape[0]
            log(f"Customers to notify: {len(pending)}  "
                f"(skipping {len(df) - len(pending)} already sent or excluded by reviewer)")
            if excluded_count:
                log(f"  ℹ️  {excluded_count} customer(s) excluded via review step (send_whatsapp=No)")
        else:
            pending = df[not_sent]
            log(f"Customers to notify: {len(pending)}  "
                f"(skipping {len(df) - len(pending)} already sent)")

    if pending.empty:
        log("✅ Nothing to send — everyone is up to date!")
        return

    if DRY_RUN_WHATSAPP:
        log("🔵 DRY RUN mode — messages will NOT actually be sent.")

    # ── P4 FIX: logs/ subfolder, enriched headers ────────────────────────────
    logs_dir = os.path.join(BASE_DIR, "logs")
    os.makedirs(logs_dir, exist_ok=True)
    log_filename = f"run_{datetime.now().strftime('%Y-%m-%d_%H%M')}.csv"
    log_path     = os.path.join(logs_dir, log_filename)
    LOG_HEADERS  = [
        "Timestamp", "Name", "Policy No", "Mobile",
        "Expiry Date", "Premium", "Mode",
        "Message Sent", "PDF Sent", "Status", "Reason",
    ]
    with open(log_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=LOG_HEADERS)
        writer.writeheader()
    log(f"📄 Log file: logs/{log_filename}")

    # ── P4 FIX: granular counters ─────────────────────────────────────────────
    total_to_send    = len(pending)
    sent_full_count  = 0   # SENT_FULL:       message + PDF both confirmed (notice)
    sent_msg_count   = 0   # SENT_MSG_ONLY:   text-only reminder confirmed
    pdf_failed_count = 0   # PDF_FAILED:      message sent, PDF attachment failed
    not_on_wa_count  = 0   # NOT_ON_WHATSAPP: number not registered
    failed_count     = 0   # FAILED:          nothing sent
    skipped_count    = 0   # SKIPPED:         no mobile / invalid / excluded

    # Build (or reuse) the temp Chrome profile copied from dad's profile.
    # Profile 1 (redacted@example.com) is already logged into WhatsApp Web,
    # so no QR code scan is required.
    try:
        TEMP_DIR = _build_wa_profile()
    except Exception as e:
        log(f"❌ Could not build WhatsApp Chrome profile: {e}")
        return

    # Kill any existing Chrome on the debug port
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
    # Bug 2 fix: 8s startup sleep — freshly copied Chrome profile
    # needs more time before CDP and WhatsApp Web are ready.
    time.sleep(8)

    try:
        _run_sender_session(chrome_proc, df, pending, log_path, LOG_HEADERS, total_to_send)
    except Exception as e:
        log(f"❌ Fatal error: {e}")
        import traceback; traceback.print_exc()
    finally:
        try:
            chrome_proc.terminate()
        except Exception:
            pass


def save_csv_safe(df: pd.DataFrame, path: str):
    """Write CSV atomically — prevents corruption if crash during write."""
    tmp_path = path + ".tmp"
    df.to_csv(tmp_path, index=False)
    os.replace(tmp_path, path)


# ── P4 FIX: updated signature — message_sent/pdf_sent replace pdf_path ───────
def _append_log_row(log_path: str, log_headers: list, customer: dict,
                    status: str, reason: str,
                    message_sent: bool, pdf_sent: bool):
    """Append one row to the incremental send log CSV."""
    row = {
        "Timestamp":    datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "Name":         customer.get("name", ""),
        "Policy No":    customer.get("policy_no", ""),
        "Mobile":       customer.get("mobile", ""),
        "Expiry Date":  customer.get("expiry_date", ""),
        "Premium":      customer.get("premium", ""),
        "Mode":         RENEWAL_MODE,
        "Message Sent": "Yes" if message_sent else "No",
        # PDF Sent = N/A in reminder mode (PDF was never expected)
        "PDF Sent":     "Yes" if pdf_sent else ("N/A" if IS_REMINDER else "No"),
        "Status":       status,
        "Reason":       reason,
    }
    with open(log_path, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=log_headers)
        writer.writerow(row)


def _run_sender_session(chrome_proc, df: pd.DataFrame, pending: pd.DataFrame,
                        log_path: str, log_headers: list, total_to_send: int):
    with sync_playwright() as p:
        # Connect via CDP
        cdp_url = f"http://127.0.0.1:{DEBUG_PORT}"
        browser = None
        for attempt in range(1, 16):
            try:
                log(f"Connecting Playwright to Chrome ({attempt}/15)…")
                browser = p.chromium.connect_over_cdp(cdp_url)
                log("✅ Connected!")
                break
            except Exception as e:
                if attempt == 15:
                    log(f"❌ Could not connect after 15 attempts: {e}")
                    return
                time.sleep(2)

        if browser.contexts:
            ctx = browser.contexts[0]
        else:
            ctx = browser.new_context()

        if ctx.pages:
            page = ctx.pages[0]
        else:
            page = ctx.new_page()

        # ── Open WhatsApp Web ────────────────────────────────────
        log("Opening WhatsApp Web…")
        page.goto("https://web.whatsapp.com", wait_until="domcontentloaded", timeout=60_000)
        # Bug 2 fix: 8s sleep after goto — WhatsApp SPA fires 15-20
        # network requests after DOMContentLoaded; we must let them settle.
        time.sleep(8)

        # Handle QR code (not logged in)
        if _whatsapp_needs_login(page):
            log("")
            log("=" * 60)
            log("  ACTION REQUIRED — WhatsApp not logged in.")
            log("  Please scan the QR code in the Chrome window.")
            log("=" * 60)
            log("Waiting up to 3 minutes…")
            try:
                page.wait_for_selector(
                    "div[aria-label='Chat list'], "
                    "#pane-side, "
                    "div[data-tab='6']",
                    timeout=180_000
                )
                log("✅ WhatsApp logged in!")
            except PWTimeout:
                log("❌ Timed out. Please scan QR and re-run.")
                return

        # ── Retry loop for #pane-side ─────────────────────────────
        # WhatsApp Web takes 70-90s on a cold Chrome launch with a freshly
        # copied profile. Try up to 3 times (90s each), reloading between.
        WA_READY_SEL = (
            "#pane-side, "
            "div[aria-label='Chat list'], "
            "[data-testid='default-user']"
        )
        wa_ready = False
        for attempt in range(1, 4):
            try:
                log(f"Waiting for WhatsApp interface (attempt {attempt}/3, up to 90s)…")
                page.wait_for_selector(WA_READY_SEL, timeout=90_000)
                wa_ready = True
                break
            except PWTimeout:
                if attempt < 3:
                    log(f"⚠️  WhatsApp not ready after 90s (attempt {attempt}/3) — reloading…")
                    try:
                        page.reload(wait_until="domcontentloaded", timeout=30_000)
                    except Exception:
                        pass
                    time.sleep(8)
                else:
                    log("❌ WhatsApp interface did not load after 3 attempts (4.5 minutes total).")
                    log("   Make sure WhatsApp Web is logged in and Chrome is not blocked.")
                    return

        log("✅ WhatsApp Web ready.")

        # ── P4 FIX: granular counters (session-level) ─────────────
        sent_full_count  = 0
        sent_msg_count   = 0
        pdf_failed_count = 0
        not_on_wa_count  = 0
        failed_count     = 0
        skipped_count    = 0

        # ── Send to each pending customer ─────────────────────────
        for i, (idx, row) in enumerate(pending.iterrows()):
            current_num  = i + 1

            # ── Stop check: honours /api/stop from the backend ─────────────
            # Checked BEFORE processing each customer so we never stop mid-send.
            stop_flag_path = os.path.join(BASE_DIR, ".stop_requested")
            if os.path.exists(stop_flag_path):
                os.remove(stop_flag_path)
                completed = sent_full_count + sent_msg_count + pdf_failed_count + not_on_wa_count + failed_count + skipped_count
                log(f"\n⛔ Stop requested — finishing after current customer")
                log(f"   Completed {completed} of {total_to_send} customers")
                break

            name         = row["name"]

            policy_no    = row["policy_no"]
            expiry_date  = row["expiry_date"]
            mobile       = row["mobile"].strip()
            pdf_path     = row.get("pdf_path", "").strip()
            premium      = row.get("premium", "").strip()
            # L-2 fix: fallback so message never shows a blank Product field
            product_type = row.get("product_type", "").strip() or "Star Health Insurance"

            # ── P4 FIX: track message_sent and pdf_sent separately ─
            status       = "FAILED"
            reason       = ""
            message_sent = False
            pdf_sent     = False

            try:
                start = time.time()

                log(f"\n→ [{current_num}/{total_to_send}] {name} ({mobile}) — Policy {policy_no}")

                if not mobile:
                    log(f"  ⚠️  No mobile number — skipping.")
                    status = "SKIPPED"
                    reason = "No mobile number"
                    _append_log_row(log_path, log_headers, dict(row), status, reason,
                                    message_sent, pdf_sent)
                    skipped_count += 1
                    continue

                clean_mobile = re.sub(r'\D', '', mobile)

                # H-4 fix: strip leading 0 (e.g. 09916315565 → 9876543210)
                if len(clean_mobile) == 11 and clean_mobile.startswith("0"):
                    clean_mobile = clean_mobile[1:]
                    log(f"  ℹ️  Stripped leading 0 → {clean_mobile}")

                if len(clean_mobile) not in (10, 12):
                    log(f"  ⚠️  Mobile '{mobile}' looks invalid (length {len(clean_mobile)}) — skipping.")
                    status = "SKIPPED"
                    reason = f"Invalid mobile number (len={len(clean_mobile)})"
                    _append_log_row(log_path, log_headers, dict(row), status, reason,
                                    message_sent, pdf_sent)
                    skipped_count += 1
                    continue

                if SAFE_TEST_MODE:
                    log(f"  🟡 [SAFE TEST] Redirecting {clean_mobile} → {TEST_NUMBER}")
                    clean_mobile = TEST_NUMBER

                if IS_REMINDER:
                    # ── P1 FIX: reminder = text only, never looks for PDF ──
                    message = REMINDER_MESSAGE.format(
                        name=name,
                        policy_no=policy_no,
                        expiry_date=expiry_date,
                        premium=premium,
                        product_type=product_type,
                    )
                    msg_ok, pdf_ok = _send_whatsapp_message(
                        page,
                        mobile=clean_mobile,
                        message=message,
                        pdf_path=None,   # NEVER pass a pdf_path in reminder mode
                    )
                else:
                    # Full notice: message + PDF attachment required.
                    has_pdf = pdf_path and os.path.exists(pdf_path)
                    if not has_pdf:
                        log(f"  ⚠️  PDF not found at '{pdf_path}' — skipping.")
                        status = "SKIPPED"
                        reason = "PDF not found"
                        _append_log_row(log_path, log_headers, dict(row), status, reason,
                                        message_sent, pdf_sent)
                        skipped_count += 1
                        continue

                    message = WHATSAPP_MESSAGE.format(
                        name=name,
                        policy_no=policy_no,
                        expiry_date=expiry_date,
                        premium=premium,
                        product_type=product_type,
                    )
                    msg_ok, pdf_ok = _send_whatsapp_message(
                        page,
                        mobile=clean_mobile,
                        message=message,
                        pdf_path=pdf_path,
                    )

                # ── P4 FIX: set granular status based on (msg_ok, pdf_ok) ──
                message_sent = msg_ok
                pdf_sent     = bool(pdf_ok)  # None → False for reminders

                if IS_REMINDER:
                    if msg_ok:
                        df.loc[idx, TRACKING_COLUMN] = "Yes"
                        save_csv_safe(df, CSV_PATH)
                        status = "SENT_MSG_ONLY"
                        sent_msg_count += 1
                        log(f"  ✅ Reminder sent to {name}")
                    else:
                        status = "FAILED"
                        reason = "Message send failed"
                        failed_count += 1
                        log(f"  ❌ Failed to send reminder to {name}")
                else:
                    if msg_ok and pdf_ok:
                        df.loc[idx, TRACKING_COLUMN] = "Yes"
                        save_csv_safe(df, CSV_PATH)
                        status = "SENT_FULL"
                        sent_full_count += 1
                        log(f"  ✅ Notice + PDF sent to {name}")
                    elif msg_ok and not pdf_ok:
                        # Message sent but PDF failed.
                        # Do NOT mark as sent — customer needs the PDF on retry.
                        status = "PDF_FAILED"
                        reason = "Message sent but PDF attachment failed"
                        pdf_failed_count += 1
                        log(f"  ⚠️  Message sent to {name} but PDF failed — retry on next run")
                    else:
                        status = "FAILED"
                        reason = "Message send failed"
                        failed_count += 1
                        log(f"  ❌ Failed to send to {name}")

                elapsed   = time.time() - start
                remaining = total_to_send - current_num
                log(f"  ⏱ {name} done in {elapsed:.1f}s  |  {remaining} left — ETA {remaining * elapsed:.0f}s")

            except NoWhatsAppError:
                # ── P3 FIX: dedicated NOT_ON_WHATSAPP status ──────────
                status = "NOT_ON_WHATSAPP"
                reason = "Number not registered on WhatsApp"
                not_on_wa_count += 1
                log(f"  ⚠️  {name}: Not on WhatsApp — skipping.")

            except TargetClosedError as e:
                status = "FAILED"
                reason = f"Browser target closed: {e}"
                failed_count += 1
                log(f"  ⚠️  Browser target closed for {name}: {e}")

            except Exception as e:
                status = "FAILED"
                reason = str(e)
                failed_count += 1
                log(f"  ❌ Unexpected error for {name}: {e}")

            finally:
                # Always log, always continue — never break the loop
                _append_log_row(log_path, log_headers, dict(row),
                                status, reason, message_sent, pdf_sent)
                log(f"  [{current_num}/{total_to_send}] {name} — {status}")
                time.sleep(3)

        browser.close()

    # ── P4 FIX: detailed run summary ──────────────────────────────────────────
    run_ts = datetime.now().strftime("%Y-%m-%d %H:%M")
    log("")
    log("══════════════════════════════════════════════")
    log(f"  RUN SUMMARY — {run_ts}  [{RENEWAL_MODE.upper()}]")
    log("══════════════════════════════════════════════")
    log(f"  Total customers:     {total_to_send}")
    if IS_REMINDER:
        log(f"  ✅ Message only:     {sent_msg_count}")
    else:
        log(f"  ✅ Fully sent:       {sent_full_count}  (message + PDF)")
        log(f"  ⚠️  PDF failed:       {pdf_failed_count}  (message sent, PDF retry needed)")
    log(f"  ❌ Not on WhatsApp:  {not_on_wa_count}")
    log(f"  ❌ Failed:           {failed_count}")
    log(f"  ⏭  Skipped:          {skipped_count}  (no number / invalid / excluded)")
    log("══════════════════════════════════════════════")
    log(f"  Log saved: logs/{os.path.basename(log_path)}")
    log("══════════════════════════════════════════════")


def _whatsapp_needs_login(page) -> bool:
    """Return True if WhatsApp Web is showing the QR code screen."""
    try:
        return page.is_visible(
            "canvas[aria-label*='Scan'], "
            "div[data-testid='qrcode'], "
            "div[aria-label*='QR']",
            timeout=5_000
        )
    except Exception:
        return False


# ─────────────────────────────────────────────────────────────
# WhatsApp send logic
# ─────────────────────────────────────────────────────────────

def _attach_pdf_inner(page, pdf_path: str) -> bool:
    """
    Single attempt at attaching and sending a PDF.
    Raises Exception on any failure so the retry wrapper can catch it.
    """
    # Verify PDF bytes before doing anything
    with open(pdf_path, "rb") as f:
        header = f.read(4)
    if header != b"%PDF":
        raise Exception(f"CORRUPT PDF (not a real PDF file): {pdf_path}")

    abs_path = os.path.abspath(pdf_path)
    log(f"Attaching: {abs_path}")

    # Step 1: Click the Attach button.
    # NOTE: do NOT press Escape here — we are still inside an open chat after
    # sending the text message. Escape would close the chat and make this button
    # disappear from the DOM. Escape cleanup runs BEFORE each customer starts
    # (in _send_whatsapp_message) and BETWEEN attach retries (in _attach_pdf).
    #
    # Use force=True because WhatsApp occasionally renders a transparent overlay
    # div that intercepts pointer events even when the button is resolved.
    #
    # Also wait 1.5s first — WhatsApp has a brief settling period after the text
    # message is sent during which the Attach button may be momentarily inactive.
    time.sleep(1.5)
    page.locator("button[aria-label='Attach']").click(force=True, timeout=15000)

    # Step 2: Click Document option to open Mac file picker
    try:
        page.wait_for_selector("text=Document", timeout=5000)
        page.get_by_text("Document", exact=True).click(timeout=5000)
    except Exception:
        page.locator("span[data-testid='attach-document']").click(timeout=5000)

    # MUST sleep — Mac native file picker animates in slowly.
    # Playwright cannot detect OS-level native dialogs.
    time.sleep(0.3)

    # Step 3: Navigate Mac file picker to exact PDF path
    # (PyAutoGUI file-picker flow — the ONLY working method, do not change)
    page.bring_to_front()
    time.sleep(0.3)
    pyperclip.copy(abs_path)

    pyautogui.hotkey("command", "shift", "g")  # Open "Go to Folder"
    time.sleep(1.5)                             # Wait for Go-To dialog

    pyautogui.hotkey("command", "a")            # Select all text in dialog
    time.sleep(0.3)
    pyautogui.hotkey("command", "v")            # Paste full file path
    time.sleep(0.5)

    pyautogui.press("return")                   # Navigate to folder
    time.sleep(1.5)                             # Wait for file list

    pyautogui.press("return")                   # Select the file
    time.sleep(5.0)                             # Adobe Acrobat preview takes longer

    # Step 4: Wait for attachment preview to fully render
    preview_indicators = [
        "div[data-testid='media-upload-preview']",
        "div[data-testid='document-thumb']",
        "div[class*='document-thumb']",
        "span[title*='.pdf']",
    ]
    preview_loaded = False
    for _ in range(20):  # poll up to 10 seconds
        for sel in preview_indicators:
            try:
                if page.locator(sel).count() > 0:
                    preview_loaded = True
                    print(f"  ✅ Preview confirmed with: {sel}")
                    break
            except Exception:
                continue
        if preview_loaded:
            break
        time.sleep(0.5)

    if not preview_loaded:
        raise Exception("PDF preview never loaded — file selection failed silently")

    # ── P2 FIX: Force Chrome to OS-level focus before send attempt ────────────
    # page.bring_to_front() only brings the Chrome tab to front inside Chrome.
    # After the Mac file picker closes, the Finder process still holds keyboard
    # focus at the OS level. osascript guarantees Chrome gets the keyboard.
    subprocess.run(
        ["osascript", "-e", 'tell application "Google Chrome" to activate'],
        capture_output=True
    )
    time.sleep(1.0)  # OS window manager needs ~1s to commit focus

    # Try Playwright send-button selectors first (more reliable when visible)
    send_clicked = False
    for selector in [
        "button[aria-label='Send']",
        "div[aria-label='Send']",
        "span[data-icon='send']",
        "[data-testid='send']",
        "button[data-testid='compose-btn-send']",
    ]:
        try:
            btn = page.locator(selector).last
            if btn.is_visible(timeout=2000):
                btn.click(force=True)
                log(f"  ✅ Send clicked via Playwright: {selector}")
                send_clicked = True
                break
        except Exception:
            continue

    if not send_clicked:
        # Fallback: osascript again + pyautogui Enter
        subprocess.run(
            ["osascript", "-e", 'tell application "Google Chrome" to activate'],
            capture_output=True
        )
        time.sleep(0.5)
        pyautogui.press("enter")
        log("  ✅ Send via pyautogui Enter fallback")

    time.sleep(3.0)

    # Verify send: preview disappears OR a document bubble appears in chat
    try:
        page.wait_for_selector(
            "div[data-testid='media-upload-preview']",
            state="hidden",
            timeout=8000
        )
        print("  ✅ Preview dismissed — document sent successfully")
    except Exception:
        try:
            page.wait_for_selector(
                "div[data-testid='document-thumb'], "
                "span[data-testid='msg-dblcheck'], "
                "span[data-testid='msg-check']",
                timeout=8000
            )
            print("  ✅ Document bubble appeared in chat — confirmed sent")
        except Exception:
            raise Exception("Send not confirmed — preview still visible or no doc bubble")

    time.sleep(0.5)
    return True



def _attach_pdf(page, pdf_path: str) -> bool:
    """
    Outer retry wrapper for _attach_pdf_inner().
    Tries up to 3 times (1 original + 2 retries) before giving up.
    After ALL retries fail, presses Escape to clean up any leftover
    attachment panel so the next customer starts in a clean state.
    """
    for attempt in range(3):
        try:
            result = _attach_pdf_inner(page, pdf_path)
            if result:
                return True
        except Exception as e:
            if attempt < 2:
                log(f"  ⚠️  Attach attempt {attempt + 1} failed: {e}. Retrying...")
                # Escape out any open dialog before retrying
                try:
                    page.keyboard.press("Escape")
                    time.sleep(0.5)
                    page.keyboard.press("Escape")
                    time.sleep(0.5)
                except Exception:
                    pass
                time.sleep(2)
            else:
                log(f"  ❌ All attach attempts failed: {e}")
                # Final cleanup — escape attachment panel so next customer is clean
                try:
                    page.keyboard.press("Escape")
                    time.sleep(0.4)
                    page.keyboard.press("Escape")
                    time.sleep(0.4)
                except Exception:
                    pass
                return False
    return False


# ── P1 + P3 FIX: returns (msg_ok, pdf_ok) tuple; verifies number before send ─
def _send_whatsapp_message(page, mobile: str, message: str,
                            pdf_path: Optional[str]) -> Tuple[bool, Optional[bool]]:
    """
    Open a chat, send the text, and (if pdf_path given) attach the PDF.

    Returns (message_sent, pdf_sent):
      (True,  None)  → reminder success: text sent, no PDF expected
      (True,  True)  → notice success: text + PDF both sent
      (True,  False) → notice partial: text sent, PDF attachment failed
      (False, False) → nothing sent at all
    """
    try:
        phone = mobile.replace(" ", "").replace("-", "").replace("+", "")
        if len(phone) == 10:
            phone = "91" + phone

        log(f"  Searching for: +{phone}")

        if DRY_RUN_WHATSAPP:
            log(f"  [DRY RUN] Would send to +{phone}")
            if pdf_path:
                log(f"  [DRY RUN] Would attach: {pdf_path}")
            return (True, None) if not pdf_path else (True, True)

        # Pre-flight cleanup: dismiss any lingering attachment panel or file
        # picker from a previous customer — it would intercept all clicks.
        try:
            page.keyboard.press("Escape")
            time.sleep(0.3)
            page.keyboard.press("Escape")
            time.sleep(0.3)
        except Exception:
            pass

        # Click search button
        page.locator("[data-testid='chat-list-search'],button[aria-label='New chat']").first.click()
        time.sleep(0.3)

        # Type the full international number
        page.keyboard.type(phone)

        # ── P3 FIX: 2s wait (was 1s) — WhatsApp search results are async ─────
        time.sleep(2.0)

        # ── P3 FIX: "not on WhatsApp" banner is the most reliable signal ──────
        not_on_wa = page.locator("text=not on WhatsApp").count()
        if not_on_wa > 0:
            try:
                page.keyboard.press("Escape")
                time.sleep(0.5)
            except Exception:
                pass
            raise NoWhatsAppError(f"Number +{phone} shows 'not on WhatsApp' banner")

        # ── P3 FIX: collect results and verify before clicking ────────────────
        results = page.locator("[data-testid='cell-frame-container']").all()
        if len(results) == 0:
            try:
                page.keyboard.press("Escape")
                time.sleep(0.5)
            except Exception:
                pass
            raise NoWhatsAppError(f"No search results for +{phone} — not on WhatsApp")

        # ── P3 FIX: verify last-4 digits appear in result text ───────────────
        # This prevents clicking a stale/wrong result and sending to wrong person.
        # EXCEPTION: when SAFE_TEST_MODE is ON, the number has already been
        # redirected to TEST_NUMBER which is saved as a contact name in WhatsApp
        # (e.g. "YASHWANTH") — the raw digits won't appear in the result text.
        # We trust the TEST_NUMBER result unconditionally; all real customer
        # numbers (SAFE_TEST_MODE=False) still go through the full check.
        last4        = phone[-4:]
        first_result = results[0]
        is_test_redirect = SAFE_TEST_MODE and phone == re.sub(r'\D', '', TEST_NUMBER)

        if not is_test_redirect:
            try:
                result_text = first_result.inner_text(timeout=2000)
            except Exception:
                result_text = ""

            if last4 not in result_text:
                log(f"  ⚠️  Result '{result_text[:80]}' does not contain '{last4}' — number mismatch, SKIPPING")
                try:
                    page.keyboard.press("Escape")
                    time.sleep(0.5)
                except Exception:
                    pass
                raise NoWhatsAppError(
                    f"Search result mismatch for +{phone} — "
                    f"last4='{last4}' not found in: {result_text[:80]}"
                )
        else:
            log(f"  🟡 [SAFE TEST] Skipping last-4 verification for TEST_NUMBER")

        # Safe to click — number is verified
        first_result.click(timeout=5000)
        log(f"  ✅ Verified +{phone} (last4={last4}) — chat opened")
        # ── END P3 FIX ───────────────────────────────────────────────────────

        # Wait for message input; fall back to direct URL if it doesn't appear
        try:
            page.wait_for_selector(
                "div[contenteditable='true'][data-tab='10']",
                timeout=10_000
            )
        except Exception:
            log(f"  ⚠️  Chat didn't open after search click — falling back to direct URL.")
            try:
                page.keyboard.press("Escape")
                time.sleep(0.5)
            except Exception:
                pass

            chat_url = f"https://web.whatsapp.com/send?phone={phone}"
            page.goto(chat_url, wait_until="domcontentloaded")
            try:
                page.wait_for_selector(
                    "div[contenteditable='true'][data-tab='10'], div[data-animate-modal-popup='true']",
                    timeout=20_000
                )
            except Exception:
                log("  ⚠️  Timed out waiting for chat to load via URL.")
                return (False, False)

            if page.is_visible("text='Phone number shared via url is invalid.'"):
                log(f"  ⚠️  Invalid number +{phone} — WhatsApp rejected it.")
                try:
                    page.locator("button:has-text('OK')").click(timeout=2000)
                except Exception:
                    page.keyboard.press("Escape")
                return (False, False)

            time.sleep(2)

        # Click message input — force=True bypasses any transparent overlay
        page.locator("div[contenteditable='true'][data-tab='10']").first.click(force=True)
        time.sleep(0.3)

        # Insert text natively via Playwright (handles emojis, no clipboard needed)
        page.keyboard.insert_text(message)
        time.sleep(0.1)

        # C-2 fix: verify message actually appeared before pressing Enter
        try:
            input_content = page.locator(
                "div[contenteditable='true'][data-tab='10']"
            ).first.inner_text(timeout=3_000)
            if not input_content.strip():
                log("  ❌ Message input is empty after insert — focus issue. Skipping.")
                return (False, False)
            log(f"  ✅ Message ready ({len(input_content)} chars)")
        except Exception as e:
            log(f"  ⚠️  Could not verify paste ({e}) — proceeding cautiously")

        page.keyboard.press("Enter")

        # C-2 fix: confirm message was accepted (input box clears after Enter)
        try:
            page.wait_for_function(
                "(document.querySelector(\"div[contenteditable='true'][data-tab='10']\") || {}).innerText?.trim() === ''",
                timeout=5_000
            )
            log("  ✅ Message accepted by WhatsApp (input cleared)")
        except Exception:
            log("  ⚠️  Input did not clear after Enter — message may not have sent")

        time.sleep(1.0)

        # ── P1 FIX: reminder = text sent, done — no PDF expected ─────────────
        if not pdf_path:
            return (True, None)

        # Notice mode: attach the PDF
        pdf_ok = _attach_pdf(page, pdf_path)
        if not pdf_ok:
            log("  ❌ PDF attachment failed — message was sent but WITHOUT the PDF.")
            return (True, False)

        log("  ✅ PDF attached and sent.")
        return (True, True)

    except NoWhatsAppError:
        raise  # re-raise so _run_sender_session catches it as NOT_ON_WHATSAPP

    except Exception as e:
        log(f"  Error during WhatsApp send: {e}")
        return (False, False)


# ─────────────────────────────────────────────────────────────

if __name__ == "__main__":
    run_whatsapp_sender()