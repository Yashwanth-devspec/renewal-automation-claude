"""
health_check.py — a quick, read-only check that one advisor's automation still
works with today's Star Health portal and WhatsApp Web. Runs every morning (and
from "Check now"), so a website change is noticed before a real run.

Nothing is sent and nothing is downloaded:
  portal   → opens the Renewals page, reads a couple of customer cards and
             opens one card's ••• menu (then closes it)
  whatsapp → loads WhatsApp Web and runs the sender's search self-check
             (a fake number must be "not found", the test number found)

Environment (set by the backend): the advisor's DATA_DIR / ports / profiles,
and HEALTH_PARTS=portal,whatsapp. Prints one line
    HEALTH_RESULT {"portal": {"status", "message"}, "whatsapp": {...}}
status: ok | needs_login | needs_link | broken | skipped
"""
import io
import json
import os
import sys
import time
import contextlib
from datetime import datetime, timedelta

from playwright.sync_api import sync_playwright

import browser as chrome
import sites


def log(msg: str):
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


def _connect(p, name: str):
    for _ in range(15):
        try:
            b = p.chromium.connect_over_cdp(chrome.cdp_url(name))
            ctx = b.contexts[0] if b.contexts else b.new_context()
            return b, (ctx.pages[0] if ctx.pages else ctx.new_page())
        except Exception:
            time.sleep(1)
    raise RuntimeError("could not connect to Chrome")


def check_portal(p) -> dict:
    # Look ~2 months ahead, so there are usually customer cards to read
    os.environ["RENEWAL_FROM"] = datetime.now().strftime("%Y-%m-%d")
    os.environ["RENEWAL_TO"] = (datetime.now() + timedelta(days=60)).strftime("%Y-%m-%d")
    import phase1_scraper as scraper

    proc = chrome.launch("portal")
    page = None
    try:
        b, page = _connect(p, "portal")
        page.goto(sites.PORTAL_URL, wait_until="domcontentloaded", timeout=60_000)
        scraper._wait_for_page_ready(page, timeout_ms=20_000)
        if scraper._is_login_page(page):
            return {"status": "needs_login", "message": "The portal login has expired — log in again before the next run."}
        with contextlib.redirect_stdout(io.StringIO()):     # keep the scraper's chatter out of the result
            scraper._navigate_to_renewals(page)
        if sites.PORTAL_RENEWAL_PATH not in page.url:
            chrome.save_snapshot(page, "health portal renewals page")
            return {"status": "broken", "message": "The Renewals page didn't open — the portal may have changed."}
        policies = scraper._get_visible_policy_numbers(page)
        if not policies:
            body = page.locator("body").inner_text()[:5000]
            if sites.TAB_UPCOMING in body or sites.TAB_GRACE in body:
                return {"status": "ok", "message": "Renewals page opens. No customers in the next 60 days, so card reading wasn't tested."}
            chrome.save_snapshot(page, "health portal no cards")
            return {"status": "broken", "message": f"No customer cards found (no '{sites.CARD_POLICY_LABEL}' labels) — the portal may have changed."}
        with contextlib.redirect_stdout(io.StringIO()):
            cards = [scraper._extract_single_card(page, pn) for pn in policies[:2]]
        bad = [pn for pn, c in zip(policies, cards) if not (c and c.get("name") and c.get("expiry_date") and c.get("premium"))]
        if bad:
            chrome.save_snapshot(page, "health portal card unreadable")
            return {"status": "broken", "message": "Customer cards can't be read (name / expiry / premium missing) — the card layout may have changed."}
        with contextlib.redirect_stdout(io.StringIO()):
            opened = scraper._click_three_dot_menu(page, policies[0])
        menu_ok = opened and page.get_by_text(sites.MENU_CALL, exact=True).count() > 0 \
            and page.get_by_text(sites.MENU_DOWNLOAD_NOTICE, exact=True).count() > 0
        if not menu_ok:
            chrome.save_snapshot(page, "health portal card menu")
        page.keyboard.press("Escape")
        if not menu_ok:
            return {"status": "broken", "message": f"A card's ••• menu doesn't show '{sites.MENU_CALL}' / "
                                                   f"'{sites.MENU_DOWNLOAD_NOTICE}' — the portal may have changed."}
        return {"status": "ok", "message": f"Logged in; read {len(policies)} customer card(s); card menu OK."}
    except Exception as e:
        if page is not None:
            chrome.save_snapshot(page, "health portal error")
        return {"status": "broken", "message": f"Check failed: {e}"[:300]}
    finally:
        chrome.stop("portal")      # properly, so the portal login is kept


def check_whatsapp(p) -> dict:
    import phase2_whatsapp as sender

    proc = chrome.launch("whatsapp")
    page = None
    try:
        b, page = _connect(p, "whatsapp")
        page.goto(sites.WHATSAPP_URL, wait_until="domcontentloaded", timeout=120_000)
        deadline = time.time() + 90
        while time.time() < deadline:
            if page.locator(sites.WA_CHAT_LIST).count():
                break
            if page.locator(sites.WA_QR).count():
                return {"status": "needs_link", "message": "WhatsApp isn't linked any more — scan the QR again before the next send."}
            time.sleep(2)
        else:
            chrome.save_snapshot(page, "health whatsapp did not load")
            return {"status": "broken", "message": "WhatsApp Web didn't load in 90 seconds."}
        time.sleep(3)
        with contextlib.redirect_stdout(io.StringIO()):
            sender._dismiss_popups(page)
            ready = sender._preflight_check(page)
            problem = sender._self_check(page) if ready else "the New chat button wasn't found"
        if problem:
            chrome.save_snapshot(page, "health whatsapp self-check")
            return {"status": "broken", "message": f"WhatsApp search doesn't work as expected: {problem} — WhatsApp may have changed."}
        return {"status": "ok", "message": "Linked; search self-check passed."}
    except Exception as e:
        if page is not None:
            chrome.save_snapshot(page, "health whatsapp error")
        return {"status": "broken", "message": f"Check failed: {e}"[:300]}
    finally:
        chrome.stop("whatsapp")    # properly, so WhatsApp stays linked


def main():
    parts = [x for x in os.environ.get("HEALTH_PARTS", "portal,whatsapp").split(",") if x]
    result = {}
    with sync_playwright() as p:
        for name, fn in (("portal", check_portal), ("whatsapp", check_whatsapp)):
            if name not in parts:
                result[name] = {"status": "skipped", "message": "Not set up yet."}
                continue
            log(f"Checking {'the Star Health portal' if name == 'portal' else 'WhatsApp'}…")
            result[name] = fn(p)
            icon = {"ok": "✅", "broken": "❌"}.get(result[name]["status"], "⚠️")
            log(f"  {icon} {result[name]['message']}")
    print("HEALTH_RESULT " + json.dumps(result), flush=True)


if __name__ == "__main__":
    sys.exit(main())
