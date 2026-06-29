"""
phase2_whatsapp.py
──────────────────
Reads renewals.csv produced by phase1_scraper.py,
opens WhatsApp Web in your existing Chrome profile,
and sends each customer their renewal notice PDF.

Run:
    python3 phase2_whatsapp.py

Modes (set via RENEWAL_MODE env var, defaults to "notice"):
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
import subprocess
import pyautogui
import pyperclip
import urllib.parse
from typing import Optional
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
# Defaults to OFF (False) if not defined in config.py, so existing setups
# behave exactly as before unless this is explicitly added.
try:
    from config import SAFE_TEST_MODE, TEST_NUMBER
except ImportError:
    SAFE_TEST_MODE = False
    TEST_NUMBER    = ""

CHROME_BINARY = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
DEBUG_PORT    = 9223   # different port from phase1 to avoid conflicts

# ── Mode: "notice" (PDF + message) or "reminder" (text only, no attachment) ───
RENEWAL_MODE  = os.environ.get("RENEWAL_MODE", "notice").strip().lower()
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

    # ── Set up incremental CSV log ────────────────────────────────────────────
    log_filename = f"renewal_log_{datetime.now().strftime('%Y-%m-%d_%H%M%S')}.csv"
    log_path = os.path.join(BASE_DIR, log_filename)
    LOG_HEADERS = [
        "Customer Name", "Phone Number", "Policy No",
        "Renewal Document", "Status", "Reason", "Timestamp"
    ]
    with open(log_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=LOG_HEADERS)
        writer.writeheader()
    log(f"📄 Log file created: {log_filename}")

    # Counters for final summary
    total_to_send = len(pending)
    sent_count    = 0
    skipped_count = 0
    failed_count  = 0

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
    # Bug 2 fix: 8s startup sleep (was 3s) — freshly copied Chrome profile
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


def _append_log_row(log_path: str, log_headers: list, customer: dict, status: str, reason: str, pdf_path: str):
    """Append one row to the incremental send log CSV."""
    row = {
        "Customer Name": customer.get("name", ""),
        "Phone Number":  customer.get("mobile", ""),
        "Policy No":     customer.get("policy_no", ""),
        "Renewal Document": os.path.basename(pdf_path) if pdf_path else "N/A",
        "Status":    status,   # "SENT" | "SKIPPED" | "FAILED"
        "Reason":    reason,   # "" | "Not on WhatsApp" | error message
        "Timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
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
        # Bug 2 fix: 8s sleep after goto (was 3s) — WhatsApp SPA fires 15-20
        # network requests after DOMContentLoaded; we must let them settle
        # before checking the QR code state or waiting for #pane-side.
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

        # ── Bug 2 fix: retry loop for #pane-side ─────────────────
        # WhatsApp Web takes 70-90s on a cold Chrome launch with a freshly
        # copied profile. The old hard 60s timeout always failed on first run.
        # Now we try up to 3 times (90s each), reloading the page between
        # attempts, before giving up.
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
                    time.sleep(8)  # let the SPA re-bootstrap after reload
                else:
                    log("❌ WhatsApp interface did not load after 3 attempts (4.5 minutes total).")
                    log("   Make sure WhatsApp Web is logged in and Chrome is not blocked.")
                    return

        log("✅ WhatsApp Web ready.")

        # Counters (local; also accumulate in caller via run_whatsapp_sender)
        sent_count    = 0
        skipped_count = 0
        failed_count  = 0

        # ── Send to each pending customer ─────────────────────────
        for i, (idx, row) in enumerate(pending.iterrows()):
            current_num = i + 1
            name        = row["name"]
            policy_no   = row["policy_no"]
            expiry_date = row["expiry_date"]
            mobile      = row["mobile"].strip()
            pdf_path    = row.get("pdf_path", "").strip()
            premium     = row.get("premium", "").strip()
            # L-2 fix: fallback so message never shows a blank Product field
            product_type= row.get("product_type", "").strip() or "Star Health Insurance"

            status = "FAILED"
            reason = ""

            try:
                start = time.time()

                log(f"\n→ [{current_num}/{total_to_send}] {name} ({mobile}) — Policy {policy_no}")

                if not mobile:
                    log(f"  ⚠️  No mobile number — skipping.")
                    status = "SKIPPED"
                    reason = "No mobile number"
                    _append_log_row(log_path, log_headers, dict(row), status, reason, pdf_path)
                    skipped_count += 1
                    continue

                clean_mobile = re.sub(r'\D', '', mobile)

                # H-4 fix: some portals store numbers with a leading 0 (e.g. 09916315565)
                # Strip it to get the standard 10-digit format before country-code check.
                if len(clean_mobile) == 11 and clean_mobile.startswith("0"):
                    clean_mobile = clean_mobile[1:]
                    log(f"  ℹ️  Stripped leading 0 → {clean_mobile}")

                if len(clean_mobile) not in (10, 12):
                    log(f"  ⚠️  Mobile '{mobile}' looks invalid (length {len(clean_mobile)}) — skipping.")
                    status = "SKIPPED"
                    reason = f"Invalid mobile number (len={len(clean_mobile)})"
                    _append_log_row(log_path, log_headers, dict(row), status, reason, pdf_path)
                    skipped_count += 1
                    continue

                if SAFE_TEST_MODE:
                    log(f"  🟡 [SAFE TEST] Redirecting {clean_mobile} → {TEST_NUMBER}")
                    clean_mobile = TEST_NUMBER

                if IS_REMINDER:
                    # Text-only reminder, no PDF attachment.
                    message = REMINDER_MESSAGE.format(
                        name=name,
                        policy_no=policy_no,
                        expiry_date=expiry_date,
                        premium=premium,
                        product_type=product_type,
                    )
                    success = _send_whatsapp_message(
                        page,
                        mobile=clean_mobile,
                        message=message,
                        pdf_path=None,
                    )
                else:
                    # Full notice: message + PDF attachment required.
                    has_pdf = pdf_path and os.path.exists(pdf_path)
                    if not has_pdf:
                        log(f"  ⚠️  PDF not found at {pdf_path} — skipping.")
                        status = "SKIPPED"
                        reason = "PDF not found"
                        _append_log_row(log_path, log_headers, dict(row), status, reason, pdf_path)
                        skipped_count += 1
                        continue

                    message = WHATSAPP_MESSAGE.format(
                        name=name,
                        policy_no=policy_no,
                        expiry_date=expiry_date,
                        premium=premium,
                        product_type=product_type,
                    )
                    success = _send_whatsapp_message(
                        page,
                        mobile=clean_mobile,
                        message=message,
                        pdf_path=pdf_path,
                    )

                if success:
                    df.loc[idx, TRACKING_COLUMN] = "Yes"
                    df.to_csv(CSV_PATH, index=False)
                    status = "SENT"
                    reason = ""
                    sent_count += 1
                    log(f"  ✅ Sent to {name}")
                else:
                    status = "FAILED"
                    reason = "Send returned False"
                    failed_count += 1
                    log(f"  ❌ Failed to send to {name}")

                elapsed = time.time() - start
                log(f"  ⏱ {name} done in {elapsed:.1f}s")

                remaining = total_to_send - current_num
                eta = remaining * elapsed
                log(f"  📊 {remaining} left — ETA {eta:.0f}s")

            except NoWhatsAppError as e:
                status = "SKIPPED"
                reason = "Not on WhatsApp"
                skipped_count += 1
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
                _append_log_row(log_path, log_headers, dict(row), status, reason,
                                pdf_path if 'pdf_path' in dir() else "")
                print(f"  Processing {current_num}/{total_to_send}: {name} ({mobile}) — {status}")
                time.sleep(3)

        browser.close()

    log(f"\n✅ Phase 2 complete! ({RENEWAL_MODE} mode)")
    log(f"   Total sent: {sent_count} / {total_to_send}")

    # ── Final summary ─────────────────────────────────────────────────────────
    log("")
    log("=" * 60)
    log("  WHATSAPP SENDING COMPLETE — SUMMARY")
    log("=" * 60)
    log(f"  Total selected   : {total_to_send}")
    log(f"  ✅ Sent          : {sent_count}")
    log(f"  ⚠️  Skipped       : {skipped_count}  (no number / not on WhatsApp / no PDF)")
    log(f"  ❌ Failed        : {failed_count}")
    log(f"  📄 Log saved to  : {log_path}")
    log("=" * 60)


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

    # Step 3: Click Document option to open Mac file picker
    try:
        page.get_by_text("Document", exact=True).click(timeout=5000)
    except Exception:
        page.locator("span[data-testid='attach-document']").click(timeout=5000)

    # Step 4: MUST sleep — Mac native file picker animates in slowly.
    # Playwright cannot detect OS-level native dialogs.
    time.sleep(2.5)

    # Step 5: Navigate Mac file picker to exact PDF path
    page.bring_to_front()
    time.sleep(0.5)
    pyperclip.copy(abs_path)

    pyautogui.hotkey("command", "shift", "g")  # Open "Go to Folder"
    time.sleep(1.5)                             # Wait for Go-To dialog

    pyautogui.hotkey("command", "a")           # Select all text in dialog
    time.sleep(0.3)
    pyautogui.hotkey("command", "v")           # Paste full file path
    time.sleep(0.5)

    pyautogui.press("return")                  # Navigate to folder
    time.sleep(1.5)                            # Wait for file list

    pyautogui.press("return")                  # Select the file
    time.sleep(5.0)                            # ← INCREASE to 5.0 seconds
                                               # Adobe Acrobat preview takes longer

    # Step 4: Wait for attachment preview to fully render
    time.sleep(4.0)

    # Verify preview actually loaded by checking for the PDF preview overlay
    # If WhatsApp is still on chat screen, the preview failed
    preview_indicators = [
        "div[data-testid='media-upload-preview']",
        "div[data-testid='document-thumb']", 
        "div[class*='document-thumb']",
        "span[title*='.pdf']",
    ]
    preview_loaded = False
    for selector in preview_indicators:
        try:
            if page.locator(selector).count() > 0:
                preview_loaded = True
                print(f"  ✅ Preview confirmed with: {selector}")
                break
        except:
            continue

    if not preview_loaded:
        raise Exception("PDF preview never loaded — file selection failed silently")

    # Step 4b: Bring Chrome fully to front and give OS time to focus it
    page.bring_to_front()
    time.sleep(1.5)

    # Step 4c: Use pyautogui to press Enter — WhatsApp send = Enter key
    # When attachment preview is open, Enter key sends the document
    # This bypasses all Playwright selector issues entirely
    print("  🖱️  Sending via Enter key (attachment preview mode)...")
    pyautogui.press("enter")
    time.sleep(3.0)

    # Step 4d: Verify the message was sent by checking chat reverted to 
    # normal state (no more preview overlay) AND a document bubble appeared
    try:
        # If preview is gone, send worked
        page.wait_for_selector(
            "div[data-testid='media-upload-preview']",
            state="hidden",
            timeout=8000
        )
        print("  ✅ Preview dismissed — document sent successfully")
    except:
        # Preview might not exist to go hidden — check for doc bubble instead
        try:
            page.wait_for_selector(
                "div[data-testid='document-thumb'], span[data-testid='msg-dblcheck'], span[data-testid='msg-check']",
                timeout=8000
            )
            print("  ✅ Document bubble appeared in chat — confirmed sent")
        except:
            raise Exception("Send not confirmed — preview still visible or no doc bubble")

    time.sleep(2)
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


def _send_whatsapp_message(page, mobile: str, message: str, pdf_path: Optional[str]) -> bool:
    """
    Open a chat, send the text, and (if pdf_path is given) attach the PDF.
    Returns True only if all required steps succeed.
    """
    try:
        phone = mobile.replace(" ", "").replace("-", "").replace("+", "")
        if len(phone) == 10:
            phone = "91" + phone

        log(f"  Searching for: {phone}")

        if DRY_RUN_WHATSAPP:
            log(f"  [DRY RUN] Would send to +{phone}")
            if pdf_path:
                log(f"  [DRY RUN] Would attach: {pdf_path}")
            return True

        # Pre-flight cleanup: press Escape to dismiss any lingering attachment
        # panel or file picker from a previous customer. The "Add file" overlay
        # WhatsApp leaves behind will intercept ALL clicks (search bar, message
        # input, attach button) until it is dismissed.
        try:
            page.keyboard.press("Escape")
            time.sleep(0.3)
            page.keyboard.press("Escape")
            time.sleep(0.3)
        except Exception:
            pass

        # Click new chat / search button
        page.locator("[data-testid='chat-list-search'],button[aria-label='New chat']").first.click()
        time.sleep(1)

        # Type number
        page.keyboard.type(phone)
        time.sleep(2)

        # ── NoWhatsApp detection ─────────────────────────────────────────────
        # After typing the number, check if WhatsApp found any results.
        # If no results appear, this number is not registered on WhatsApp.
        results_found = page.locator("[data-testid='cell-frame-container']").count()
        not_on_wa    = page.locator("text=not on WhatsApp").count()

        if not_on_wa > 0 or results_found == 0:
            # Press Escape to close the search cleanly before raising
            try:
                page.keyboard.press("Escape")
                time.sleep(0.5)
            except Exception:
                pass
            raise NoWhatsAppError(f"Number {phone} is not on WhatsApp (results={results_found}, not_on_wa={not_on_wa})")

        # Click first result. Try several selectors because WhatsApp Web renders
        # some rows differently — e.g. your own number shows up as "(You)" /
        # self-chat and doesn't always carry the standard
        # [data-testid='cell-frame-container'] wrapper that normal contacts do.
        clicked = False
        for selector in [
            "[data-testid='cell-frame-container']",
            "div[aria-label='Search results.'] >> div[role='listitem']",
            "div[role='listitem']",
            "#pane-side div[role='grid'] div[role='row']",
        ]:
            try:
                el = page.locator(selector).first
                if el.is_visible(timeout=3_000):
                    el.click(timeout=5_000)
                    clicked = True
                    log(f"  Clicked search result via: {selector}")
                    break
            except Exception:
                continue

        if not clicked:
            # Fallback to direct URL method if search bar doesn't find the chat
            log(f"  ⚠️  Search bar missed +{phone} — falling back to direct URL.")
            try:
                page.keyboard.press("Escape")
                time.sleep(0.5)
            except Exception:
                pass
            
            chat_url = f"https://web.whatsapp.com/send?phone={phone}"
            page.goto(chat_url, wait_until="domcontentloaded")
            try:
                # Wait for either the chat input or the invalid number dialog
                page.wait_for_selector(
                    "div[contenteditable='true'][data-tab='10'], div[data-animate-modal-popup='true']",
                    timeout=20_000
                )
            except Exception:
                log("  ⚠️  Timed out waiting for chat to load via URL.")
                return False
                
            if page.is_visible("text='Phone number shared via url is invalid.'"):
                log(f"  ⚠️  Invalid number +{phone} - WhatsApp rejected it.")
                try:
                    page.locator("button:has-text('OK')").click(timeout=2000)
                except Exception:
                    page.keyboard.press("Escape")
                return False
            
            time.sleep(2)


        # Wait for chat to open and message input to be ready
        time.sleep(2)

        # Wait for the message input to appear in the DOM
        try:
            page.wait_for_selector(
                "div[contenteditable='true'][data-tab='10']",
                timeout=10_000
            )
        except Exception:
            log("  ⚠️  Message input not found — skipping this customer.")
            return False

        # Click the message input to give it focus.
        # Use force=True — WhatsApp sometimes leaves a transparent "Add file"
        # overlay div that intercepts pointer events on the message box.
        page.locator("div[contenteditable='true'][data-tab='10']").first.click(force=True)
        time.sleep(0.5)

        # C-3 fix: Insert text natively via Playwright. 
        # This completely bypasses macOS clipboard and focus-stealing issues, 
        # instantly pasting the text (including emojis) into the focused input.
        page.keyboard.insert_text(message)
        time.sleep(0.5)

        # C-2 fix: verify the message text actually appeared in the input box
        # before pressing Enter. If the clipboard paste failed (focus was lost,
        # clipboard was empty, etc.) the input will still be empty — we should
        # NOT send and NOT mark this customer as sent.
        try:
            input_content = page.locator(
                "div[contenteditable='true'][data-tab='10']"
            ).first.inner_text(timeout=3_000)
            if not input_content.strip():
                log("  ❌ Message input is empty after paste — clipboard/focus issue. Skipping.")
                return False
            log(f"  ✅ Message pasted OK ({len(input_content)} chars)")
        except Exception as e:
            log(f"  ⚠️  Could not verify paste ({e}) — proceeding cautiously")

        page.keyboard.press("Enter")

        # C-2 fix: confirm message was accepted by WhatsApp.
        # After Enter the input box should clear. If it's still full, Enter
        # may have been blocked (e.g. a popup absorbed it).
        try:
            page.wait_for_function(
                "(document.querySelector(\"div[contenteditable='true'][data-tab='10']\") || {}).innerText?.trim() === ''",
                timeout=5_000
            )
            log("  ✅ Message accepted by WhatsApp (input cleared)")
        except Exception:
            log("  ⚠️  Input did not clear after Enter — message may not have sent")

        time.sleep(2)

        # Reminder mode (or any case with no PDF) — text sent, done.
        if not pdf_path:
            return True

        success = _attach_pdf(page, pdf_path)
        if not success:
            log("  ❌ PDF attachment failed — message was sent but WITHOUT the PDF.")
            return False

        log("  ✅ PDF attached and sent.")
        return True

    except Exception as e:
        log(f"  Error during WhatsApp send: {e}")
        return False


# ─────────────────────────────────────────────────────────────

if __name__ == "__main__":
    run_whatsapp_sender()