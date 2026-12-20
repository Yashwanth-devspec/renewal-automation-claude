"""
phase5_dad_link.py
──────────────────
Sends ONE WhatsApp message — Dad's call-approval link, or the FYI when the operator
approved the calls without him — from the operator's own WhatsApp (its own Chrome
profile, "operator_whatsapp", separate from Dad's WhatsApp session).

The dashboard writes DAD_LINK_JOB (JSON): {"to": "<10-digit mobile>", "text": "..."}.
Same safety steps as the birthday wishes: WhatsApp must load, pass the self-check, and
the message must show as Sent. Test mode (SAFE_TEST_MODE) sends to the test number.
"""
import json
import os
import sys
import time

import phase2_whatsapp as wa            # the renewal sender's proven WhatsApp steps
import browser as chrome

log = wa.log
JOB = os.environ.get("DAD_LINK_JOB", "")
BROWSER = "operator_whatsapp"
ATTEMPTS = 3


def load_job():
    try:
        with open(JOB, encoding="utf-8") as f:
            job = json.load(f)
    except (OSError, ValueError):
        log("❌ No message to send to Dad.")
        return None
    text = str(job.get("text") or "").strip()
    to = str(job.get("to") or "")
    if "DAD_LINK_TEST" in os.environ and (os.environ["DAD_LINK_TEST"] == "1") != bool(wa.SAFE_TEST_MODE):
        log("❌ WhatsApp test mode changed. Review Settings and try again.")
        return None
    if wa.SAFE_TEST_MODE:
        if wa._normalise_phone(to) != wa._normalise_phone(wa.TEST_NUMBER):
            log("❌ Test recipient changed. Review Settings and try again.")
            return None
        if not wa._valid_phone(wa.TEST_NUMBER):
            log("❌ Test mode is on but no valid test number is set — nothing was sent.")
            return None
        log(f"🟡 TEST MODE — the message goes to {wa.TEST_NUMBER}.")
        to = wa.TEST_NUMBER
    if not text:
        log("❌ The message to Dad is empty — nothing was sent.")
        return None
    if not wa._valid_phone(to):
        log(f"❌ Dad's number ({to or 'blank'}) is not a valid Indian mobile — set it in Settings. Nothing was sent.")
        return None
    return wa._normalise_phone(to), text


def send(phone: str, text: str) -> bool:
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser, page = wa._connect_with_retry(p, chrome.cdp_url(BROWSER), max_attempts=3)
        page.goto(wa.WHATSAPP_URL, wait_until="domcontentloaded", timeout=120000)
        time.sleep(3)
        if not wa._wait_for_whatsapp_ready(page, max_wait_seconds=600) or not wa._preflight_check(page):
            wa._print_whatsapp_load_error()
            log("❌ Your WhatsApp did not load — link it once in Calls → Link my WhatsApp.")
            return False
        wa._dismiss_popups(page)
        # The sender searches and checks the actual recipient below. The operator's
        # own number may not appear as a contact on this separate WhatsApp profile.
        problem = wa._self_check(page, check_test_number=False)
        if problem:
            log(f"❌ WhatsApp self-check failed: {problem}")
            return False
        status, reason = "Failed", ""
        for attempt in range(1, ATTEMPTS + 1):
            wa._dismiss_popups(page)
            try:
                status, reason = wa._send_whatsapp_message(page, phone, text, None)
            except Exception as e:
                wa._reset_ui(page)
                status, reason = "Unconfirmed", type(e).__name__
            if status in ("Sent", "Unconfirmed"):
                break                                   # never risk sending Dad the link twice
            log(f"  ⚠️  Attempt {attempt}/{ATTEMPTS}: {status}{': ' + reason if reason else ''}")
            time.sleep(3)
        try:
            browser.close()
        except Exception:
            pass
    if status == "Sent":
        log(f"✅ WhatsApp marked the message sent to ••••{phone[-4:]}.")
        return True
    if status == "Unconfirmed":
        log("❌ Send unconfirmed. Check the WhatsApp chat before retrying.")
        return False
    log(f"❌ Couldn't send it to Dad: {status}{': ' + reason if reason else ''}. Use Copy link instead.")
    return False


def main() -> bool:
    job = load_job()
    if not job:
        return False
    if wa.DRY_RUN_WHATSAPP:
        log("❌ Dry run. No WhatsApp message was sent.")
        return False
    log("Starting Chrome for your WhatsApp…")
    chrome.launch(BROWSER)
    try:
        return send(*job)
    finally:
        try:
            chrome.stop(BROWSER)
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(0 if main() else 1)
