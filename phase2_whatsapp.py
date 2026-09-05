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
                drop off the portal's renewal list, meaning they've already paid).

Safe to re-run — already-sent customers are skipped based on the mode above.
Set DRY_RUN_WHATSAPP=True in config.py to test without actually sending.
"""

import os
import re
import time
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
        already_done = df["reminder_sent"].str.strip().str.lower().isin(["yes", "paid"])
        pending = df[~already_done]
        log(f"Reminders to send: {len(pending)}  "
            f"(skipping {len(df) - len(pending)} already reminded or already paid)")
    else:
        pending = df[df["notice_sent"].str.strip().str.lower() != "yes"]
        log(f"Customers to notify: {len(pending)}  "
            f"(skipping {len(df) - len(pending)} already sent)")

    # Filter out customers explicitly excluded in the UI confirmation modal
    if "send_whatsapp" in df.columns:
        excluded_in_ui = pending["send_whatsapp"].str.strip().str.lower() == "no"
        num_excluded = excluded_in_ui.sum()
        if num_excluded > 0:
            pending = pending[~excluded_in_ui]
            log(f"Skipping {num_excluded} customer(s) you manually excluded in the UI.")

    if pending.empty:
        log("✅ Nothing to send — everyone is up to date!")
        return

    if DRY_RUN_WHATSAPP:
        log("🔵 DRY RUN mode — messages will NOT actually be sent.")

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
    time.sleep(3)

    try:
        _run_sender_session(chrome_proc, df, pending)
    except Exception as e:
        log(f"❌ Fatal error: {e}")
        import traceback; traceback.print_exc()
    finally:
        try:
            chrome_proc.terminate()
        except Exception:
            pass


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
    """
    Verify WhatsApp Web is properly loaded and functional
    before starting to send messages.
    """
    try:
        # Try clicking the search bar to confirm UI is interactive
        search = page.locator(
            "[data-testid='chat-list-search'],"
            "button[aria-label='New chat']"
        ).first

        if search.count() > 0 and search.is_visible():
            print("  ✅ Pre-flight: WhatsApp UI is interactive")
            return True
        else:
            print("  ⚠️  Pre-flight: Search bar not found")
            return False
    except Exception as e:
        print(f"  ⚠️  Pre-flight check failed: {e}")
        return False


def _run_sender_session(chrome_proc, df: pd.DataFrame, pending: pd.DataFrame):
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

        # Track results for end-of-run summary
        # ── FIX 1: Track skipped (not on WhatsApp) for final log ─
        skipped_no_whatsapp = []
        failed_customers = []

        for i, (idx, row) in enumerate(pending.iterrows()):
            try:
                start = time.time()
                name         = row["name"]
                policy_no    = row["policy_no"]
                expiry_date  = row["expiry_date"]
                mobile       = row["mobile"].strip()
                pdf_path     = row.get("pdf_path", "").strip()
                premium      = row.get("premium", "").strip()
                product_type = row.get("product_type", "").strip()

                log(f"\n→ [{i+1}/{len(pending)}] {name} ({mobile}) — Policy {policy_no}")

                if not mobile:
                    log(f"  ⚠️  No mobile number — skipping.")
                    skipped_no_whatsapp.append(f"{name} — no mobile number")
                    continue

                clean_mobile = re.sub(r'\D', '', mobile)
                if len(clean_mobile) not in (10, 12):
                    log(f"  ⚠️  Mobile '{mobile}' looks invalid — skipping.")
                    skipped_no_whatsapp.append(f"{name} — invalid number ({mobile})")
                    continue

                if SAFE_TEST_MODE:
                    log(f"  🟡 [SAFE TEST] Redirecting {clean_mobile} → {TEST_NUMBER}")
                    clean_mobile = TEST_NUMBER

                if IS_REMINDER:
                    message = REMINDER_MESSAGE.format(
                        name=name,
                        policy_no=policy_no,
                        expiry_date=expiry_date,
                        premium=premium,
                        product_type=product_type,
                    )
                    result = _send_whatsapp_message(
                        page,
                        mobile=clean_mobile,
                        message=message,
                        pdf_path=None,
                    )
                else:
                    has_pdf = pdf_path and os.path.exists(pdf_path)
                    if not has_pdf:
                        log(f"  ⚠️  PDF not found at {pdf_path} — skipping.")
                        failed_customers.append(f"{name} — PDF not found")
                        continue

                    message = WHATSAPP_MESSAGE.format(
                        name=name,
                        policy_no=policy_no,
                        expiry_date=expiry_date,
                        premium=premium,
                        product_type=product_type,
                    )
                    result = _send_whatsapp_message(
                        page,
                        mobile=clean_mobile,
                        message=message,
                        pdf_path=pdf_path,
                    )

                # result is either True (sent), False (failed), or "not_on_whatsapp"
                if result == "not_on_whatsapp":
                    log(f"  ⚠️  {name} — not on WhatsApp, skipped.")
                    skipped_no_whatsapp.append(f"{name} ({mobile}) — not on WhatsApp")
                elif result is True:
                    df.loc[idx, TRACKING_COLUMN] = "Yes"
                    df.to_csv(CSV_PATH, index=False)
                    log(f"  ✅ Sent to {name}")
                else:
                    log(f"  ❌ Failed to send to {name}")
                    failed_customers.append(f"{name} ({mobile}) — send failed")

                elapsed = time.time() - start
                log(f"  ⏱ {name} done in {elapsed:.1f}s")

                remaining = len(pending) - i - 1
                if remaining > 0:
                    eta = remaining * elapsed
                    log(f"  📊 {remaining} left — ETA {eta:.0f}s")

                time.sleep(3)

            except TargetClosedError as e:
                log(f"  ⚠️  Browser target closed for {row['name']}: {e}")
                continue

        browser.close()

    # ── End of run summary ────────────────────────────────────
    log(f"\n{'='*50}")
    log(f"✅ Phase 2 complete! ({RENEWAL_MODE} mode)")
    sent_count = (df[TRACKING_COLUMN].str.strip().str.lower() == "yes").sum()
    log(f"   ✅ Successfully sent : {sent_count} / {len(df)}")

    if skipped_no_whatsapp:
        log(f"\n   ⚠️  Not on WhatsApp ({len(skipped_no_whatsapp)} customers):")
        for entry in skipped_no_whatsapp:
            log(f"      • {entry}")

    if failed_customers:
        log(f"\n   ❌ Failed to send ({len(failed_customers)} customers):")
        for entry in failed_customers:
            log(f"      • {entry}")

    log(f"{'='*50}\n")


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

def _attach_pdf(page, pdf_path: str) -> bool:
    try:
        with open(pdf_path, "rb") as f:
            header = f.read(4)
        if header != b"%PDF":
            log(f"CORRUPT PDF: {pdf_path}")
            return False

        abs_path = os.path.abspath(pdf_path)
        log(f"Attaching: {abs_path}")

        page.locator("button[aria-label='Attach']").click(timeout=10000)
        page.get_by_text("Document", exact=True).click(timeout=10000)
        time.sleep(2.5)

        pyperclip.copy(abs_path)
        pyautogui.hotkey("command", "shift", "g")
        time.sleep(0.5)
        pyautogui.hotkey("command", "v")
        time.sleep(0.5)
        pyautogui.press("return")
        time.sleep(0.5)
        pyautogui.press("return")
        time.sleep(2.5)

        sent = False
        for selector in [
            "button[aria-label='Send']",
            "div[aria-label='Send']",
            "span[data-icon='send']",
        ]:
            try:
                el = page.locator(selector).last
                if el.is_visible(timeout=3000):
                    el.click()
                    log(f"Send clicked: {selector}")
                    sent = True
                    try:
                        el.wait_for(state="hidden", timeout=10000)
                    except Exception:
                        pass
                    break
            except:
                continue

        if not sent:
            pyautogui.press("return")
            log("Send via PyAutoGUI Enter")

        time.sleep(2)
        return True

    except Exception as e:
        log(f"PDF attach error: {e}")
        return False


def _send_whatsapp_message(page, mobile: str, message: str, pdf_path: Optional[str]):
    """
    Open a chat, send the text, and (if pdf_path is given) attach the PDF.

    Returns:
        True              — message (and PDF if required) sent successfully
        "not_on_whatsapp" — number not found on WhatsApp, cleanly skipped
        False             — unexpected failure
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
            return True

        # Click new chat / search button
        try:
            page.locator(
                "[data-testid='chat-list-search'],"
                "button[aria-label='New chat'],"
                "button[aria-label='Search'],"
                "div[contenteditable='true'][data-tab='3']"
            ).first.click(timeout=15000)
            time.sleep(1)
        except Exception as e:
            log(f"  ⚠️  Search box not found via click: {e}")

        # Type the number
        page.keyboard.type(phone)

        # ── FIX 1: Detect "No results found" BEFORE trying to click ──
        # Wait up to 3 seconds for results OR the "no results" message.
        time.sleep(2.5)

        # Check if WhatsApp shows "No results found for '...'"
        try:
            no_result_visible = page.is_visible(
                f"text=No results found",
                timeout=1000
            )
        except Exception:
            no_result_visible = False

        if no_result_visible:
            log(f"  ⚠️  No results found for +{phone} — not on WhatsApp.")
            # Clear search and go back to chat list cleanly
            try:
                # Click the X button in search bar to clear
                page.locator(
                    "button[aria-label='Cancel search'], "
                    "button[aria-label='Back'], "
                    "span[data-icon='x-alt'], "
                    "span[data-icon='back']"
                ).first.click(timeout=3000)
            except Exception:
                # Fallback: press Escape to close search
                page.keyboard.press("Escape")
            time.sleep(1)
            return "not_on_whatsapp"

        # Try to click the first search result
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
            # Fallback to direct URL method
            log(f"  ⚠️  Search bar missed +{phone} — falling back to direct URL.")
            try:
                page.keyboard.press("Escape")
                time.sleep(0.5)
            except Exception:
                pass

            chat_url = f"https://web.whatsapp.com/send?phone={phone}"
            page.goto(chat_url, wait_until="domcontentloaded")
            try:
                page.wait_for_selector(
                    "div[contenteditable='true'][data-tab='10'], "
                    "div[data-animate-modal-popup='true']",
                    timeout=20_000
                )
            except Exception:
                log("  ⚠️  Timed out waiting for chat to load via URL.")
                return False

            if page.is_visible("text='Phone number shared via url is invalid.'"):
                log(f"  ⚠️  Invalid number +{phone} — WhatsApp rejected it.")
                try:
                    page.locator("button:has-text('OK')").click(timeout=2000)
                except Exception:
                    page.keyboard.press("Escape")
                return "not_on_whatsapp"

            time.sleep(2)

        time.sleep(2)

        pyperclip.copy(message)

        try:
            page.wait_for_selector(
                "div[contenteditable='true'][data-tab='10']",
                timeout=8_000
            )
        except Exception:
            log("  ⚠️  Message input not found — trying to send anyway")

        page.locator("div[contenteditable='true'][data-tab='10']").first.click()
        time.sleep(0.8)

        pyautogui.hotkey("command", "v")
        time.sleep(0.5)
        page.keyboard.press("Enter")
        time.sleep(2)

        if not pdf_path:
            return True

        success = _attach_pdf(page, pdf_path)
        if not success:
            log("  ⚠️  PDF attachment failed.")
            return False

        log("  ✅ PDF attached and sent.")
        return True

    except Exception as e:
        log(f"  Error during WhatsApp send: {e}")
        return False


# ─────────────────────────────────────────────────────────────

if __name__ == "__main__":
    run_whatsapp_sender()