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
        # Reminder mode: send to anyone not yet reminder_sent=Yes, and not
        # already marked "Paid" (Phase 1 sets this when a customer drops off
        # the portal's renewal list, meaning they've already paid).
        already_done = df["reminder_sent"].str.strip().str.lower().isin(["yes", "paid"])
        pending = df[~already_done]
        log(f"Reminders to send: {len(pending)}  "
            f"(skipping {len(df) - len(pending)} already reminded or already paid)")
    else:
        # Notice mode: send to anyone not yet notice_sent=Yes.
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


def _run_sender_session(chrome_proc, df: pd.DataFrame, pending: pd.DataFrame):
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
        time.sleep(3)  # Wait for initial loading screen to transition

        # Handle QR code (not logged in)
        if _whatsapp_needs_login(page):
            log("")
            log("=" * 60)
            log("  ACTION REQUIRED — WhatsApp not logged in.")
            log("  Please scan the QR code in the Chrome window.")
            log("=" * 60)
            log("Waiting up to 3 minutes…")
            
            login_success = False
            for _ in range(60):
                try:
                    if (page.is_visible("div[aria-label='Chat list']") or 
                        page.is_visible("#pane-side") or 
                        page.is_visible("div[data-tab='6']")):
                        login_success = True
                        break
                except Exception:
                    pass  # Ignore "Execution context was destroyed" during reload
                time.sleep(3)
                
            if login_success:
                log("✅ WhatsApp logged in!")
            else:
                log("❌ Timed out. Please scan QR and re-run.")
                return

        # Ensure the main chat interface is fully loaded
        log("Waiting for chat interface to load...")
        page.wait_for_selector("#pane-side", timeout=60_000)

        log("✅ WhatsApp Web ready.")

        # ── Send to each pending customer ─────────────────────────
        for i, (idx, row) in enumerate(pending.iterrows()):
            try:
                start = time.time()
                name        = row["name"]
                policy_no   = row["policy_no"]
                expiry_date = row["expiry_date"]
                mobile      = row["mobile"].strip()
                pdf_path    = row.get("pdf_path", "").strip()
                premium     = row.get("premium", "").strip()
                product_type= row.get("product_type", "").strip()

                log(f"\n→ {name} ({mobile}) — Policy {policy_no}")

                if not mobile:
                    log(f"  ⚠️  No mobile number — skipping.")
                    continue

                clean_mobile = re.sub(r'\D', '', mobile)
                if len(clean_mobile) not in (10, 12):
                    log(f"  ⚠️  Mobile '{mobile}' looks invalid — skipping.")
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
                    log(f"  ✅ Sent to {name}")
                else:
                    log(f"  ❌ Failed to send to {name}")

                elapsed = time.time() - start
                log(f"  ⏱ {name} done in {elapsed:.1f}s")

                remaining = len(pending) - i - 1
                eta = remaining * elapsed
                log(f"  📊 {remaining} left — ETA {eta:.0f}s")

                time.sleep(3)
            except TargetClosedError as e:
                log(f"  ⚠️  Browser target closed for {row['name']}: {e}")
                continue

        browser.close()

    log(f"\n✅ Phase 2 complete! ({RENEWAL_MODE} mode)")
    sent_count = (df[TRACKING_COLUMN].str.strip().str.lower() == "yes").sum()
    log(f"   Total sent: {sent_count} / {len(df)}")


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
        # Verify PDF
        with open(pdf_path, "rb") as f:
            header = f.read(4)
        if header != b"%PDF":
            log(f"CORRUPT PDF: {pdf_path}")
            return False

        abs_path = os.path.abspath(pdf_path)
        log(f"Attaching: {abs_path}")

        # Step 1: Click attach button
        page.locator("button[aria-label='Attach']").click(timeout=10000)

        # Step 2: Click Document
        # Playwright automatically waits for it to become visible before clicking.
        page.get_by_text("Document", exact=True).click(timeout=10000)

        # Step 2.5: MUST sleep to allow Mac native OS file picker to animate in.
        # Playwright cannot detect OS-level native dialogs.
        time.sleep(2.5)

        # Step 3: Native file picker is now open
        # Use CMD+SHIFT+G to open "Go to folder" dialog in Mac Finder
        pyperclip.copy(abs_path)
        pyautogui.hotkey("command", "shift", "g")
        time.sleep(0.5)
        pyautogui.hotkey("command", "v")
        time.sleep(0.5)
        pyautogui.press("return")
        time.sleep(0.5)
        pyautogui.press("return")
        time.sleep(2.5)

        # Step 5: Send the PDF preview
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
                    # Wait dynamically for the button to disappear before moving to next customer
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

        # Click new chat / search button
        try:
            page.locator(
                "[data-testid='chat-list-search'],"
                "button[aria-label='New chat'],"
                "button[aria-label='Search'],"
                "div[contenteditable='true'][data-tab='3']"
            ).first.click(timeout=10000)
            time.sleep(1)
        except Exception as e:
            log(f"  ⚠️  Search box not found via click: {e}")

        # Type number
        page.keyboard.type(phone)
        time.sleep(2)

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


        # Wait a bit longer after clicking the chat result — on the very first
        # customer the chat opens fresh and the message input needs time to be ready.
        time.sleep(2)

        # Set clipboard BEFORE clicking the input so it is ready the moment focus settles
        pyperclip.copy(message)

        # Wait for the message input to actually appear in the DOM
        try:
            page.wait_for_selector(
                "div[contenteditable='true'][data-tab='10']",
                timeout=8_000
            )
        except Exception:
            log("  ⚠️  Message input not found — trying to send anyway")

        # Click the message input to give it focus
        page.locator("div[contenteditable='true'][data-tab='10']").first.click()

        # Critical: sleep so the browser registers focus BEFORE pyautogui fires.
        # Without this the 'command' modifier is lost and only 'v' gets typed.
        time.sleep(0.8)

        pyautogui.hotkey("command", "v")
        time.sleep(0.5)
        page.keyboard.press("Enter")
        time.sleep(2)

        # Reminder mode (or any case with no PDF) — text already sent, done.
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