"""
phase3_birthdays.py
───────────────────
Sends today's birthday wishes on WhatsApp: one card image + caption per number.

The dashboard writes the list dad ticked to BIRTHDAY_JOBS (JSON): for each number its
people, the card design and the caption (both chosen per person and year, see
birthday_card.py). This script draws every card first, then sends them one by one with
the same safety steps as the renewal notices (search by number, check the chat that
opened, confirm WhatsApp shows the message as Sent). Each real send is recorded in the
customer book so nobody is wished twice in a year. Test mode sends everything to the
test number and records nothing.
"""
import json
import os
import random
import sys
import time
from datetime import date

import phase2_whatsapp as wa            # the renewal sender's proven WhatsApp steps
import birthday_card as card
import browser as chrome
import customers as book
from config import ADVISOR_NAME, ADVISOR_COMPANY, DATA_DIR

log = wa.log
JOBS = os.environ.get("BIRTHDAY_JOBS", "")
BOOK_DB = os.environ.get("BOOK_DB", os.path.join(DATA_DIR, "customers.db"))
CARDS_DIR = os.path.join(DATA_DIR, "birthday_cards")
MAX_FAILS_IN_A_ROW = 3


def render_cards(jobs: list) -> None:
    """Draw every card before WhatsApp opens (a few seconds each)."""
    chrome_path = chrome.find_chrome()
    for job in jobs:
        path = os.path.join(CARDS_DIR, f"{date.today():%Y-%m-%d}_{job['mobile']}_{job['days_ago']}.png")
        card.render(card.card_html(job["people"], job["days_ago"], ADVISOR_NAME, ADVISOR_COMPANY, job["design"]),
                    path, chrome_path)
        job["image"] = path
    log(f"🎨 {len(jobs)} card(s) ready.")


def clean_old_cards(days: int = 30):
    """Sent cards and previews are only needed for a while — keep the last month."""
    cutoff = time.time() - days * 86400
    for folder in (CARDS_DIR, os.path.join(CARDS_DIR, "preview")):
        try:
            for name in os.listdir(folder):
                path = os.path.join(folder, name)
                if name.endswith(".png") and os.path.getmtime(path) < cutoff:
                    os.remove(path)
        except OSError:
            pass


def record(job: dict):
    conn = book.connect(BOOK_DB)
    try:
        for p in job["people"]:
            book.record_wish(conn, p["name"], p["dob"], job["mobile"], job.get("year"))
    finally:
        conn.close()


def main() -> bool:
    try:
        with open(JOBS, encoding="utf-8") as f:
            jobs = json.load(f)
    except (OSError, ValueError):
        log("❌ No birthday list to send.")
        return False
    if not jobs:
        log("✅ No birthday wishes to send.")
        return True
    if wa.SAFE_TEST_MODE and not wa._valid_phone(wa.TEST_NUMBER):
        log("❌ Test mode is on but no valid test number is set — nothing was sent.")
        return False
    if wa.SAFE_TEST_MODE:
        log(f"🟡 TEST MODE — every card goes to {wa.TEST_NUMBER}; nothing is recorded as wished.")

    clean_old_cards()
    render_cards(jobs)
    log("Starting Chrome for WhatsApp Web…")
    chrome.launch("whatsapp")
    try:
        return send_all(jobs)
    finally:
        try:
            chrome.stop("whatsapp")
        except Exception:
            pass


def send_all(jobs: list) -> bool:
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser, page = wa._connect_with_retry(p, chrome.cdp_url("whatsapp"), max_attempts=3)
        page.goto(wa.WHATSAPP_URL, wait_until="domcontentloaded", timeout=120000)
        time.sleep(3)
        if not wa._wait_for_whatsapp_ready(page, max_wait_seconds=600) or not wa._preflight_check(page):
            wa._print_whatsapp_load_error()
            raise Exception("WhatsApp Web did not load")
        log("✅ WhatsApp Web ready.")
        time.sleep(3)
        wa._dismiss_popups(page)
        problem = wa._self_check(page)
        if problem:
            log(f"❌ WhatsApp self-check failed: {problem}")
            raise Exception(f"WhatsApp self-check failed: {problem}")

        sent = fails = 0
        for i, job in enumerate(jobs):
            if wa._stop_requested():
                log("🛑 Stop requested — not starting any more wishes.")
                break
            names = ", ".join(p["name"] for p in job["people"])
            log(f"\n→ [{i + 1}/{len(jobs)}] 🎂 {names} ({job['mobile']})")
            phone = wa._normalise_phone(job["mobile"])
            if wa.SAFE_TEST_MODE and not job.get("sample"):   # a sample already goes to the test number
                log(f"  🟡 [SAFE TEST] Redirecting {phone} → {wa.TEST_NUMBER}")
                phone = wa._normalise_phone(wa.TEST_NUMBER)
            wa._dismiss_popups(page)
            if wa.DRY_RUN_WHATSAPP:
                status, reason = "Sent", ""
            else:
                try:
                    status, reason = wa._send_whatsapp_message(page, phone, job["caption"], None, image_path=job["image"])
                except Exception as e:
                    wa._reset_ui(page)
                    status, reason = "Failed", f"unexpected error ({e})"
            real = not (wa.SAFE_TEST_MODE or wa.DRY_RUN_WHATSAPP or job.get("sample"))
            if status == "Sent":
                sent += 1
                fails = 0
                if real:
                    record(job)
                log(f"  ✅ Wished {names}")
            elif status == "Unconfirmed":
                # it may well have gone (internet dropped while confirming): record it, so it is
                # never sent twice — a wish missed is better than the same wish two times
                fails += 1
                if real:
                    record(job)
                log(f"  ⚠️  {names} — not confirmed ({reason}); marked as wished so it isn't sent twice — "
                    "check the chat on WhatsApp")
                if fails >= MAX_FAILS_IN_A_ROW:
                    log(f"❌ {MAX_FAILS_IN_A_ROW} wishes failed in a row — stopping so WhatsApp can be checked.")
                    break
            else:
                fails = fails + 1 if status in ("Failed", "Unconfirmed") else 0
                log(f"  ⚠️  {names} — {status}{': ' + reason if reason else ''}")
                if fails >= MAX_FAILS_IN_A_ROW:
                    log(f"❌ {MAX_FAILS_IN_A_ROW} wishes failed in a row — stopping so WhatsApp can be checked.")
                    break
            if i < len(jobs) - 1:
                time.sleep(random.uniform(*wa.SEND_DELAY_SECONDS))
        try:
            browser.close()
        except Exception:
            pass
    log(f"\n🎂 Birthday wishes sent: {sent} / {len(jobs)}")
    return fails < MAX_FAILS_IN_A_ROW


if __name__ == "__main__":
    sys.exit(0 if main() else 1)
