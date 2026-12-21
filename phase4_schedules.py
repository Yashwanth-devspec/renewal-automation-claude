"""
phase4_schedules.py
───────────────────
Post-payment Policy Schedule (Bond) automation — completely isolated from the
existing Notice / Reminder / Grace scraping (phase1_scraper.py) and WhatsApp
sending (phase2_whatsapp.py) workflows.

Supports two actions via SCHEDULE_ACTION env var:
  1. "fetch" (default): Opens ATOM Pro → Renewals → Renewed tab (filtering by
     Today / Last 3 / 7 / 15 / 30 days / Custom Date), captures Prev → Current
     policy links, opens View Details → Download Center → Policy Schedule to
     download the complete multi-page Policy Schedule PDF (with Certificate of
     Insurance search by mobile + future expiry date as fallback), and saves
     everything into customers.db.
  2. "send": Sends the complete Policy Schedule PDF + short confirmation message
     on WhatsApp for selected rows in SCHEDULE_JOBS using phase2_whatsapp's
     safety checks, and marks schedule_sent_at in customers.db.
"""
from __future__ import annotations

import json
import os
import random
import re
import sys
import time
import urllib.parse
from datetime import datetime, date, timedelta
from typing import Optional

from playwright.sync_api import Error as PlaywrightError, TimeoutError as PlaywrightTimeout

import browser as chrome
import customers as book
from config import ADVISOR_NAME, DATA_DIR, STOP_FLAG, format_inr, rupees
from sites import (
    PORTAL_URL,
    PORTAL_RENEWAL_PATH,
    PORTAL_LOGIN_HINTS,
    TAB_RENEWED,
    RENEWED_DETAILS_URL,
    CERTIFICATES_URL,
    MENU_CALL,
    BTN_POLICY_SCHEDULE,
)


def log(msg: str):
    ts = datetime.now().strftime("%H:%M:%S")
    print(f"[{ts}] {msg}", flush=True)


BOOK_DB = os.environ.get("BOOK_DB", os.path.join(DATA_DIR, "customers.db"))
SCHEDULES_DIR = os.environ.get("SCHEDULES_DIR", os.path.join(DATA_DIR, "downloads", "schedules"))
SCHEDULE_ACTION = os.environ.get("SCHEDULE_ACTION", "fetch").strip().lower()
RENEWED_FILTER = os.environ.get("RENEWED_FILTER", "last7Days").strip()
SCHEDULE_FROM = os.environ.get("SCHEDULE_FROM", "").strip()
SCHEDULE_TO = os.environ.get("SCHEDULE_TO", "").strip()
SCHEDULE_JOBS = os.environ.get("SCHEDULE_JOBS", os.path.join(DATA_DIR, "schedule_jobs.json"))
SCHEDULE_FALLBACK_LIST = os.environ.get("SCHEDULE_FALLBACK_LIST", "").strip()
FORCE_REDOWNLOAD = os.environ.get("FORCE_REDOWNLOAD", "").strip().lower() in ("1", "true", "yes")
FORCE_RESEND = os.environ.get("FORCE_RESEND", "").strip().lower() in ("1", "true", "yes")
MAX_FAILS_IN_A_ROW = 3

FILTER_LABELS = {
    "today": "Today",
    "last3Days": "Last 3 days",
    "last7Days": "Last 7 days",
    "last15Days": "Last 15 days",
    "last30Days": "Last 30 days",
    "custom": "Custom Date",
}


def _stop_requested() -> bool:
    return os.path.exists(STOP_FLAG)


def _clean_str(val) -> str:
    if val is None:
        return ""
    s = str(val).strip()
    if s.startswith('="') and s.endswith('"'):
        s = s[2:-1].strip()
    elif s.startswith("='") and s.endswith("'"):
        s = s[2:-1].strip()
    s = s.strip().strip('"').strip("'").strip()
    return "" if s.lower() in ("nan", "none", "null") else s


def _display_policy_no(pno: str) -> str:
    return re.sub(r"_split\d*$", "", _clean_str(pno), flags=re.IGNORECASE)


def _sanitize_filename(name: str) -> str:
    return re.sub(r'[\\/*?:"<>|]+', "", _clean_str(name)).strip() or "Customer"


def _fmt_nice_date(raw: str) -> str:
    s = _clean_str(raw)
    if not s:
        return ""
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d-%b-%Y"):
        try:
            return datetime.strptime(s, fmt).strftime("%d %b %Y")
        except ValueError:
            pass
    return s


def _schedule_filename(name: str, product: str, policy_no: str) -> str:
    short_p = _clean_str(product)
    up = short_p.upper()
    if "COMPREHENSIVE" in up:
        tag = "comp"
    elif "OPTIMA" in up:
        tag = "fho"
    elif "ASSURE" in up:
        tag = "ha"
    elif "ACCIDENT" in up:
        tag = "PA"
    elif "SUPER SURPLUS" in up or "SURPLUS" in up:
        tag = "ss"
    elif "WOMEN" in up:
        tag = "WC"
    elif "SENIOR" in up or "RED CARPET" in up:
        tag = "SC"
    else:
        tag = re.sub(r"[^A-Za-z0-9]", "", short_p)[:10] or "pol"
    clean_pno = _sanitize_filename(_display_policy_no(policy_no))
    clean_name = _sanitize_filename(re.sub(r"\s+", " ", name)).title()
    return f"{clean_name} ({tag}) {clean_pno}_schedule.pdf"


def _is_valid_pdf(path: str) -> bool:
    if not path or not os.path.exists(path) or os.path.getsize(path) < 512:
        return False
    try:
        with open(path, "rb") as f:
            if f.read(4) != b"%PDF":
                return False
            f.seek(max(0, os.path.getsize(path) - 2048))
            return b"%%EOF" in f.read()
    except OSError:
        return False


def _save_download_to_pdf(download, final_path: str) -> str:
    os.makedirs(os.path.dirname(final_path), exist_ok=True)
    tmp_path = final_path + ".download"
    try:
        if download.url.startswith("data:"):
            import base64
            idx = download.url.find("base64,")
            if idx != -1:
                with open(tmp_path, "wb") as f:
                    f.write(base64.b64decode(download.url[idx + 7:]))
            else:
                download.save_as(tmp_path)
        else:
            download.save_as(tmp_path)

        if not _is_valid_pdf(tmp_path):
            with open(tmp_path, "rb") as f:
                content = f.read()
            pdf_start = content.find(b"%PDF-")
            if pdf_start == -1:
                raise RuntimeError("Downloaded file is not a valid PDF")
            pdf_end = content.rfind(b"%%EOF")
            pdf_bytes = content[pdf_start:pdf_end + 5] if pdf_end != -1 else content[pdf_start:]
            with open(tmp_path, "wb") as f:
                f.write(pdf_bytes)
        if not _is_valid_pdf(tmp_path):
            raise RuntimeError("Downloaded PDF is empty or incomplete")
        os.replace(tmp_path, final_path)
        return final_path
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def _is_login_page(page) -> bool:
    try:
        u = urllib.parse.urlsplit(page.url or "").path.lower()
        t = (page.title() or "").lower()
        if any(h in u or h in t or h.replace("-", " ") in t for h in PORTAL_LOGIN_HINTS):
            return True
        if page.locator("input[type=password]").filter(visible=True).count():
            return True
        txt = (page.locator("body").inner_text(timeout=3000) or "")[:2000]
        if re.search(r"OTP Verification|Security Question|User ID\s*\*?\s*\n|^\s*Login\s*$", txt, re.M):
            return True
    except Exception:
        pass
    return False


class PortalLoginRequired(RuntimeError):
    pass


def _wait_for_portal_ready(page) -> None:
    try:
        page.wait_for_function("() => document.readyState === 'complete'", timeout=20_000)
    except Exception:
        pass
    time.sleep(2)
    if _is_login_page(page):
        log("")
        log("=" * 60)
        log("  ACTION REQUIRED — Please log in to Star Health portal.")
        log("  Open the portal login screen in the dashboard and sign in.")
        log("=" * 60)
        deadline = time.monotonic() + 600
        while not _on_portal(page) or _is_login_page(page):
            if _stop_requested():
                raise RuntimeError("Stop requested while waiting for portal login.")
            if time.monotonic() >= deadline:
                raise PortalLoginRequired("Portal login required. Sign in and retry the schedule fetch.")
            time.sleep(2)
        time.sleep(3)
        log("✅ Login detected. Continuing…")


def _in_renewed_window(renewed_date_str: str) -> bool:
    """Python-side date filter matching Today / Last 3 / 7 / 15 / 30 days / Custom Date."""
    dt = _parse_ddmmyyyy(renewed_date_str)
    today = date.today()
    days_map = {"today": 0, "last3Days": 3, "last7Days": 7, "last15Days": 15, "last30Days": 30}
    if RENEWED_FILTER in days_map:
        if not dt:
            return False
        cutoff = today - timedelta(days=days_map[RENEWED_FILTER])
        return cutoff <= dt <= today
    if RENEWED_FILTER == "custom" and SCHEDULE_FROM and SCHEDULE_TO:
        if not dt:
            return False
        s_dt = _parse_ddmmyyyy(SCHEDULE_FROM)
        e_dt = _parse_ddmmyyyy(SCHEDULE_TO)
        if s_dt and e_dt:
            return s_dt <= dt <= e_dt
    return True


# The app has both desktop and compact navigation. A hidden copy can precede
# the actual tab in the DOM; a visible count badge can also be part of its name.
_RENEWED_TAB_NAME = re.compile(rf"^\s*{re.escape(TAB_RENEWED)}(?:\s*\(?[0-9,]+\)?)?\s*$", re.I)
_RENEWED_FILTER_NAME = re.compile(r"^\s*Renewed In\b", re.I)


def _on_portal(page) -> bool:
    current = urllib.parse.urlsplit(page.url or "")
    expected = urllib.parse.urlsplit(PORTAL_URL)
    return (current.scheme, current.netloc) == (expected.scheme, expected.netloc)


def _on_renewals_page(page) -> bool:
    return _on_portal(page) and urllib.parse.urlsplit(page.url).path.rstrip("/") == PORTAL_RENEWAL_PATH


def _visible_control(page, name, timeout: int, roles=()):
    """Wait for a visible match, preferring actual interactive elements."""
    semantic = [page.get_by_role(role, name=name, exact=True) for role in roles]
    text = page.get_by_text(name, exact=True)
    combined = text
    for candidate in semantic:
        combined = candidate.or_(combined)
    combined.filter(visible=True).first.wait_for(state="visible", timeout=timeout)
    for candidate in [*semantic, text]:
        visible = candidate.filter(visible=True).first
        if visible.is_visible():
            return visible
    raise RuntimeError("The portal control disappeared before it could be used.")


def _dismiss_renewal_popups(page) -> None:
    """Dismiss explicit close controls on portal dialogs before opening a tab."""
    for _ in range(3):
        dialogs = page.locator(".MuiDialog-root, [role=dialog], [aria-modal=true]").filter(visible=True)
        close = dialogs.locator(
            "button[aria-label*='close' i], button:has(svg[data-testid*='Close'])"
        ).filter(visible=True).first
        if not close.is_visible():
            return
        close.click(timeout=2_000)
        # Allow the dialog's exit transition before looking for another popup.
        try:
            close.wait_for(state="hidden", timeout=2_000)
        except Exception:
            return


def _open_renewals_from_sidebar(page) -> None:
    if not _on_portal(page) or _is_login_page(page):
        raise RuntimeError("Portal login or navigation is not ready.")
    log("  Opening Renewals using the portal sidebar…")
    _visible_control(page, "Renewals", 12_000, ("link", "button")).click(timeout=5_000)


def _wait_for_renewed_view(page, timeout: int = 15_000) -> None:
    """Require positive evidence of the Renewed view, including on empty lists."""
    selected = page.get_by_role("tab", name=_RENEWED_TAB_NAME, selected=True)
    # MUI/other tabs can expose selection through their DOM state instead.
    marked = page.locator(
        "[aria-selected=true], [aria-current=page], [data-state=active], .Mui-selected"
    ).filter(has_text=_RENEWED_TAB_NAME)
    filters = page.get_by_text(_RENEWED_FILTER_NAME)
    cards = page.get_by_text("Current Policy Number", exact=True)
    selected.or_(marked).or_(filters).or_(cards).filter(visible=True).first.wait_for(
        state="visible", timeout=timeout
    )
    if not _on_renewals_page(page) or _is_login_page(page):
        raise RuntimeError("The portal did not stay on the Renewals page.")


def _open_renewed_tab(page) -> None:
    """Navigate, recover once, and never scrape an unconfirmed tab."""
    last_error = None
    for attempt in range(1, 3):
        if _stop_requested():
            raise RuntimeError("Stop requested before opening Renewed schedules.")
        stage = "open Renewals page"
        try:
            # The SPA may redirect to Home after a direct navigation. Recover
            # through the same real sidebar used by the normal renewal scraper.
            try:
                page.goto(f"{PORTAL_URL}{PORTAL_RENEWAL_PATH}", wait_until="domcontentloaded", timeout=30_000)
            except PlaywrightError:
                # A SPA redirect can abort goto even though the portal opened.
                if not _on_portal(page) and not _is_login_page(page):
                    raise
            _wait_for_portal_ready(page)
            if not _on_portal(page) or _is_login_page(page):
                raise RuntimeError("Portal login required. Sign in and retry.")
            _dismiss_renewal_popups(page)
            stage = "find Renewed tab"
            used_sidebar = not _on_renewals_page(page)
            if used_sidebar:
                _open_renewals_from_sidebar(page)
                _dismiss_renewal_popups(page)
            try:
                tab = _visible_control(page, _RENEWED_TAB_NAME, 12_000, ("tab", "button", "link"))
            except PlaywrightTimeout:
                if used_sidebar:
                    raise
                # The URL can already be /renewal while the SPA has not
                # rendered its tab strip. Re-enter via the sidebar once.
                _open_renewals_from_sidebar(page)
                _dismiss_renewal_popups(page)
                tab = _visible_control(page, _RENEWED_TAB_NAME, 12_000, ("tab", "button", "link"))
            if _stop_requested():
                raise RuntimeError("Stop requested before selecting Renewed schedules.")
            if not _on_renewals_page(page):
                raise RuntimeError("Renewed tab found outside the expected Renewals page.")
            stage = "select and confirm Renewed tab"
            _dismiss_renewal_popups(page)
            tab.click(timeout=5_000)
            _wait_for_renewed_view(page)
            log("✅ Renewed tab opened and confirmed.")
            return
        except PortalLoginRequired:
            chrome.save_snapshot(page, "renewed schedule login required")
            raise
        except Exception as exc:
            if _stop_requested():
                raise RuntimeError("Stop requested while opening Renewed schedules.") from exc
            last_error = exc
            # Do not log URLs with query parameters, page contents or customer data.
            log(f"⚠️ Renewed navigation attempt {attempt}/2 failed at '{stage}' ({type(exc).__name__}).")
    # Same local snapshot mechanism used by the health check, before Chrome closes.
    snapshot = chrome.save_snapshot(page, "renewed schedule navigation failed")
    hint = f" Local snapshot: {snapshot}." if snapshot else ""
    raise RuntimeError(
        "Could not open and confirm the Renewed tab after 2 attempts. "
        "Check the portal login and Renewals page, then retry." + hint
    ) from last_error


def _apply_renewed_filter(page) -> bool:
    _open_renewed_tab(page)

    label = FILTER_LABELS.get(RENEWED_FILTER, "Last 15 days")
    applied = False
    try:
        # Wide viewports expose the dropdown; compact ones have a Filters drawer.
        ri = page.get_by_text(_RENEWED_FILTER_NAME).filter(visible=True).first
        try:
            ri.wait_for(state="visible", timeout=2_000)
        except PlaywrightTimeout:
            _visible_control(page, "Filters", 5_000, ("button",)).click(timeout=5_000)
            ri.wait_for(state="visible", timeout=5_000)
        ri.click(timeout=3_000)

        _visible_control(page, label, 5_000, ("option", "button")).click(timeout=3_000)

        if RENEWED_FILTER == "custom" and SCHEDULE_FROM and SCHEDULE_TO:
            inputs = page.locator("input[type='date'], input[placeholder*='DD'], input[placeholder*='dd']")
            inputs = inputs.filter(visible=True)
            inputs.nth(0).wait_for(state="visible", timeout=5_000)
            inputs.nth(0).fill(SCHEDULE_FROM)
            inputs.nth(1).wait_for(state="visible", timeout=5_000)
            inputs.nth(1).fill(SCHEDULE_TO)
            time.sleep(0.4)

        apply_btn = page.get_by_role("button", name="Apply", exact=True).filter(visible=True).first
        if not apply_btn.is_visible():
            apply_btn = page.get_by_text("Apply", exact=True).filter(visible=True).first
        if apply_btn.is_visible():
            apply_btn.click(timeout=5_000)
        time.sleep(2.5)
        applied = True
        log(f"✅ Selected Renewed filter: {label}")
    except Exception as e:
        log(f"⚠️  Portal date filter could not be applied ({type(e).__name__}); "
            f"Python date window ({label}) will exclude out-of-range cards, but the list may be incomplete.")
    # The filter interaction itself can cause a redirect. Never extract the
    # upcoming list or an expired login page as a successful renewed scrape.
    try:
        _wait_for_renewed_view(page)
    except Exception as e:
        chrome.save_snapshot(page, "renewed schedule view lost after filter")
        raise RuntimeError("Renewed view was lost after filtering; no schedules will be read.") from e
    return applied


def _extract_visible_renewed_cards(page) -> list:
    """Read every visible card on the Renewed tab."""
    return page.evaluate("""
    () => {
        const out = [];
        const seen = new Set();
        const isVisible = el => el && el.getClientRects().length > 0;
        const multiRx = /Current\\s+Policy\\s+Number/gi;
        const navSkip = /^(?:Home|New Business|Existing Customers|Renewals|Claims|My Customer|Certificate of In\\.?|Certificate of Insurance|GMC Business|Business Reports|My Centre|Tools|Grow Your Business|Help & Support|More Information|Sell|Upcoming|Grace|Expired|Renewed|Sort|Renewed In|Tag|Product|Star Office|Filters|Search)$/i;

        for (const el of document.querySelectorAll('*')) {
            if (!isVisible(el) || el.children.length > 0) continue;
            const t = (el.textContent || '').replace(/\\u00a0/g, ' ').trim();
            if (!/^Current\\s+Policy\\s+Number$/i.test(t)) continue;

            let card = null;
            let cur = el.parentElement;
            for (let i = 0; i < 8; i++) {
                if (!cur) break;
                const ct = (cur.innerText || '').replace(/\\u00a0/g, ' ');
                const hits = ct.match(multiRx) || [];
                if (hits.length > 1) break;
                if (/Prev\\.?\\s*Policy\\s*Number/i.test(ct) && /Total\\s+Premium/i.test(ct)) {
                    card = cur;
                    break;
                }
                cur = cur.parentElement;
            }
            if (!card || seen.has(card)) continue;
            seen.add(card);

            const txt = (card.innerText || '').replace(/\\u00a0/g, ' ');
            const currM = txt.match(/Current\\s+Policy\\s+Number\\s*[\\n\\r\\t:]*\\s*([A-Za-z0-9\\/\\-]{8,30})/i);
            const prevM = txt.match(/Prev\\.?\\s*Policy\\s+Number\\s*[\\n\\r\\t:]*\\s*([A-Za-z0-9\\/\\-]{8,30})/i);
            const dateM = txt.match(/Policy\\s+Renewed\\s+Date\\s*[\\n\\r\\t:]*\\s*(\\d{1,2}[-/]\\d{1,2}[-/]\\d{4}|\\d{1,2}\\s+[A-Za-z]{3}\\s+\\d{4})/i);
            const sumM  = txt.match(/Sum\\s+Insured\\s*[\\n\\r\\t:]*\\s*(₹?\\s*[\\d,.]+(?:\\s*(?:Lakh|Lac|Crore|Cr))?)/i);
            const premM = txt.match(/Total\\s+Premium\\s*[\\n\\r\\t:]*\\s*(?:₹|Rs\\.?)?\\s*([0-9,]+(?:\\.\\d{1,2})?)/i);

            const lines = txt.split('\\n').map(l => l.trim()).filter(Boolean);
            let name = '', product = '';
            for (let i = 0; i < Math.min(lines.length, 10); i++) {
                const l = lines[i];
                if (/^(?:[A-Z]{2}|Full Payment|Active|Current Policy|Prev|Policy Renewed|Sum Insured|Total Premium)$/i.test(l)) continue;
                if (navSkip.test(l)) continue;
                if (/^[₹\\d,.\\s]+$/.test(l)) continue;
                if (!name && /^[A-Za-z]/.test(l) && l.length >= 3) {
                    name = l;
                    for (let j = i + 1; j < Math.min(lines.length, 12); j++) {
                        const nl = lines[j];
                        if (/^(?:Full Payment|Active|Current Policy|Prev)/i.test(nl)) break;
                        if (navSkip.test(nl)) continue;
                        if (/^[A-Za-z]/.test(nl) && nl.length >= 3) {
                            product = nl;
                            break;
                        }
                    }
                    break;
                }
            }
            if (currM && prevM) {
                out.push({
                    name: name,
                    product_type: product,
                    current_policy_no: currM[1].trim(),
                    prev_policy_no: prevM[1].trim(),
                    renewed_date: dateM ? dateM[1].trim() : '',
                    sum_insured_raw: sumM ? sumM[1].trim() : '',
                    premium: premM ? premM[1].trim() : '',
                });
            }
        }
        return out;
    }
    """)


def _parse_sum_digits(raw: str) -> str:
    s = _clean_str(raw).replace("₹", "").replace(",", "").strip().lower()
    if not s:
        return ""
    m = re.search(r"([\d.]+)\s*(lakh|lac|crore|cr)?", s)
    if not m:
        return ""
    val = float(m.group(1))
    unit = m.group(2) or ""
    if "crore" in unit or unit == "cr":
        val *= 10_000_000
    elif "lakh" in unit or "lac" in unit:
        val *= 100_000
    return str(int(round(val)))


def _scroll_cards_down(page) -> bool:
    return bool(page.evaluate("""
    () => {
        const beforeY = window.scrollY;
        window.scrollBy(0, 750);
        if (window.scrollY > beforeY + 5) return true;
        for (const el of document.querySelectorAll('div, main, section')) {
            if (el.scrollHeight > el.clientHeight + 40) {
                const oy = getComputedStyle(el).overflowY;
                if (oy === 'auto' || oy === 'scroll') {
                    const prev = el.scrollTop;
                    el.scrollTop = Math.min(el.scrollHeight, prev + 750);
                    if (el.scrollTop > prev + 5) return true;
                }
            }
        }
        return false;
    }
    """))


def _download_from_details_page(detail_page, prev_policy_no: str, final_path: str) -> tuple[bool, str]:
    """Open ATOM Pro /renewal/details?id=<prev_policy_no>&lj=&lt=renewed and click Policy Schedule.
    NEVER clicks tel: links (which trigger Chrome's 'Open Phone?' native dialog).
    Returns (downloaded_ok, detected_mobile)."""
    url = f"{RENEWED_DETAILS_URL}?id={urllib.parse.quote(prev_policy_no)}&lj=&lt=renewed&pn=&aa=&prn="
    detail_page.goto(url, wait_until="domcontentloaded", timeout=30_000)
    time.sleep(1.5)

    # Read mobile silently from any tel: href or Copy No. data without triggering OS 'Open Phone?' dialog
    mobile = ""
    try:
        href = detail_page.evaluate(
            "() => (document.querySelector(\"a[href^='tel:']\")?.getAttribute('href') || '')"
        ) or ""
        m = re.search(r"([6-9]\d{9})(?!\d)", href)
        if m:
            mobile = m.group(1)
    except Exception:
        pass

    try:
        sched_label = detail_page.get_by_text(BTN_POLICY_SCHEDULE, exact=True).filter(visible=True).first
        sched_label.wait_for(state="visible", timeout=12_000)
        sched_btn = detail_page.locator(
            f"xpath=//*[normalize-space()='{BTN_POLICY_SCHEDULE}']/ancestor::*[self::button or self::a or @role='button' or contains(@class,'cursor')][1]"
        ).filter(visible=True).first
        if not sched_btn.is_visible():
            sched_btn = sched_label
        sched_btn.scroll_into_view_if_needed(timeout=3_000)
        with detail_page.expect_download(timeout=30_000) as dl_info:
            sched_btn.click(timeout=5_000)
        _save_download_to_pdf(dl_info.value, final_path)
        return _is_valid_pdf(final_path), mobile
    except Exception as e:
        log(f"  ⚠️  View Details download failed for {prev_policy_no}: {e}")
        return False, mobile


def _parse_ddmmyyyy(s: str) -> Optional[date]:
    for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d", "%d-%b-%Y", "%d %b %Y", "%d %B %Y"):
        try:
            return datetime.strptime(_clean_str(s), fmt).date()
        except ValueError:
            pass
    return None


def _download_from_certificates_fallback(
    detail_page,
    search_value: str,
    expected_name: str,
    old_expiry: str,
    target_policy_no: str,
    final_path: str,
) -> tuple[bool, str]:
    """Fallback on /v1/certificates-of-issuance/: search by current_policy_no OR mobile,
    picking the card whose Policy Number == target_policy_no OR whose Policy Expiry Date
    is strictly in the next term (old_expiry + 300d .. +1150d)."""
    if not search_value:
        return False, ""
    detail_page.goto(CERTIFICATES_URL, wait_until="domcontentloaded", timeout=30_000)
    time.sleep(1.8)

    search_input = detail_page.locator("input[placeholder*='Search'], input[type='search'], input[type='text']").first
    search_input.wait_for(state="visible", timeout=10_000)
    search_input.fill(search_value)
    search_input.press("Enter")
    time.sleep(2.5)

    cards = detail_page.evaluate("""
    () => {
        const res = [];
        const seen = new Set();
        for (const el of document.querySelectorAll('*')) {
            if (el.children.length > 0) continue;
            const t = (el.textContent || '').trim();
            if (!/^Policy\\s+Expiry\\s+Date$/i.test(t)) continue;
            let card = null, cur = el.parentElement;
            for (let i = 0; i < 8; i++) {
                if (!cur) break;
                const ct = cur.innerText || '';
                if ((ct.match(/Policy\\s+Expiry\\s+Date/gi) || []).length > 1) break;
                if (/Policy\\s+Number/i.test(ct) && /Policy\\s+Schedule/i.test(ct)) card = cur;
                cur = cur.parentElement;
            }
            if (!card || seen.has(card)) continue;
            seen.add(card);
            const txt = card.innerText || '';
            const pm = txt.match(/Policy\\s+Number\\s*[\\n\\r\\t:]*\\s*([A-Za-z0-9\\/\\-]{8,30})/i);
            const em = txt.match(/Policy\\s+Expiry\\s+Date\\s*[\\n\\r\\t:]*\\s*(\\d{1,2}[/-]\\d{1,2}[/-]\\d{4})/i);
            res.push({
                index: res.length,
                policy_no: pm ? pm[1].trim() : '',
                expiry_date: em ? em[1].trim() : '',
                text: txt.slice(0, 400),
            });
        }
        return res;
    }
    """)
    if not cards:
        return False, ""

    old_dt = _parse_ddmmyyyy(old_expiry)
    name_words = {w for w in re.sub(r"[^A-Z ]", " ", expected_name.upper()).split() if len(w) >= 3}
    chosen = None
    if target_policy_no:
        chosen = next((c for c in cards if c["policy_no"] == target_policy_no), None)
    if not chosen and old_dt:
        min_exp = old_dt + timedelta(days=300)
        max_exp = old_dt + timedelta(days=1150)
        candidates = []
        for c in cards:
            cdt = _parse_ddmmyyyy(c["expiry_date"])
            if not cdt or not (min_exp <= cdt <= max_exp):
                continue
            card_up = c["text"].upper()
            overlap = sum(1 for w in name_words if w in card_up) if name_words else 1
            if overlap > 0:
                candidates.append((overlap, c))
        if candidates:
            candidates.sort(key=lambda x: -x[0])
            chosen = candidates[0][1]

    if not chosen:
        return False, ""

    try:
        card_loc = detail_page.locator(f"xpath=//*[contains(text(), '{chosen['policy_no']}')]/ancestor::div[contains(., '{BTN_POLICY_SCHEDULE}') and count(.//*[contains(text(), 'Policy Expiry Date')]) <= 1]").last
        sched_btn = card_loc.get_by_text(BTN_POLICY_SCHEDULE, exact=True).first
        sched_btn.scroll_into_view_if_needed(timeout=5_000)
        with detail_page.expect_download(timeout=30_000) as dl_info:
            sched_btn.click(timeout=5_000)
        _save_download_to_pdf(dl_info.value, final_path)
        return _is_valid_pdf(final_path), chosen["policy_no"]
    except Exception as e:
        log(f"  ⚠️  Certificate of Issuance download failed: {e}")
        return False, ""


def _retry_pdf_download(page, download):
    """At most two read-only attempts; stop or an expired login overrides retry."""
    info = ""
    for attempt in range(2):
        if _stop_requested():
            return False, info
        try:
            ok, found = download()
            if found:
                info = found
            if ok:
                return True, info
        except PlaywrightError:
            pass
        if _is_login_page(page):
            raise PortalLoginRequired("Portal login required while downloading a schedule.")
        if attempt == 0 and not _stop_requested():
            log("  ⚠️ Schedule PDF download did not complete — retrying once.")
            time.sleep(1)
    return False, info


def _emit_fetch_result(inspected, ready, downloaded, scan_complete):
    print("SR_RESULT " + json.dumps({"kind": "schedule_fetch", "inspected": inspected,
          "ready": ready, "downloaded": downloaded, "missing": inspected - ready,
          "scan_complete": scan_complete}), flush=True)


def fetch_schedules() -> bool:
    from playwright.sync_api import sync_playwright

    os.makedirs(SCHEDULES_DIR, exist_ok=True)
    log("Starting Chrome for Star Health portal (Renewed Schedules)…")
    processed = ready = downloaded = skipped_out_of_window = 0
    scan_complete = False
    saved_failure_snapshot = False

    try:
        chrome.launch("portal")
        with sync_playwright() as p:
            browser = None
            cdp_url = chrome.cdp_url("portal")
            for attempt in range(1, 16):
                try:
                    browser = p.chromium.connect_over_cdp(cdp_url)
                    break
                except Exception:
                    if attempt == 15:
                        raise
                    time.sleep(2)

            ctx = browser.contexts[0] if browser.contexts else browser.new_context()
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            try:
                page.context.new_cdp_session(page).send("Emulation.setFocusEmulationEnabled", {"enabled": True})
            except Exception:
                pass

            detail_page = None
            try:
                if SCHEDULE_FALLBACK_LIST:
                    # Keep the certificate lookup flow independent of Renewed-tab navigation.
                    page.goto(f"{PORTAL_URL}{PORTAL_RENEWAL_PATH}", wait_until="domcontentloaded", timeout=60_000)
                    _wait_for_portal_ready(page)
                    if PORTAL_RENEWAL_PATH not in (page.url or ""):
                        page.goto(f"{PORTAL_URL}{PORTAL_RENEWAL_PATH}", wait_until="domcontentloaded", timeout=60_000)
                        time.sleep(2)
                    detail_page = ctx.new_page()
                    fallback_items = json.loads(SCHEDULE_FALLBACK_LIST)
                    for item in fallback_items:
                        if _stop_requested():
                            break
                        processed += 1
                        prev_pno = _clean_str(item.get("policy_no", ""))
                        mob = book.ten_digits(item.get("mobile", ""))
                        if not mob:
                            log(f"  ⏭  {item.get('name', prev_pno)} — no mobile number for fallback search")
                            continue
                        target_name = _schedule_filename(item.get("name", "Customer"), item.get("product_type", ""), prev_pno)
                        final_path = os.path.join(SCHEDULES_DIR, target_name)
                        ok, new_pno = _retry_pdf_download(detail_page, lambda: _download_from_certificates_fallback(
                            detail_page, mob, item.get("name", ""), item.get("expiry_date", ""), item.get("renewed_by", ""), final_path
                        ))
                        if ok:
                            period = book.extract_schedule_period(final_path)
                            c_db = book.connect(BOOK_DB)
                            try:
                                book.record_renewed_policy(
                                    c_db, prev_pno, current_policy_no=new_pno, name=item.get("name", ""),
                                    product=item.get("product_type", ""), sum_insured=item.get("sum_insured", ""),
                                    premium=item.get("premium", ""), mobile=mob, schedule_pdf_path=final_path,
                                    from_date=period["from_date"], to_date=period["to_date"],
                                )
                            finally:
                                c_db.close()
                            downloaded += 1
                            ready += 1
                            log(f"  ✅ Downloaded via Certificate of Insurance: {target_name}")
                        elif not saved_failure_snapshot and not _stop_requested():
                            chrome.save_snapshot(detail_page, "certificate schedule download failed")
                            saved_failure_snapshot = True
                        _emit_fetch_result(processed, ready, downloaded, False)
                    scan_complete = not _stop_requested() and processed == len(fallback_items)
                    return scan_complete and ready == processed

                # Do not open another foreground tab before the list is ready.
                filter_applied = _apply_renewed_filter(page)
                detail_page = ctx.new_page()
                seen_keys = set()
                stale_rounds = 0

                while stale_rounds < 4:
                    if _stop_requested():
                        log("🛑 Stop requested — ending schedule fetch cleanly.")
                        break
                    # A redirect during a long run is not an empty result.
                    if not _on_renewals_page(page) or _is_login_page(page):
                        chrome.save_snapshot(page, "renewed schedule navigation lost")
                        raise RuntimeError("Renewals page was lost during schedule fetch; retry after signing in.")
                    cards = _extract_visible_renewed_cards(page)
                    added_this_round = 0

                    for c in cards:
                        if _stop_requested():
                            break
                        prev_pno = _clean_str(c.get("prev_policy_no", ""))
                        curr_pno = _clean_str(c.get("current_policy_no", ""))
                        key = prev_pno or curr_pno
                        if not key or key in seen_keys:
                            continue
                        seen_keys.add(key)
                        added_this_round += 1

                        if not _in_renewed_window(c.get("renewed_date", "")):
                            skipped_out_of_window += 1
                            continue

                        processed += 1
                        c_db = book.connect(BOOK_DB)
                        try:
                            existing = c_db.execute(
                                "SELECT mobile, schedule_pdf_path FROM policies WHERE policy_no=?",
                                (prev_pno,),
                            ).fetchone() if prev_pno else None
                            known_mobile = existing["mobile"] if existing else ""
                            known_pdf = existing["schedule_pdf_path"] if (existing and "schedule_pdf_path" in existing.keys()) else ""
                        finally:
                            c_db.close()

                        sum_digits = _parse_sum_digits(c.get("sum_insured_raw", ""))
                        prem_digits = format_inr(c.get("premium")).replace(",", "")
                        fname = _schedule_filename(c.get("name", "Customer"), c.get("product_type", ""), curr_pno or prev_pno)
                        final_path = os.path.join(SCHEDULES_DIR, fname)

                        if known_pdf and _is_valid_pdf(known_pdf) and not FORCE_REDOWNLOAD:
                            final_path = known_pdf
                            ok = True
                            log(f"  ⏭  [{processed}] {c['name']} ({prev_pno} → {curr_pno}) — Schedule already saved")
                        elif _is_valid_pdf(final_path) and not FORCE_REDOWNLOAD:
                            ok = True
                            log(f"  ⏭  [{processed}] {c['name']} ({prev_pno} → {curr_pno}) — Reusing saved PDF")
                        else:
                            log(f"  ▶ [{processed}] {c['name']} ({prev_pno} → {curr_pno}, renewed {c.get('renewed_date', '')})")
                            ok, mob_found = _retry_pdf_download(
                                detail_page, lambda: _download_from_details_page(detail_page, prev_pno, final_path)
                            )
                            if mob_found and not known_mobile:
                                known_mobile = mob_found
                            if ok:
                                downloaded += 1
                                log(f"  ✅ Saved Schedule PDF: {fname}")
                            elif not saved_failure_snapshot and not _stop_requested():
                                chrome.save_snapshot(detail_page, "policy schedule download failed")
                                saved_failure_snapshot = True

                        period = book.extract_schedule_period(final_path) if ok else {"from_date": "", "to_date": ""}
                        c_db = book.connect(BOOK_DB)
                        try:
                            book.record_renewed_policy(
                                c_db,
                                prev_policy_no=prev_pno,
                                current_policy_no=curr_pno,
                                renewed_date=c.get("renewed_date", ""),
                                name=c.get("name", ""),
                                product=c.get("product_type", ""),
                                sum_insured=sum_digits,
                                premium=prem_digits,
                                mobile=known_mobile,
                                schedule_pdf_path=final_path if ok else "",
                                from_date=period["from_date"],
                                to_date=period["to_date"],
                            )
                        finally:
                            c_db.close()
                        if ok:
                            ready += 1
                        _emit_fetch_result(processed, ready, downloaded, False)

                    if added_this_round > 0:
                        stale_rounds = 0
                    else:
                        stale_rounds += 1
                    if not _scroll_cards_down(page):
                        stale_rounds += 1
                    time.sleep(1.0)
                scan_complete = bool(filter_applied) and not _stop_requested() and stale_rounds >= 4
            finally:
                try:
                    if detail_page is not None:
                        detail_page.close()
                except Exception:
                    pass
                try:
                    browser.close()
                except Exception:
                    pass
    finally:
        _emit_fetch_result(processed, ready, downloaded, scan_complete)
        try:
            chrome.stop("portal")
        except Exception:
            pass

    if skipped_out_of_window:
        log(f"ℹ️  Skipped {skipped_out_of_window} card(s) outside {FILTER_LABELS.get(RENEWED_FILTER, RENEWED_FILTER)} window.")
    complete = scan_complete and ready == processed
    log(f"\n{'✅' if complete else '⚠️'} Renewed Schedules: {ready}/{processed} inspected PDF(s) ready, {downloaded} newly downloaded."
        + ("" if scan_complete else " Portal list may be incomplete."))
    return complete


def _fmt_plan_name(product: str) -> str:
    p = _clean_str(product)
    if not p:
        return "Star Health Insurance"
    return p.title() if p.isupper() else p


def _fmt_person_name(name: str) -> str:
    return re.sub(r"[\s\-–,.]+$", "", _clean_str(name or "Customer")).title() or "Valued Customer"


def _number_emoji(n: int) -> str:
    return f"{n}\ufe0f\u20e3" if 1 <= n <= 9 else f"{n}."


def _renewed_sort_key(job: dict):
    dt = _parse_ddmmyyyy(job.get("renewed_date", "") or job.get("to_date", ""))
    return (dt or date.max, _display_policy_no(job.get("current_policy_no") or job.get("policy_no") or ""))


def group_schedule_jobs(jobs: list, max_per_message: int = 5) -> list:
    """Group renewed schedule jobs sharing a valid 10-digit mobile number together,
    chunked to at most `max_per_message` policies per WhatsApp message.
    Returns list of tuples: (part_jobs, part, parts, total_in_number)."""
    groups = {}
    for idx, job in enumerate(jobs):
        mob10 = book.ten_digits(job.get("mobile", ""))
        key = mob10 if mob10 else f"row-{idx}"
        groups.setdefault(key, []).append(job)

    out = []
    cap = max(1, int(max_per_message or 5))
    for g in groups.values():
        g_sorted = sorted(g, key=_renewed_sort_key)
        count = -(-len(g_sorted) // cap)
        size, extra = divmod(len(g_sorted), count)
        start = 0
        parts = []
        for _ in range(count):
            end = start + size + (1 if extra > 0 else 0)
            if extra > 0:
                extra -= 1
            parts.append(g_sorted[start:end])
            start = end
        for part_num, part_jobs in enumerate(parts, 1):
            out.append((part_jobs, part_num, len(parts), len(g_sorted)))
    return out


def build_schedule_message(job: dict, advisor_name: str = "", advisor_company: str = "") -> str:
    """Renewal can precede the new policy period."""
    name = _fmt_person_name(job.get("name"))
    lines = ["✅ *Star Health | Renewal Successful*", "",
             f"Hi {name}, your policy has been successfully renewed.", ""]
    if _clean_str(job.get("product_type")):
        lines.append(f"📋 Plan: {_fmt_plan_name(job['product_type'])}")
    start, end = (_fmt_nice_date(job.get(k, "")) for k in ("from_date", "to_date"))
    renewed = _fmt_nice_date(job.get("renewed_date", ""))
    if start and end:
        lines.append(f"📅 Validity: {start} – {end}")
    elif renewed:
        lines.append(f"📅 Renewed on: {renewed}")
    paid = format_inr(job.get("premium"))
    if paid:
        lines.append(f"💰 Premium paid: *₹{paid}*")
    cover = _schedule_cover(job)
    if cover:
        lines.append(f"🛡️ Total cover: *₹{cover}*")
    lines.extend(["", "📎 Your renewed policy document is attached. Please save it for future reference.",
                  "", "Thank you for your continued trust. 🙏", "", f"*{advisor_name or ADVISOR_NAME}*"])
    return "\n".join(lines)


def _schedule_cover(job):
    base = rupees(job.get("sum_insured"))
    bonus = rupees(job.get("cumulative_bonus") or 0)
    return format_inr(base + bonus) if base and bonus is not None else ""


def _schedule_policy_title(job: dict, one_person: bool) -> str:
    plan = _fmt_plan_name(job.get("product_type", ""))
    if one_person:
        return plan
    return f"{_fmt_person_name(job.get('name', 'Customer'))} — {plan}"


def build_family_schedule_message(
    jobs: list,
    advisor_name: str = "",
    advisor_company: str = "",
    part: int = 1,
    parts: int = 1,
    total: int = 0,
) -> str:
    """Crisp combined caption for 2+ renewed policies sharing a WhatsApp number (<= 1024 chars)."""
    if len(jobs) == 1:
        return build_schedule_message(jobs[0], advisor_name, advisor_company)

    adv_name = _clean_str(advisor_name) or ADVISOR_NAME
    names = {_fmt_person_name(j.get("name", "Customer")) for j in jobs}
    one_person = len(names) == 1
    greeting = f"Namaste *{next(iter(names))}* 🙏" if one_person else "Namaste 🙏"
    total_cnt = total or len(jobs)
    intro = "📎 Your renewed policy documents are being sent in this chat."
    sig = f"*{adv_name}*"

    for style in ("full", "short", "shortest"):
        blocks = []
        for n, job in enumerate(jobs, 1):
            title = _schedule_policy_title(job, one_person)
            pol_disp = _display_policy_no(job.get("current_policy_no") or job.get("policy_no") or "")
            from_s = _fmt_nice_date(job.get("from_date", ""))
            to_s = _fmt_nice_date(job.get("to_date", ""))
            ren_s = _fmt_nice_date(job.get("renewed_date", ""))
            date_disp = f"{from_s} → {to_s}" if (from_s and to_s) else ren_s
            prem_digits = format_inr(job.get("premium"))
            prem_disp = f"₹{prem_digits}" if prem_digits else ""
            cover = _schedule_cover(job)
            cov_disp = f"₹{cover}" if cover else ""

            if style == "full":
                top_meta = [f"🆕 *{pol_disp}*"]
                if date_disp:
                    top_meta.append(f"📅 *{date_disp}*")
                lines = [f"{_number_emoji(n)} *{title}*", "> " + " · ".join(top_meta)]
                money_parts = []
                if prem_disp:
                    money_parts.append(f"💰 Paid *{prem_disp}*")
                if cov_disp:
                    money_parts.append(f"🛡️ Cover *{cov_disp}*")
                if money_parts:
                    lines.append("> " + " · ".join(money_parts))
            elif style == "short":
                meta = [f"*{pol_disp}*"]
                if prem_disp:
                    meta.append(f"Paid {prem_disp}")
                if date_disp:
                    meta.append(date_disp)
                lines = [f"{_number_emoji(n)} *{title}*", "> " + " · ".join(meta)]
            else:
                lines = [f"{_number_emoji(n)} *{_fmt_person_name(job.get('name', ''))[:30]}* · {pol_disp}" + (f" · Paid {prem_disp}" if prem_disp else "")]
            blocks.append("\n".join(lines))

        body = ("\n\n" if style == "full" else "\n").join(blocks)
        part_note = f"\n\n_Part {part} of {parts} — {total_cnt} policies total._" if parts > 1 else ""
        text = (
            f"✅ *Star Health | {total_cnt} Policies Renewed*\n\n"
            f"{greeting}\n"
            f"{intro}\n\n"
            f"{body}{part_note}\n\n"
            f"Please save the PDFs. Thank you for your continued trust. 🙏\n\n"
            f"{sig}"
        )
        if len(text) <= 1024:
            return text
    return text[:1020] + "…"


def build_schedule_attachment_label(n: int, total: int, job: dict, one_person: bool) -> str:
    """Caption for Policy Schedule #2, #3… sent in the same WhatsApp chat."""
    pol_disp = _display_policy_no(job.get("current_policy_no") or job.get("policy_no") or "")
    prem_digits = format_inr(job.get("premium"))
    prem_part = f" · Paid ₹{prem_digits}" if prem_digits else ""
    return (
        f"📎 *Policy Schedule {n} of {total}*\n"
        f"{_number_emoji(n)} *{_schedule_policy_title(job, one_person)}*\n"
        f"No: *{pol_disp}*{prem_part}"
    )


def send_schedules() -> bool:
    import phase2_whatsapp as wa
    from playwright.sync_api import sync_playwright

    try:
        with open(SCHEDULE_JOBS, encoding="utf-8") as f:
            jobs = json.load(f)
    except (OSError, ValueError):
        log("❌ No schedule jobs found to send.")
        return False
    if not jobs:
        log("✅ No Policy Schedules selected to send.")
        return True
    if wa.SAFE_TEST_MODE and not wa._valid_phone(wa.TEST_NUMBER):
        log("❌ Test mode is on but no valid test number is set — nothing was sent.")
        return False
    if wa.SAFE_TEST_MODE:
        log(f"🟡 TEST MODE — every Policy Schedule goes to {wa.TEST_NUMBER}; nothing is marked sent.")

    # Filter out jobs missing PDF, invalid phone, or already sent (unless FORCE_RESEND / TEST_MODE)
    chk_conn = book.connect(BOOK_DB)
    try:
        already_map = {}
        if not FORCE_RESEND and not wa.SAFE_TEST_MODE:
            for r in chk_conn.execute("SELECT policy_no, renewed_by, schedule_sent_at FROM policies WHERE schedule_sent_at != ''").fetchall():
                if r["policy_no"]:
                    already_map[r["policy_no"]] = r["schedule_sent_at"]
                if r["renewed_by"]:
                    already_map[r["renewed_by"]] = r["schedule_sent_at"]
    finally:
        chk_conn.close()

    ready_jobs = []
    already_sent = 0
    sent = 0

    def report():
        print("SR_RESULT " + json.dumps({"kind": "schedule_send", "selected": len(jobs),
              "sent": sent, "already_sent": already_sent, "not_sent": len(jobs) - sent - already_sent,
              "test_mode": bool(wa.SAFE_TEST_MODE or wa.DRY_RUN_WHATSAPP)}), flush=True)

    for job in jobs:
        pno_key = _clean_str(job.get("policy_no", ""))
        curr_key = _clean_str(job.get("current_policy_no", ""))
        sent_when = already_map.get(pno_key) or already_map.get(curr_key) or ""
        if sent_when and not FORCE_RESEND and not wa.SAFE_TEST_MODE:
            log(f"  ⏭  {job.get('name', '?')} — already sent on {sent_when}, skipping duplicate send")
            already_sent += 1
            continue
        pdf_path = _clean_str(job.get("schedule_pdf_path", ""))
        if not _is_valid_pdf(pdf_path):
            log(f"  ⏭  {job.get('name', '?')} — missing Policy Schedule PDF, skipping")
            continue
        raw_mobile = _clean_str(job.get("mobile", ""))
        if not wa._valid_phone(wa._normalise_phone(raw_mobile) if raw_mobile else ""):
            if not wa.SAFE_TEST_MODE:
                log(f"  ⏭  {job.get('name', '?')} — no valid mobile number, skipping")
                continue
        ready_jobs.append(job)

    report()
    if not ready_jobs:
        log("No valid Policy Schedules ready to send.")
        return already_sent == len(jobs)

    max_per_msg = getattr(wa, "MAX_PER_MESSAGE", 5)
    groups = group_schedule_jobs(ready_jobs, max_per_message=max_per_msg)
    if len(groups) < len(ready_jobs):
        log(f"📦 {len(ready_jobs)} Policy Schedule(s) grouped into {len(groups)} WhatsApp conversation(s) — policies sharing a number are sent together.")

    log("Starting Chrome for WhatsApp Web (Policy Schedules)…")
    fails = 0
    try:
        chrome.launch("whatsapp")
        with sync_playwright() as p:
            browser, page = wa._connect_with_retry(p, chrome.cdp_url("whatsapp"), max_attempts=3)
            page.goto(wa.WHATSAPP_URL, wait_until="domcontentloaded", timeout=120_000)
            time.sleep(3)
            if not wa._wait_for_whatsapp_ready(page, max_wait_seconds=600) or not wa._preflight_check(page):
                wa._print_whatsapp_load_error()
                raise RuntimeError("WhatsApp Web did not load")
            log("✅ WhatsApp Web ready.")
            time.sleep(3)
            wa._dismiss_popups(page)
            problem = wa._self_check(page)
            if problem:
                raise RuntimeError(f"WhatsApp self-check failed: {problem}")

            conn = book.connect(BOOK_DB)
            try:
                for gi, (part_jobs, part, parts, total_in_grp) in enumerate(groups):
                    if _stop_requested():
                        log("🛑 Stop requested — stopping Policy Schedule sends.")
                        break

                    first = part_jobs[0]
                    raw_mobile = _clean_str(first.get("mobile", ""))
                    phone = wa._normalise_phone(wa.TEST_NUMBER if wa.SAFE_TEST_MODE else raw_mobile)
                    if wa.SAFE_TEST_MODE:
                        log(f"  🟡 [SAFE TEST] Redirecting {len(part_jobs)} policy(s) → {wa.TEST_NUMBER}")

                    if len(part_jobs) == 1:
                        log(f"\n→ [{gi+1}/{len(groups)}] {first.get('name')} ({phone}) — Policy {_display_policy_no(first.get('current_policy_no') or first.get('policy_no') or '')}")
                        msg = build_schedule_message(first)
                    else:
                        log(f"\n→ [{gi+1}/{len(groups)}] {raw_mobile or phone} — {len(part_jobs)} Policy Schedules together (combined chat)")
                        msg = build_family_schedule_message(part_jobs, part=part, parts=parts, total=total_in_grp)

                    wa._dismiss_popups(page)
                    first_pdf = _clean_str(first.get("schedule_pdf_path", ""))
                    if wa.DRY_RUN_WHATSAPP:
                        status, reason = "Sent", ""
                    else:
                        try:
                            status, reason = wa._send_whatsapp_message(page, phone, msg, first_pdf)
                        except Exception as e:
                            wa._reset_ui(page)
                            status, reason = "Failed", f"unexpected error ({e})"

                    if status != "Sent":
                        fails += 1
                        log(f"  ⚠️  {first.get('name')} — {status}{': ' + reason if reason else ''}")
                        if len(part_jobs) > 1:
                            log(f"  ⏭  Skipped remaining {len(part_jobs) - 1} policy schedule(s) in this group since first message did not send.")
                        if fails >= MAX_FAILS_IN_A_ROW:
                            log(f"❌ {MAX_FAILS_IN_A_ROW} sends failed in a row — stopping.")
                            break
                    else:
                        sent += 1
                        fails = 0
                        if not (wa.SAFE_TEST_MODE or wa.DRY_RUN_WHATSAPP):
                            book.mark_schedule_sent(conn, first.get("policy_no") or first.get("current_policy_no") or "")
                        log(f"  ✅ Sent Policy Schedule (1/{len(part_jobs)}) to {first.get('name')}")

                        if len(part_jobs) > 1:
                            one_person = len({_fmt_person_name(j.get("name", "Customer")) for j in part_jobs}) == 1
                            for n, nxt in enumerate(part_jobs[1:], 2):
                                if _stop_requested():
                                    break
                                time.sleep(random.uniform(1, 2))
                                nxt_pdf = _clean_str(nxt.get("schedule_pdf_path", ""))
                                cap = build_schedule_attachment_label(n, len(part_jobs), nxt, one_person)
                                if wa.DRY_RUN_WHATSAPP:
                                    s2, r2 = "Sent", ""
                                else:
                                    try:
                                        s2, r2 = wa._send_pdf_with_caption(page, nxt_pdf, cap)
                                    except Exception as e:
                                        wa._reset_ui(page)
                                        s2, r2 = "Failed", f"unexpected error ({e})"
                                if s2 == "Sent":
                                    sent += 1
                                    if not (wa.SAFE_TEST_MODE or wa.DRY_RUN_WHATSAPP):
                                        book.mark_schedule_sent(conn, nxt.get("policy_no") or nxt.get("current_policy_no") or "")
                                    log(f"  ✅ Sent Policy Schedule ({n}/{len(part_jobs)}) to {nxt.get('name')}")
                                else:
                                    log(f"  ⚠️  Policy Schedule {n}/{len(part_jobs)} ({nxt.get('name')}) failed: {r2 or s2}")
                                    break

                    report()
                    if gi < len(groups) - 1:
                        time.sleep(random.uniform(*wa.SEND_DELAY_SECONDS))
            finally:
                conn.close()
                try:
                    browser.close()
                except Exception:
                    pass
    finally:
        report()
        try:
            chrome.stop("whatsapp")
        except Exception:
            pass

    log(f"\n📄 Policy Schedules sent: {sent} / {len(ready_jobs)} across {len(groups)} WhatsApp group(s).")
    return sent + already_sent == len(jobs)


if __name__ == "__main__":
    if SCHEDULE_ACTION == "send":
        ok = send_schedules()
    else:
        ok = fetch_schedules()
    sys.exit(0 if ok else 1)
