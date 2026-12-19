"""
phase1_scraper.py
─────────────────
Logs into atompro.starhealth.in using an existing Chrome profile,
scrapes all upcoming renewals, downloads + renames each PDF, and
saves everything to renewals.csv.

Run:
    python3 phase1_scraper.py

Modes (set via RENEWAL_MODE env var, defaults to "notice"):
    notice    → full scrape: name, policy, expiry, mobile, PDF download
    reminder  → fast re-scrape: name, policy, expiry, mobile only (no PDF download).
                Used to find out who is STILL pending (Star Health drops customers
                from the list once they've paid), so reminders only go to people
                who genuinely still need one.
    grace     → Grace tab scrape: card data + grace expiry + mobile, whole tab
                (date range ignored), no PDF, no WhatsApp.
    book      → customer book: everything a notice scrape reads (mobile, PDF,
                date of birth) but nothing is marked to send — the backend saves
                it into the customer book (RENEWALS_CSV points at its own file).
"""

import csv
import os
import re
import sys
import time
import signal
from typing import Optional, List
from datetime import datetime, timezone

import pandas as pd
from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

from config import (
    BASE_DIR, DOWNLOADS_DIR, CSV_PATH, STOP_FLAG,
)
import browser as chrome  # shared Chrome launcher (browser.py)
from fileutil import safe_replace  # Windows: retry if the dashboard is reading the file
from sites import (  # everything specific to the portal's pages — the one file to update when it changes
    PORTAL_URL, PORTAL_RENEWAL_PATH, PORTAL_LOGIN_HINTS, PORTAL_TOKEN_COOKIE,
    CARD_POLICY_LABEL, CARD_EXPIRY_LABEL, CARD_PREMIUM_LABEL, CARD_GRACE_LABEL, CARD_SUM_INSURED_LABEL,
    TAB_UPCOMING, TAB_GRACE, MENU_CALL, MENU_DOWNLOAD_NOTICE, MENU_VIEW_INSURED, MEMBERS_RELATION_LABEL,
    FILTER_EXPIRY_IN, FILTER_CUSTOM_DATE,
)


# Let the backend's terminate() unwind through `finally` so Chrome is closed.
signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))

# ── Mode flags ─────────────────────────────────────────────────────────────────
# notice  → full run: card data, mobile, DOB, PDF download
# reminder → fast:   card data, mobile only — no DOB, no PDF
# grace   → grace tab scrape: card data, mobile — no DOB, no PDF, no date filter
#            (grace tab ••• menu does not expose View Insured Details for lapsed policies)
RENEWAL_MODE  = os.environ.get("RENEWAL_MODE", "notice").strip().lower()
SKIP_DOWNLOAD = (RENEWAL_MODE in ("reminder", "grace"))  # no PDF in reminder or grace
SKIP_DOB      = (RENEWAL_MODE in ("reminder", "grace"))  # DOB only in notice / book mode
IS_GRACE      = (RENEWAL_MODE == "grace")


def get_monthly_downloads_dir(expiry_date: str = "") -> str:
    """
    downloads/<Month Year>/ for the policy's renewal (expiry) month, so each
    folder holds that month's renewal notices — a 5 Nov renewal scraped on
    28 Oct goes in "November 2026". Falls back to the current month if the
    expiry date can't be read. Creates the folder if needed.
    """
    try:
        month = datetime.strptime(expiry_date.strip(), "%d-%m-%Y")
    except ValueError:
        month = datetime.now()
    path = os.path.join(DOWNLOADS_DIR, month.strftime("%B %Y"))  # "November 2026"
    os.makedirs(path, exist_ok=True)
    return path


def _parse_sum_insured(raw: str) -> int:
    """Convert sum insured text to integer number."""
    if not raw:
        return 0
    raw = raw.replace("₹", "").replace(",", "").strip().lower()
    try:
        if "crore" in raw or "cr" in raw:
            num = float(raw.replace("crore","").replace("cr","").strip())
            return int(num * 10000000)
        elif "lakh" in raw or "lac" in raw:
            num = float(raw.replace("lakh","").replace("lac","").strip())
            return int(num * 100000)
        else:
            return int(float(raw))
    except:
        return 0


# ─────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────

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


def _display_name(name: str) -> str:
    """'VENKAT REDDY .' → 'Venkat Reddy' — clean up shouting/punctuation."""
    name = re.sub(r"[\s\-–,.]+$", "", (name or "").strip())
    return name.title() if name.isupper() else name


def _indian_number(raw) -> str:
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


# Product name to short-form mapping (standardized Star Health insurance plans)
PRODUCT_SHORT_FORMS = {
    # User specified
    "family health optima": "fho",
    "health assure": "ha",
    "super surplus": "ss",
    "super star": "s.star",
    "comprehensive": "comp",
    "senior citizen red carpet": "SC",
    "personal accidental care": "PA",
    "family accidental care": "FPA",
    # Additional Star Health products
    "women care": "WC",
    "mediclassic": "MC",
    "young star": "YS",
    "cardiac care": "CC",
    "diabetes safe": "DS",
    "cancer care": "Cancer",
    "special care": "Special",
    "health premier": "Premier",
    "star premier": "Premier",
    "hospital cash": "HC",
    "arogya sanjeevani": "AS",
    "micro insurance": "Micro",
}


def get_product_short_form(product_type: str) -> str:
    """Convert a Star Health product name to its standard concise short-form."""
    if not product_type:
        return ""
    p = str(product_type).lower().replace("&", "and").replace("-", " ").strip()

    # Priority keyword matchers
    if "family health optima" in p or "optima" in p:
        return "fho"
    if "assure" in p:
        return "ha"
    if "super surplus" in p or "surplus" in p:
        return "ss"
    if "super star" in p or "superstar" in p:
        return "s.star"
    if "comprehensive" in p:
        return "comp"
    if "red carpet" in p or "senior citizen" in p:
        return "SC"
    if "family accident" in p or "family accidental" in p or "fpa" in p:
        return "FPA"
    if "accident" in p or "accidental" in p or "pa" in p:
        return "PA"
    if "women care" in p or "womencare" in p:
        return "WC"
    if "mediclassic" in p:
        return "MC"
    if "young star" in p:
        return "YS"
    if "cardiac" in p:
        return "CC"
    if "diabetes" in p:
        return "DS"
    if "cancer" in p:
        return "Cancer"
    if "special care" in p:
        return "Special"
    if "premier" in p:
        return "Premier"
    if "hospital cash" in p:
        return "HC"
    if "arogya sanjeevani" in p:
        return "AS"
    if "micro" in p:
        return "Micro"

    # Token-based fallback
    words = [w for w in p.split() if w not in ("insurance", "policy", "plan", "star", "health", "care")]
    if words:
        return "".join(w[0].upper() for w in words[:3])
    return ""


def generate_pdf_filename(name: str, product_type: str, policy_no: str) -> str:
    """Generate customer notice PDF filename: <Customer Name> (<shortform>) <PolicyNo>.pdf"""
    clean_name = sanitize_filename(_display_name(name))
    clean_policy = _clean_str(policy_no)
    short_form = get_product_short_form(product_type)
    if short_form:
        return f"{clean_name} ({short_form}) {clean_policy}.pdf"
    return f"{clean_name} {clean_policy}.pdf"


def sanitize_filename(text: str) -> str:
    """Remove characters unsafe for filenames."""
    return re.sub(r'[\\/*?:"<>|]', "_", text).strip()


def log(msg: str):
    ts = datetime.now().strftime("%H:%M:%S")
    print(f"[{ts}] {msg}")


# ─────────────────────────────────────────────────────────────
# CSV helpers
# ─────────────────────────────────────────────────────────────

COLUMNS = [
    "sl_no",          # auto-increment row number
    "name",
    "expiry_date",
    "grace_expiry",   # DD-MM-YYYY — grace tab only; empty in notice/reminder
    "premium",
    "addon_premium",
    "cumulative_bonus",
    "mobile",
    "product_type",
    "sum_insured",    # e.g. 1000000
    "policy_no",
    "dob",            # DD/MM/YYYY
    "pdf_path",
    "notice_sent",
    "reminder_sent",
    "send_whatsapp",
    "send_status",    # Sent / Not on WhatsApp / No mobile / PDF failed / Failed: … (filled by phase 2)
    "sent_at",        # DD-MM-YYYY HH:MM of the send attempt
    "scraped_at", "portal_run_at", "portal_seen_at", "reminder_from", "reminder_to",
]

# Backward-compat: old CSVs used "whatsapp_sent" instead of "notice_sent"
LEGACY_COLUMN_MAP = {"whatsapp_sent": "notice_sent"}


def load_csv() -> pd.DataFrame:
    if os.path.exists(CSV_PATH) and os.path.getsize(CSV_PATH) > 0:
        try:
            df = pd.read_csv(CSV_PATH, dtype=str)
        except pd.errors.EmptyDataError:
            log(f"  ⚠️  {CSV_PATH} exists but has no data — starting fresh.")
            return pd.DataFrame(columns=COLUMNS)
        # Migrate legacy column name if present
        for old, new in LEGACY_COLUMN_MAP.items():
            if old in df.columns and new not in df.columns:
                df = df.rename(columns={old: new})
        # Remove sum_insured_raw column if present
        if "sum_insured_raw" in df.columns:
            df = df.drop(columns=["sum_insured_raw"])
        # Ensure all expected columns exist and are sanitized
        for col in COLUMNS:
            if col not in df.columns:
                df[col] = ""
            else:
                df[col] = df[col].apply(_clean_str)
        return df
    return pd.DataFrame(columns=COLUMNS)


def save_csv_safe(df: pd.DataFrame, path: str):
    """Atomically write dataframe to CSV."""
    tmp_path = f"{path}.tmp"
    clean_df = df.copy()
    for col in clean_df.columns:
        clean_df[col] = clean_df[col].apply(_clean_str)
    clean_df.to_csv(tmp_path, index=False)
    safe_replace(tmp_path, path)


def save_csv(df: pd.DataFrame):
    df = df.copy()
    if "sum_insured_raw" in df.columns:
        df = df.drop(columns=["sum_insured_raw"])
    df["sl_no"] = range(1, len(df) + 1)
    # Reorder columns — only include columns that exist
    ordered = [c for c in COLUMNS if c in df.columns]
    remaining = [c for c in df.columns if c not in COLUMNS]
    df = df[ordered + remaining]
    save_csv_safe(df, CSV_PATH)
    log(f"CSV saved → {CSV_PATH}  ({len(df)} records)")


def upsert_row(df: pd.DataFrame, row: dict) -> pd.DataFrame:
    """Add row or update existing by policy_no."""
    clean_pol = _clean_str(row.get("policy_no", ""))
    mask = df["policy_no"].apply(_clean_str) == clean_pol
    clean_row = {k: _clean_str(v) for k, v in row.items()}
    if mask.any():
        for k, v in clean_row.items():
            df.loc[mask, k] = v
    else:
        df = pd.concat([df, pd.DataFrame([clean_row])], ignore_index=True)
    return df


# ─────────────────────────────────────────────────────────────
# Main scraper
# ─────────────────────────────────────────────────────────────

def run_scraper() -> bool:
    """
    Returns True if scraping completed successfully (CSV was populated),
    False if a fatal error prevented any data from being saved.
    """
    os.makedirs(DOWNLOADS_DIR, exist_ok=True)

    # ── Always start with a completely fresh CSV ──────────────────
    # The Star Health portal is the single source of truth.
    # Customers who have paid are automatically removed from the portal,
    # so every scrape produces the definitive current list.
    # We wipe the CSV at the start of every operation so:
    #   • No stale data from previous runs
    #   • No paid customers lingering in the file
    #   • Stats cards always reflect THIS run only
    # Note: PDFs on disk are reused if they exist (no unnecessary re-download).
    df = pd.DataFrame(columns=COLUMNS)
    df.to_csv(CSV_PATH, index=False)  # write headers-only file immediately
    if os.path.exists(members_path()):
        os.remove(members_path())     # the members list is fresh with every scrape too
    log("🗑️  renewals.csv cleared — starting fresh scrape")

    log(f"Mode: {RENEWAL_MODE}  (skip_download={SKIP_DOWNLOAD})")

    # ── Start Chrome with the saved portal session and scrape (auto-resumes if Chrome closes mid-way) ──
    seen_ids = set()
    success = False
    max_attempts = 5
    for attempt in range(1, max_attempts + 1):
        log("Starting Chrome for the Star Health portal…" if attempt == 1
            else f"🔄 Relaunching Chrome to resume scraping (attempt {attempt}/{max_attempts}, {len(seen_ids)} card(s) already saved)…")
        try:
            chrome_proc = chrome.launch("portal")
        except Exception as e:
            log(f"❌ Could not start Chrome: {e}")
            return False

        retry_closed = False
        try:
            _run_with_playwright(chrome_proc, df, seen_ids=seen_ids)
            success = True
        except Exception as e:
            if "has been closed" in str(e) and not os.path.exists(STOP_FLAG) and attempt < max_attempts:
                log(f"⚠️  Portal Chrome window/tab closed mid-scrape (proc exit={chrome_proc.poll()}) — resuming after {len(seen_ids)} card(s)…")
                retry_closed = True
            elif "has been closed" in str(e):
                log(f"❌ Portal Chrome window/tab was closed mid-scrape (proc exit={chrome_proc.poll()}) — keep the Star Health browser window open until scraping finishes.")
                import traceback; traceback.print_exc()
            else:
                log(f"❌ Fatal error during scraping: {e}")
                import traceback; traceback.print_exc()
        finally:
            try:
                chrome.stop("portal")   # graceful quit, so the login is saved
                time.sleep(2)  # Give Chrome time to fully exit before next attempt or Phase 2
            except Exception:
                pass

        if success or not retry_closed:
            break
        df = load_csv()

    # Even if there was an error mid-way, if we managed to save some rows to the
    # CSV then Phase 2 can still run and send to whoever was scraped.
    final_df = load_csv()
    csv_has_data = len(final_df) > 0
    if csv_has_data and not SKIP_DOWNLOAD:
        try:
            from bundle_utils import generate_print_bundle, get_bundle_filename
            rows = final_df.to_dict(orient="records")
            sample_exp = rows[0].get("expiry_date", "") if rows else ""
            month_dir = get_monthly_downloads_dir(sample_exp)
            bundle_filename = get_bundle_filename(rows)
            bundle_path = os.path.join(month_dir, bundle_filename)
            _, bundle_count, _ = generate_print_bundle(rows=rows, output_path=bundle_path, base_dir=BASE_DIR)
            if bundle_count > 0:
                log(f"🖨️  Generated Print Bundle (Page 1 of {bundle_count} notices): {bundle_filename}")
        except Exception as be:
            log(f"⚠️  Could not generate print bundle: {be}")

    return success


def _run_with_playwright(chrome_proc, df: pd.DataFrame, seen_ids: Optional[set] = None):
    with sync_playwright() as p:
        # ── Connect to Chrome via CDP (retry up to 30s) ─────────
        cdp_url = chrome.cdp_url("portal")
        browser = None
        for attempt in range(1, 16):
            try:
                log(f"Connecting Playwright to Chrome ({attempt}/15)…")
                browser = p.chromium.connect_over_cdp(cdp_url)
                log("✅ Connected!")
                break
            except Exception as e:
                if attempt == 15:
                    raise RuntimeError(f"Could not connect to Chrome after 15 attempts: {e}")
                time.sleep(2)

        # Use the first existing context/page
        if browser.contexts:
            ctx = browser.contexts[0]
        else:
            ctx = browser.new_context()

        if ctx.pages:
            page = ctx.pages[0]
        else:
            page = ctx.new_page()
        try:   # behave as if Chrome is in front, so the portal's menus work when it has a window in the background
            page.context.new_cdp_session(page).send("Emulation.setFocusEmulationEnabled", {"enabled": True})
        except Exception as e:
            log(f"  ⚠️  Could not keep the page active in the background: {e}")

        log(f"Current URL: {page.url} | Title: {page.title()}")

        try:
            # ── Navigate to portal ──────────────────────────────────
            log(f"Navigating to {PORTAL_URL} …")
            page.goto(PORTAL_URL, wait_until="domcontentloaded", timeout=60_000)

            # Wait for page to settle (React SPA needs time after DOMContentLoaded)
            _wait_for_page_ready(page, timeout_ms=20_000)

            log(f"After navigation — URL: {page.url} | Title: {page.title()}")

            # ── Login check ─────────────────────────────────────────
            if _is_login_page(page):
                log("")
                log("=" * 60)
                log("  ACTION REQUIRED — Please log in to Star Health portal.")
                log("  Open the portal login screen in the dashboard and sign in (user ID, OTP, security question).")
                log("=" * 60)
                log("Waiting up to 10 minutes for login to complete…")
                try:
                    # Wait until we're off the login page
                    page.wait_for_function(
                        """() => {
                            const t = document.title.toLowerCase();
                            const u = window.location.href.toLowerCase();
                            return (
                                !t.includes('login') &&
                                !t.includes('sso') &&
                                !t.includes('sign in') &&
                                !u.includes('login') &&
                                !u.includes('sso')
                            );
                        }""",
                        timeout=600_000
                    )
                    time.sleep(3)
                    log("✅ Login detected. Continuing…")
                except PWTimeout:
                    raise RuntimeError("Timed out waiting for the portal login (10 minutes)")

            # ── Navigate to Renewals with next-month filter ────────────
            log("Navigating to Renewals page…")
            _navigate_to_renewals(page)

            # ── Scrape + process all cards in one pass ─────────────────
            # IMPORTANT: We process each card while it's visible in the DOM.
            # The portal uses virtual scroll — cards get unmounted when scrolled away.
            # So we cannot scrape first, then click — we must do both in-place.
            log("Starting card processing (scrape + mobile + PDF for each card)…")
            df = _process_all_cards(page, ctx, df, seen_ids=seen_ids)
        except Exception:
            chrome.save_snapshot(page, "scrape failed")   # what the portal showed when it failed
            raise

        browser.close()

    log("\n✅ Phase 1 complete!")
    log(f"   CSV  → {CSV_PATH}")
    if not SKIP_DOWNLOAD:
        log(f"   PDFs → {DOWNLOADS_DIR}")
        print("\nNext step: run  python3 phase2_whatsapp.py")
    else:
        print("\nNext step: run  python3 phase2_whatsapp.py  (reminder mode)")


# ─────────────────────────────────────────────────────────────
# _process_all_cards — single-pass scrape + process
# ─────────────────────────────────────────────────────────────

def _dismiss_open_menus(page):
    """Close any leftover card ••• dropdown/dialog so it never leaks into the next card."""
    try:
        menu_item = page.get_by_text(MENU_CALL, exact=True) \
            .or_(page.get_by_text(MENU_DOWNLOAD_NOTICE, exact=True)) \
            .or_(page.get_by_text(MENU_VIEW_INSURED)) \
            .filter(visible=True).first
        if menu_item.is_visible(timeout=200):
            page.keyboard.press("Escape")
            time.sleep(0.2)
    except Exception:
        pass


def _scroll_cards_down(page, step_px: int = 500, to_bottom: bool = False) -> bool:
    """
    Scroll the renewal card list down so infinite/virtual-scroll containers load
    the next batch of cards. When `to_bottom=True` (no unseen cards in the current
    viewport, e.g. while skipping already-scraped cards after resume), jump straight
    to the bottom of the scroll container so infinite-scroll loads the next page.
    Returns True if any scroll container (or window) actually moved down.
    """
    _dismiss_open_menus(page)
    try:
        moved = page.evaluate("""
        ([step, label, toBottom]) => {
            const labels = [...document.querySelectorAll('*')].filter(
                el => el.children.length === 0 &&
                      ((el.textContent || '').replace(/\\u00a0/g, ' ').replace(/[:\\s]+$/g, '').trim().toLowerCase() === label.toLowerCase() ||
                       /Policy\\s*(?:Number|No)/i.test((el.textContent || '').trim())) &&
                      el.getClientRects().length > 0
            );
            let scroller = null;
            if (labels.length > 0) {
                let p = labels[labels.length - 1].parentElement;
                while (p && p !== document.body && p !== document.documentElement) {
                    const st = getComputedStyle(p);
                    if ((st.overflowY === 'auto' || st.overflowY === 'scroll' || st.overflowY === 'overlay') &&
                        p.scrollHeight > p.clientHeight + 20) {
                        scroller = p;
                        break;
                    }
                    p = p.parentElement;
                }
            }
            if (!scroller) {
                const app = document.querySelector('.app-content');
                if (app && app.scrollHeight > app.clientHeight + 20) scroller = app;
            }
            const target = scroller || document.scrollingElement || document.documentElement;
            const before = target ? target.scrollTop : window.scrollY;
            if (scroller) {
                const delta = toBottom ? scroller.scrollHeight : Math.max(step, Math.round(scroller.clientHeight * 0.85));
                scroller.scrollTop = toBottom ? scroller.scrollHeight : (scroller.scrollTop + delta);
                if (scroller.scrollTop > before) return true;
            }
            const winBefore = window.scrollY;
            window.scrollBy(0, toBottom ? document.documentElement.scrollHeight : step);
            return (target ? target.scrollTop > before : false) || window.scrollY > winBefore;
        }
        """, [step_px, CARD_POLICY_LABEL, to_bottom])
        if not moved:
            try:
                loc = page.locator(f"text=/{CARD_POLICY_LABEL}|Policy\\\\s*(?:Number|No)/i").last
                loc.scroll_into_view_if_needed(timeout=2_000)
                loc.hover(timeout=2_000)
            except Exception:
                pass
            page.mouse.wheel(delta_x=0, delta_y=max(step_px, 800))
        return bool(moved)
    except Exception as e:
        if "has been closed" in str(e):
            raise
        log(f"  [DEBUG] Scroll step failed: {e}")
        return False


def _process_all_cards(page, ctx, df: pd.DataFrame, seen_ids: Optional[set] = None) -> pd.DataFrame:
    """
    Single-pass over all renewal cards:
      1. Find currently visible cards
      2. For each new card (not in seen_ids): extract data, get mobile,
         and (in notice mode only) download PDF
      3. Scroll down incrementally to load more
      4. Repeat until no new cards appear

    Processing in-place prevents virtual-scroll unmounting issues.

    In reminder mode (SKIP_DOWNLOAD=True), this also acts as the "who's still
    pending" check: Star Health removes a customer from this list once they've
    paid, so whoever still appears here genuinely still needs a reminder.
    """
    seen_ids          = seen_ids if seen_ids is not None else set()
    known_dom_ids     = set()
    seen_name_counts  = {}
    total_processed   = len(seen_ids)
    no_new_streak     = 0
    pdf_snapshot_taken = False
    MAX_TEST_CARDS    = 9999
    stopped           = False

    while True:
        # Get all currently visible policy numbers on the page
        visible_policies = _get_visible_policy_numbers(page)
        vis_keys = [_clean_str(p) for p in visible_policies if _clean_str(p)]
        dom_grew = any(k not in known_dom_ids for k in vis_keys)
        known_dom_ids.update(vis_keys)
        log(f"  Visible policies: {visible_policies}")

        added_this_round = 0
        for policy_no in visible_policies:
            pol_key = _clean_str(policy_no)
            if not pol_key or pol_key in seen_ids:
                continue
            if os.path.exists(STOP_FLAG):
                log("🛑 Stop requested — ending scrape. Customers scraped so far are kept.")
                stopped = True
                break
            seen_ids.add(pol_key)
            added_this_round += 1
            total_processed += 1

            if total_processed > MAX_TEST_CARDS:
                log(f"🛑 Test limit reached — stopping at {MAX_TEST_CARDS} cards")
                break

            log(f"\n  Processing card #{total_processed}: policy {policy_no}")
            card_start = time.time()

            # ── Extract card data ───────────────────────────
            card_data = _extract_single_card(page, policy_no)
            if not card_data:
                log(f"  ⚠️  Could not parse card for {policy_no}")
                continue

            norm_name = card_data["name"].strip().upper()
            seen_name_counts[norm_name] = seen_name_counts.get(norm_name, 0) + 1
            if seen_name_counts[norm_name] > 1:
                log(f"  ℹ️  Additional policy #{seen_name_counts[norm_name]} for customer {card_data['name']} ({policy_no})")

            log(f"  Name: {card_data['name']}  |  Product: {card_data.get('product_type', '')}  |  Expiry: {card_data['expiry_date']}  |  Premium: {card_data.get('premium','')}")

            # ── Python-side date filter (backup when portal filter failed) ──
            _filter_start = os.environ.get("_FILTER_START")
            _filter_end   = os.environ.get("_FILTER_END")
            if _filter_start and _filter_end and card_data.get("expiry_date"):
                try:
                    expiry_dt = datetime.strptime(card_data["expiry_date"], "%d-%m-%Y")
                    fs = datetime.strptime(_filter_start, "%Y-%m-%d")
                    fe = datetime.strptime(_filter_end, "%Y-%m-%d")
                    if not (fs <= expiry_dt <= fe):
                        log(f"  ⏭  Skipping {policy_no} — expiry {card_data['expiry_date']} outside filter range")
                        total_processed -= 1  # don't count filtered cards
                        continue
                except Exception:
                    pass  # if parsing fails, keep the card

            # ── Get mobile number ─────────────────────────────
            try:
                mobile = _get_mobile_number(page, policy_no)
                card_data["mobile"] = mobile
                log(f"  📞 Mobile: {mobile or '(not found)'}")
            except Exception as e:
                log(f"  ⚠️  Could not get mobile: {e}")
                card_data["mobile"] = ""

            # ── Download PDF (notice mode only) ─────────────────────
            card_data["send_status"] = ""
            card_data["sent_at"] = ""
            card_data["pdf_path"] = ""
            card_data["dob"] = ""
            card_data["addon_premium"] = ""
            card_data["cumulative_bonus"] = ""
            if SKIP_DOWNLOAD:
                log(f"  ⏭  Skipping PDF download ({RENEWAL_MODE} mode)")
            else:
                for attempt in (1, 2):
                    try:
                        card_data["pdf_path"] = _download_renewal_pdf(page, ctx, card_data)
                        log(f"  📄 PDF: {card_data['pdf_path']}")
                        break
                    except Exception as e:
                        if "has been closed" in str(e):
                            seen_ids.discard(pol_key)
                            raise
                        log(f"  ⚠️  PDF download attempt {attempt}/2 failed: {e}")
                        try:
                            page.keyboard.press("Escape")
                            time.sleep(1)
                        except Exception:
                            pass
                if not card_data["pdf_path"]:
                    if not pdf_snapshot_taken:   # one snapshot per run is enough to see what changed
                        chrome.save_snapshot(page, "renewal notice download failed")
                        pdf_snapshot_taken = True
                    # Keep scraping the rest; phase 2 won't message this customer.
                    card_data["send_status"] = "PDF failed"
                    log(f"  ❌  No PDF for {policy_no} — marked 'PDF failed', continuing.")

            # ── Insured members — notice / book mode ─────────────────
            # View Insured Details lists every member (Adult 1, 2…, Child 1…) with
            # relation and DOB. The CSV's dob is the SELF member's (Adult 1 isn't
            # always the proposer); every member goes to the customer book for birthdays.
            if not SKIP_DOB:
                members = _read_members(page, policy_no)
                if members:
                    _save_members(policy_no, members)
                    card_data["dob"] = self_dob(members)
                    log(f"  👪 {len(members)} insured: " + ", ".join(
                        f"{m['relation'] or '?'} {m['dob'] or '(no DOB)'}" for m in members)
                        + ("" if card_data["dob"] else " — proposer not insured, no DOB"))
                elif card_data["pdf_path"]:      # panel didn't open: the PDF's Self row
                    card_data["dob"] = _extract_dob_from_pdf(card_data["pdf_path"])
                    log(f"  📅 DOB (from PDF): {card_data['dob'] or 'not found'}")

            # "No" = this mode still has to send it; "" = not applicable to this run
            card_data["notice_sent"]   = "No" if RENEWAL_MODE == "notice" else ""
            card_data["reminder_sent"] = "No" if RENEWAL_MODE == "reminder" else ""
            card_data["send_whatsapp"] = "" if IS_GRACE or RENEWAL_MODE == "book" else "Yes"

            if RENEWAL_MODE == "reminder":
                card_data["reminder_from"] = os.environ.get("RENEWAL_FROM", "")
                card_data["reminder_to"] = os.environ.get("RENEWAL_TO", "")
            card_data["portal_run_at"] = os.environ.get("PORTAL_RUN_AT", "")
            card_data["portal_seen_at"] = datetime.fromtimestamp(card_start, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
            card_data["scraped_at"] = datetime.now().isoformat(timespec="seconds")
            df = upsert_row(df, card_data)
            save_csv(df)
            log(f"  ⏱  {time.time() - card_start:.1f}s for this customer")
            time.sleep(0.1)  # minimal settle — was 0.5s, no need to wait longer

        log(f"  Round complete: {added_this_round} new card(s). Total: {total_processed}")

        if stopped or total_processed >= MAX_TEST_CARDS:
            break

        if added_this_round == 0 and not dom_grew:
            no_new_streak += 1
            if no_new_streak >= 4:
                log("  No new cards after 4 scrolls — done.")
                break
        else:
            no_new_streak = 0

        # When every visible card was already processed/seen, jump to the bottom
        # of the scroll container so infinite-scroll loads the next batch immediately.
        _scroll_cards_down(page, step_px=500, to_bottom=(added_this_round == 0))

        # Wait for lazy/infinite-scroll cards to mount (including already-seen batches during resume)
        deadline = time.time() + 3.5
        while time.time() < deadline:
            cur_keys = [_clean_str(p) for p in _get_visible_policy_numbers(page) if _clean_str(p)]
            if any(k not in seen_ids or k not in known_dom_ids for k in cur_keys):
                break
            time.sleep(0.25)

    # Reminder mode needs no "who paid" bookkeeping: Star Health drops paid
    # customers from the list, so everyone scraped above is still unpaid.
    log(f"\n\u2705 Processed {total_processed} customer(s) total.")
    return df


def _display_policy_no(policy_no: str) -> str:
    """Strip internal _split suffix so customer-facing displays show the real policy number."""
    return re.sub(r"_split\d*$", "", _clean_str(policy_no), flags=re.IGNORECASE)


def _split_policy_parts(policy_no: str):
    """Return (raw_policy_no, is_split, occurrence_index) from a policy key."""
    cleaned = _clean_str(policy_no)
    m = re.match(r"^(.*?)_split(\d*)$", cleaned, flags=re.IGNORECASE)
    if not m:
        return cleaned, False, 0
    idx = int(m.group(2)) - 1 if m.group(2) else 0
    return m.group(1), True, max(0, idx)


def _get_visible_policy_numbers(page) -> List[str]:
    """
    Return a list of all policy keys currently visible on the page.
    Uses the 'Policy Number' label text node as anchor and stops before
    entering multi-card parent containers so adjacent cards never collide.
    Cards with a 'Split Renewal' badge get a '_split' suffix (e.g. '<pno>_split')
    so both the parent policy and separated child policy are scraped cleanly.
    """
    return page.evaluate("""
    (label) => {
        const results = [];
        const seenCards = new Set();
        const splitCounts = {};
        const seenNormal = new Set();
        const isVisible = el => el && el.getClientRects().length > 0;
        const labelLower = label.trim().toLowerCase();
        const escaped = labelLower.replace(/[.*+?^${}()|[\\]\\\\]/g, '\\\\$&');
        const multiLabelRx = new RegExp(`(?:${escaped}|policy\\\\s*(?:number|no))\\\\b`, 'gi');

        const all = document.querySelectorAll('*');
        for (const el of all) {
            if (!isVisible(el)) continue;
            if (el.children.length > 0) continue;    // must be a leaf text node
            const rawText = (el.textContent || '').replace(/\\u00a0/g, ' ').trim();
            const normLabel = rawText.replace(/[:\\s]+$/g, '').toLowerCase();
            if (normLabel !== labelLower && normLabel !== 'policy number' && normLabel !== 'policy no') continue;

            // Walk up up to 8 levels, stopping BEFORE a multi-card container
            let parent = el.parentElement;
            let pno = '';
            let cardEl = null;
            for (let i = 0; i < 8; i++) {
                if (!parent) break;
                const pText = (parent.innerText || '').replace(/\\u00a0/g, ' ');
                const labelMatches = pText.match(multiLabelRx) || [];
                if (labelMatches.length > 1) break;

                if (!pno) {
                    const mAnchor = pText.match(/Policy\\s*(?:Number|No)\\s*[:\\n\\r\\t]*\\s*(\\d{10,20}|[A-Z0-9]{1,4}\\/\\d[\\d\\/-]{6,25})/i);
                    if (mAnchor) pno = mAnchor[1].trim();
                    else {
                        const m = pText.match(/\\b(\\d{10,20})\\b/);
                        if (m) pno = m[1].trim();
                    }
                }
                if (pno) cardEl = parent;
                parent = parent.parentElement;
            }
            if (!pno || !cardEl || seenCards.has(cardEl)) continue;
            seenCards.add(cardEl);

            const cardText = (cardEl.innerText || '').replace(/\\u00a0/g, ' ');
            const isSplit = /split\s*renewal/i.test(cardText);
            if (isSplit) {
                const n = (splitCounts[pno] || 0) + 1;
                splitCounts[pno] = n;
                results.push(n === 1 ? `${pno}_split` : `${pno}_split${n}`);
            } else if (!seenNormal.has(pno)) {
                seenNormal.add(pno);
                results.push(pno);
            }
        }
        return results;
    }
    """, CARD_POLICY_LABEL)


def _extract_single_card(page, policy_no: str) -> Optional[dict]:
    """
    Extract all data from the card containing policy_no.
    Walks up from the policy number text to find the card container, stopping
    before any multi-card ancestor so duplicate-name and split-renewal cards stay isolated.
    Returns a dict with name, policy_no, expiry_date, premium.
    """
    raw_pno, want_split, occ = _split_policy_parts(policy_no)
    result = page.evaluate("""
    ([fullPolicyKey, rawPolicyNo, wantSplit, occ, labelPolicy, labelExpiry, labelGrace, labelPremium, labelSumInsured]) => {
        const escaped = labelPolicy.trim().replace(/[.*+?^${}()|[\\]\\\\]/g, '\\\\$&');
        const multiLabelRx = new RegExp(`(?:${escaped}|Policy\\\\s*(?:Number|No))\\\\b`, 'gi');
        const matchedCards = [];
        const seenCards = new Set();

        for (const el of document.querySelectorAll('*')) {
            if (el.children.length > 0) continue;
            const t = (el.textContent || '').trim();
            const norm = t.replace(/\\D/g, '');
            if (t !== rawPolicyNo && (!norm || norm !== rawPolicyNo)) continue;
            if (el.getClientRects().length === 0) continue;

            // Walk up to find a single-card container (stop before wrapping >1 card)
            let candidate = null;
            let cur = el.parentElement;
            for (let i = 0; i < 10; i++) {
                if (!cur) break;
                const ct = (cur.innerText || '').replace(/\\u00a0/g, ' ');
                const labelCount = (ct.match(multiLabelRx) || []).length;
                if (labelCount > 1) break;
                if ((ct.includes(labelExpiry) || ct.includes(labelGrace)) &&
                    (ct.includes(labelPremium) || ct.includes('Renewal Premium'))) {
                    candidate = cur;
                }
                cur = cur.parentElement;
            }
            if (!candidate || seenCards.has(candidate)) continue;
            seenCards.add(candidate);
            const hasSplit = /split\s*renewal/i.test((candidate.innerText || '').replace(/\\u00a0/g, ' '));
            if (hasSplit === Boolean(wantSplit)) {
                matchedCards.push(candidate);
            }
        }
        const card = matchedCards[occ] || matchedCards[0] || null;
        if (!card) return null;

        const cardText = card.innerText;
        console.log('CARD TEXT:', cardText.slice(0, 400));

        // Extract customer name and product type
        let name = '';
        let productType = '';
        const lines = cardText.split('\\n').map(l => l.trim()).filter(Boolean);
        const skipWords = new Set(['policy number', 'expiry date', 'grace expiry', 'sum insured',
            'upsell sum insured', 'total premium', 'renewal premium', 'send link', 'expiring today',
            'expiring soon', 'full payment', 'payment pending', 'non contactable',
            'contactable', 'renewals', 'r4+', 'r0', 'r1', 'r2', 'r3', 'r4']);
        for (let i = 0; i < Math.min(lines.length, 15); i++) {
            const line = lines[i];
            const ll = line.toLowerCase();
            if (skipWords.has(ll)) continue;
            if (/^[\\d\\s₹,\\.%-]+$/.test(line)) continue;
            if (/^[\\u20b9₹\\d]/.test(line)) continue;
            if (/^(Policy|Expiry|Sum|Total|Upsell|Full|Payment|Contactable)\\b|^R[0-9]\\b/i.test(line)) continue;
            if (/^[A-Za-z]/.test(line) && line.length >= 3 && line.length < 60) {
                if (line.length > 2 || (line.length === 2 && !/^[A-Z]{2}$/.test(line))) {
                    name = line;
                    for (let j = i + 1; j < Math.min(lines.length, 18); j++) {
                        const nextLine = lines[j];
                        const nll = nextLine.toLowerCase();
                        if (skipWords.has(nll)) continue;
                        if (/^[\\d\\s₹,\\.%-]+$/.test(nextLine)) continue;
                        if (/^[\\u20b9₹\\d]/.test(nextLine)) continue;
                        if (/^(Policy|Expiry|Sum|Total|Upsell|Full|Payment|Contactable)\\b|^R[0-9]\\b/i.test(nextLine)) continue;
                        if (/^[A-Za-z]/.test(nextLine) && nextLine.length >= 3) {
                            productType = nextLine;
                            break;
                        }
                    }
                    break;
                }
            }
        }

        // Extract expiry date
        const escExp = labelExpiry.replace(/[.*+?^${}()|[\\]\\\\]/g, '\\\\$&');
        const escGrace = labelGrace.replace(/[.*+?^${}()|[\\]\\\\]/g, '\\\\$&');
        const expMatch = cardText.match(new RegExp(`${escExp}\\\\s*\\\\n?\\\\s*(\\\\d{1,2}[-/]\\\\d{1,2}[-/]\\\\d{4})`));
        const expiry = expMatch ? expMatch[1] : '';

        // Extract grace expiry (visible on Grace tab cards as "Grace Expiry")
        const graceMatch = cardText.match(new RegExp(`${escGrace}\\\\s*\\\\n?\\\\s*(\\\\d{1,2}[-/]\\\\d{1,2}[-/]\\\\d{4})`));
        const graceExpiry = graceMatch ? graceMatch[1] : '';

        // Extract premium — multi-pattern robust match
        let premium = '';
        const escPrem = labelPremium.replace(/[.*+?^${}()|[\\]\\\\]/g, '\\\\$&');
        const premPatterns = [
            /(?:Total\\s+Renewal\\s+Premium|Renewal\\s+Premium|Total\\s+Premium|Total\\s+Amount)(?:\\s*[:\\-–])?[\\s\\n\\r\\t]*(?:₹|Rs\\.?|INR)?\\s*([0-9,]+(?:\\.[0-9]{1,2})?)/i,
            new RegExp(`${escPrem}[\\\\s\\\\n\\\\r\\\\t]*(?:₹|Rs\\\\.?|INR)?\\\\s*([0-9,]+(?:\\\\.[0-9]{1,2})?)`, 'i'),
            /(?:₹|Rs\\.?)\\s*([0-9,]+(?:\\.[0-9]{1,2})?)/i
        ];
        for (const rx of premPatterns) {
            const m = cardText.match(rx);
            if (m && m[1]) {
                const rawNum = m[1].replace(/,/g, '').trim();
                const val = parseFloat(rawNum);
                if (!isNaN(val) && val > 0) {
                    const rounded = Math.round(val);
                    premium = rounded.toLocaleString('en-IN');
                    break;
                }
            }
        }

        // Extract sum insured
        let sumInsuredRaw = '';
        const sumLabelLower = labelSumInsured.toLowerCase();
        for (let i = 0; i < lines.length; i++) {
            if (lines[i].toLowerCase() === sumLabelLower) {
                for (let j = i + 1; j < lines.length && j < i + 4; j++) {
                    const l = lines[j].trim();
                    if (l && !skipWords.has(l.toLowerCase()) && !/^(upsell|policy|expiry|total)\\b|^r[0-9]\\b/i.test(l)) {
                        sumInsuredRaw = l;
                        break;
                    }
                }
                break;
            }
        }
        if (!sumInsuredRaw) {
            const escSum = labelSumInsured.replace(/[.*+?^${}()|[\\]\\\\]/g, '\\\\$&');
            const siMatch = cardText.match(new RegExp(`(?:^|\\\\n)\\\\s*${escSum}\\\\s*\\\\n?\\\\s*(₹?[\\\\d,.]+(?:\\\\s*(?:Lakh|Lac|Crore|Cr))?)`, 'i'));
            if (siMatch) {
                sumInsuredRaw = siMatch[1].trim();
            }
        }

        return { name, policy_no: fullPolicyKey, expiry_date: expiry, grace_expiry: graceExpiry, premium, product_type: productType, sum_insured_raw: sumInsuredRaw };
    }
    """, [policy_no, raw_pno, want_split, occ, CARD_POLICY_LABEL, CARD_EXPIRY_LABEL, CARD_GRACE_LABEL, CARD_PREMIUM_LABEL, CARD_SUM_INSURED_LABEL])

    if result and result.get('name'):
        # Portal sometimes shows "NAME -" or "NAME ." — drop trailing dashes/commas/dots (it lands in the greeting)
        result['name'] = re.sub(r"[\s\-–,.]+$", "", result['name'])
    if result and result.get('policy_no') and result.get('name'):
        result['sum_insured'] = _parse_sum_insured(result.get('sum_insured_raw', ''))
        result.pop('sum_insured_raw', None)
        return result
    if result:
        log(f"  ⚠️  Card parse incomplete: {result}")
    return None


# ─────────────────────────────────────────────────────────────
# Page-ready helpers
# ─────────────────────────────────────────────────────────────

def _wait_for_page_ready(page, timeout_ms: int = 15_000):
    """
    Wait until the page isn't showing a loading spinner anymore.
    Works for React SPAs that render a spinner while fetching data.
    """
    try:
        # Wait for network to be idle (no pending XHR/fetch for 500ms)
        page.wait_for_load_state("networkidle", timeout=timeout_ms)
    except PWTimeout:
        pass  # networkidle may never fire on SPAs — that's OK

    time.sleep(2)  # extra buffer for React to render


def _is_login_page(page) -> bool:
    """Return True if the current page looks like a login/SSO page."""
    url   = page.url.lower()
    title = page.title().lower()

    if any(kw in url   for kw in PORTAL_LOGIN_HINTS):
        return True
    if any(kw.replace("-", " ") in title for kw in PORTAL_LOGIN_HINTS):
        return True

    # Check for password input field
    try:
        if page.is_visible("input[type='password']", timeout=3_000):
            return True
    except Exception:
        pass

    return False


# ─────────────────────────────────────────────────────────────
# Portal navigation
# ─────────────────────────────────────────────────────────────

def _navigate_to_renewals(page):
    """
    Navigate to the Renewals page with custom date filter pre-applied via URL.

    The portal encodes its filter state in the `appliedFilter` query param as JSON.
    When RENEWAL_FROM/TO are set we build the URL directly with the custom date range
    — no UI clicking needed, no MUI drawer issues.

    Fallback chain:
      1. Direct URL with filter JSON (primary — always works if portal accepts it)
      2. UI click flow via _apply_date_filter (secondary)
      3. Python-side date filter in _process_all_cards (tertiary — guaranteed correct)
    """
    import urllib.parse
    import json as _json

    env_from = os.environ.get("RENEWAL_FROM")
    env_to   = os.environ.get("RENEWAL_TO")

    # ── Build the renewal URL (with filter pre-applied if dates given) ──
    # Grace mode scrapes the whole Grace tab, so the date range is ignored.
    if env_from and env_to and not IS_GRACE:
        filter_obj = {
            "sort": "expiryDate;asc",
            "date": "custom",
            "tag": [], "product": [], "vintage": [],
            "office": "",
            "renewalType": "upcoming",
            "renewalSubType": "defaults",
            "startDate": env_from,   # YYYY-MM-DD
            "endDate":   env_to,
        }
        encoded = urllib.parse.quote(_json.dumps(filter_obj, separators=(',', ':')))
        renewal_url = (
            f"{PORTAL_URL}{PORTAL_RENEWAL_PATH}"
            f"?appliedFilter={encoded}"
            "&renewalType=upcoming&renewalSubType=defaults"
        )
        log("  Navigating to Renewals with date filter pre-applied in URL")
        log(f"    Range: {env_from} → {env_to}")
    else:
        renewal_url = f"{PORTAL_URL}{PORTAL_RENEWAL_PATH}"
        log(f"  Navigating to {renewal_url}")

    try:
        page.goto(renewal_url,
            wait_until="domcontentloaded",
            timeout=30_000)
    except Exception:
        pass  # SPA redirect — expected, ignore

    time.sleep(3)
    try:
        page.wait_for_load_state("networkidle", timeout=10000)
    except Exception:
        pass

    if PORTAL_RENEWAL_PATH not in page.url:
        log("  SPA redirect detected — using sidebar")
        page.locator(
            "a:has-text('Renewals'), "
            "span:has-text('Renewals')"
        ).first.click(timeout=10000)
        time.sleep(3)
        try:
            page.wait_for_load_state("networkidle", timeout=10000)
        except Exception:
            pass

    log(f"  Renewals page loaded: {page.url}")
    _wait_for_page_ready(page, timeout_ms=12_000)
    _dismiss_portal_popups(page)
    _report_login_expiry(page)

    if IS_GRACE:
        # Grace mode: click the 'Grace' tab — no date filter needed
        try:
            grace_tab = page.locator(f"text={TAB_GRACE}").first
            if grace_tab.is_visible(timeout=4_000):
                grace_tab.click()
                time.sleep(2)
                log("  ✅ Clicked 'Grace' tab")
        except Exception:
            log("  ⚠️  Could not click 'Grace' tab — scraping whatever is visible")
    else:
        # Notice / Reminder: click Upcoming tab
        try:
            upcoming = page.locator(f"text={TAB_UPCOMING}").first
            if upcoming.is_visible(timeout=4_000):
                upcoming.click()
                time.sleep(2)
                log("  ✅ Clicked 'Upcoming' tab")
        except Exception:
            pass

    if IS_GRACE:
        log("  ℹ️  Grace mode — no date filter applied (all grace period cards visible)")
    elif env_from and env_to:
        # URL-based filter was navigated to above.
        # Check if portal accepted it ("custom" appears in the URL).
        if "custom" in page.url:
            log(f"  ✅ Date filter active: {env_from} → {env_to} (applied via URL)")
        else:
            # URL filter not reflected — fall back to UI click approach
            try:
                start_date = datetime.strptime(env_from, "%Y-%m-%d").strftime("%d-%m-%Y")
                end_date   = datetime.strptime(env_to, "%Y-%m-%d").strftime("%d-%m-%Y")
                log(f"  📅 URL filter not confirmed — trying UI click: {start_date} → {end_date}")
                filter_ok = False
                for attempt in range(1, 4):
                    log(f"  Date filter attempt {attempt}/3…")
                    filter_ok = _apply_date_filter(page, start_date, end_date)
                    if filter_ok:
                        break
                    time.sleep(2)
                if not filter_ok:
                    log("  ⚠️ Date filter failed — Python-side date filter will be used as backup.")
                    log(f"  ℹ️  Cards outside {env_from}–{env_to} will be skipped during processing.")
                    os.environ["_FILTER_START"] = env_from
                    os.environ["_FILTER_END"]   = env_to
            except Exception as e:
                log(f"  ⚠️ Date conversion error: {e}")
                os.environ["_FILTER_START"] = env_from
                os.environ["_FILTER_END"]   = env_to

    else:
        # Click the current date filter button to open the drawer
        try:
            date_btn = page.locator("button:has-text('Next 7 days'), button:has-text('Next 30 days')").first
            date_btn.click(timeout=5000)
            time.sleep(1)
            # Select Next 30 days
            page.locator("text='Next 30 days'").first.click(timeout=5000)
            time.sleep(1)
            # Click Apply
            page.locator("button:has-text('Apply')").first.click(timeout=5000)
            time.sleep(4)
            log("  ✅ Selected 'Next 30 days' filter to reveal all upcoming customers")
        except Exception as e:
            log(f"  ⚠️ Could not apply 'Next 30 days' filter: {e}")

def _dismiss_portal_popups(page):
    """
    Close promo popups (e.g. 'Launch Bonanza') the portal shows after login.
    Called right after the renewals page loads, before the scraper opens any
    menu of its own, so it never closes something the scraper needs.
    """
    for _ in range(3):
        try:
            dialogs = page.locator(".MuiDialog-root, [role='dialog'], [aria-modal='true']").filter(visible=True)
            if not dialogs.count():
                return
            close = dialogs.first.locator(
                "button[aria-label*='close' i], [aria-label*='close' i], "
                "button:has(svg[data-testid*='Close']), [class*='close' i]").filter(visible=True)
            if close.count():
                close.first.click(timeout=2000)
            else:
                page.keyboard.press("Escape")
            log("  ℹ️  Closed a portal pop-up")
            time.sleep(0.8)
        except Exception:
            return


def _report_login_expiry(page):
    """Log until when the portal login stays valid (the dashboard shows it)."""
    try:
        for c in page.context.cookies(PORTAL_URL):
            if c.get("name") == PORTAL_TOKEN_COOKIE and c.get("expires", -1) > 0:
                until = datetime.fromtimestamp(c["expires"]).isoformat(timespec="seconds")
                log(f"  Portal login valid until {until}")
                return
    except Exception:
        pass


def _apply_date_filter(page, start_date: str, end_date: str) -> bool:
    """
    Portal right panel has an 'Expiry In' button (actually a <p> tag inside a MUI Drawer).
    Clicking it opens a dropdown with: Today / Next 3 days / Next 7 days /
    Next 15 days / Next 30 days / Custom Date.
    Selecting 'Custom Date' reveals Start Date + End Date inputs (DD-MM-YYYY).
    Portal enables End Date only AFTER Start Date is filled.
    Finally click Apply.

    date format expected: DD-MM-YYYY (e.g. 22-07-2026)
    Returns True on success, False on failure.
    """
    log(f"  Setting date filter: {start_date} to {end_date}")

    # Close any open drawer from a previous attempt
    try:
        page.keyboard.press("Escape")
        time.sleep(0.5)
    except Exception:
        pass

    # CLICK EXPIRY IN — it's a <p> inside a MUI Drawer, overlay blocks normal clicks.
    # Use JS click to bypass the overlay interception.
    clicked_expiry = False
    try:
        clicked_expiry = page.evaluate("""
            (label) => {
                const els = document.querySelectorAll('p, span, div, button, li');
                for (const el of els) {
                    if ((el.textContent || '').trim() === label) {
                        el.click();
                        return true;
                    }
                }
                return false;
            }
        """, FILTER_EXPIRY_IN)
        time.sleep(2)
    except Exception as e:
        log(f"  Could not click Expiry In (JS): {e}")
        return False

    if not clicked_expiry:
        log(f"  Could not find '{FILTER_EXPIRY_IN}' element in DOM")
        return False

    # CLICK CUSTOM DATE — also use JS click to be safe
    try:
        clicked_custom = page.evaluate("""
            (label) => {
                const els = document.querySelectorAll('p, span, div, button, li, label');
                for (const el of els) {
                    if ((el.textContent || '').trim() === label) {
                        el.click();
                        return true;
                    }
                }
                return false;
            }
        """, FILTER_CUSTOM_DATE)
        time.sleep(1.5)
        if not clicked_custom:
            log(f"  Could not find '{FILTER_CUSTOM_DATE}' element in DOM")
            try:
                visible_text = page.locator("body").inner_text()
                log(f"  Page text after Expiry In click:\n{visible_text[:800]}")
            except Exception:
                pass
            return False
    except Exception as e:
        log(f"  Could not click Custom Date: {e}")
        return False

    # FILL START DATE — wait for input to appear and be enabled
    try:
        date_sel = (
            "input[placeholder='DD-MM-YYYY']:not([disabled]), "
            "input[placeholder='dd-mm-yyyy']:not([disabled]), "
            "input[placeholder='DD/MM/YYYY']:not([disabled])"
        )
        page.wait_for_selector(date_sel, timeout=5000)

        all_inputs = page.locator(
            "input[placeholder='DD-MM-YYYY'], "
            "input[placeholder='dd-mm-yyyy'], "
            "input[placeholder='DD/MM/YYYY']")

        # Fill Start Date (first input)
        start_input = all_inputs.first
        start_input.click(force=True)
        start_input.fill(start_date)
        time.sleep(0.8)
        page.keyboard.press("Tab")
        time.sleep(0.5)

        # Wait for End Date input to become enabled (portal enables it after Start Date)
        end_enabled_sel = (
            "input[placeholder='DD-MM-YYYY']:not([disabled]):nth-of-type(2), "
            "input[placeholder='dd-mm-yyyy']:not([disabled]), "
            "input[placeholder='DD/MM/YYYY']:not([disabled])"
        )
        try:
            page.wait_for_function(
                """() => {
                    const inputs = document.querySelectorAll(
                        "input[placeholder='DD-MM-YYYY'], "
                        + "input[placeholder='dd-mm-yyyy'], "
                        + "input[placeholder='DD/MM/YYYY']"
                    );
                    return inputs.length >= 2 && !inputs[1].disabled;
                }""",
                timeout=5000)
        except Exception:
            time.sleep(1)  # fallback wait

        # Fill End Date (last input — now enabled)
        end_input = all_inputs.last
        end_input.click(force=True)
        end_input.fill(end_date)
        time.sleep(0.5)
        page.keyboard.press("Tab")
        time.sleep(0.3)

    except Exception as e:
        log(f"  Could not fill dates: {e}")
        return False

    # CLICK APPLY
    try:
        page.get_by_role("button", name="Apply").click(timeout=5000)
    except Exception:
        page.evaluate("""
            () => {
                for (const b of document.querySelectorAll('button')) {
                    if (b.textContent.trim() === 'Apply') {
                        b.click(); return true;
                    }
                }
            }
        """)
    time.sleep(2)
    log(f"  Date filter applied: {start_date} to {end_date}")
    return True


# ─────────────────────────────────────────────────────────────
# Mobile number extraction
# ─────────────────────────────────────────────────────────────

def _click_three_dot_menu(page, policy_no: str) -> bool:
    """
    Find the card for policy_no (distinguishing Split Renewal vs parent card)
    and click its ••• button.
    Dismisses any previously open menu first so clicks never hit another card's menu.
    """
    try:
        _dismiss_open_menus(page)
        raw_pno, want_split, occ = _split_policy_parts(policy_no)

        split_filter = (
            "contains(translate(., 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), 'split renewal')"
            if want_split else
            "not(contains(translate(., 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), 'split renewal'))"
        )
        # Find the single card container for this policy_no + split status
        cards = page.locator(
            f"xpath=//*[text()='{raw_pno}' or contains(text(), '{raw_pno}')]"
            f"/ancestor::div[(contains(., '{CARD_PREMIUM_LABEL}') or contains(., 'Renewal Premium'))"
            f" and (contains(., '{CARD_EXPIRY_LABEL}') or contains(., '{CARD_GRACE_LABEL}'))"
            f" and count(.//*[contains(text(), '{CARD_POLICY_LABEL}') or contains(text(), 'Policy No')]) <= 1"
            f" and {split_filter}]"
        )
        card = cards.nth(occ)
        card.scroll_into_view_if_needed(timeout=5_000)
        time.sleep(0.2)  # brief settle after scroll

        # Click the ••• SVG
        three_dots = card.locator("svg.iconify, svg").first
        three_dots.click(timeout=5_000, force=True)

        # Wait for any menu item to show. (The old "text=A, text=B" selector was
        # read as ONE text and never matched, costing 3.8s per menu open.)
        try:
            page.get_by_text(MENU_CALL, exact=True) \
                .or_(page.get_by_text(MENU_DOWNLOAD_NOTICE, exact=True)) \
                .or_(page.get_by_text(MENU_VIEW_INSURED)) \
                .filter(visible=True).first.wait_for(timeout=3_000)
        except Exception:
            time.sleep(0.5)  # fallback if the menu text differs
        return True
    except Exception as e:
        if "has been closed" in str(e):
            raise
        log(f"  ⚠️  Could not click ••• using Playwright locators: {e}")
        return False


def _get_mobile_number(page, policy_no: str) -> str:
    """
    Open the card's ••• menu → Call, then extract mobile number from popup.
    """
    if not _click_three_dot_menu(page, policy_no):
        return ""

    # Click 'Call' in the dropdown menu
    try:
        call_btn = page.get_by_text(MENU_CALL, exact=True).first
        if not call_btn.is_visible(timeout=2_000):
            call_btn = page.locator(f"text={MENU_CALL}").first
        if not call_btn.is_visible(timeout=2_000):
            call_btn = page.locator(f"li:has-text('{MENU_CALL}')").first
        if not call_btn.is_visible(timeout=2_000):
            call_btn = page.locator(f"div:has-text('{MENU_CALL}')").nth(-1)

        call_btn.click(timeout=5_000)
    except Exception:
        log("  ⚠️  'Call' option not found in menu")
        page.keyboard.press("Escape")
        time.sleep(0.3)
        page.mouse.click(0, 0)
        time.sleep(0.5)
        return ""

    # Wait until the popup shows "Call <10-digit mobile>", then read it.
    mobile = ""
    try:
        page.wait_for_function(
            r"() => /Call\s+[6-9]\d{9}(?!\d)/.test(document.body.innerText)",
            timeout=4_000,
        )
        m = re.search(r"Call\s+([6-9]\d{9})(?!\d)", page.locator("body").inner_text())
        if m:
            mobile = m.group(1)
    except Exception:
        pass  # no number on the popup → mobile stays empty

    try:
        page.keyboard.press("Escape")
        time.sleep(0.3)
        close_btn = page.locator(
            "[role='dialog'] button[aria-label='Close'], [role='dialog'] button:has-text('×'), [role='dialog'] [class*='close']"
        ).first
        if close_btn.is_visible(timeout=500):
            close_btn.click(timeout=500)
    except Exception:
        pass
    time.sleep(0.3)
    return mobile


def _read_members(page, policy_no: str) -> list:
    """
    ••• → View Insured Details → every insured member on the policy:
    [{'n', 'label', 'name', 'relation', 'dob' (DD/MM/YYYY)}]. [] if the panel didn't open.
    Adult 1 is NOT always the proposer — use self_dob() for the policyholder's DOB.
    """
    try:
        if not _click_three_dot_menu(page, policy_no):
            log(f"  ⚠️  Could not click ••• menu for insured details: {policy_no}")
            return []
        details_btn = None
        for sel in (f"text={MENU_VIEW_INSURED}", "text=/View.*Insured.*Details/i", "text=/Insured.*Details/i"):
            try:
                b = page.locator(sel).first
                if b.is_visible(timeout=1000):
                    details_btn = b
                    break
            except Exception:
                continue
        if not details_btn:
            log(f"  ⚠️  'View Insured Details' not in the menu for {policy_no}")
            page.keyboard.press("Escape")
            return []
        details_btn.click(timeout=5000)
        try:
            page.wait_for_selector(f"text=/{MEMBERS_RELATION_LABEL}/i", timeout=8000)
        except Exception:
            time.sleep(1)
        text = page.evaluate(_MEMBERS_TEXT_JS, MEMBERS_RELATION_LABEL)
        _close_panel(page)
        return parse_members(text)
    except Exception as e:
        log(f"  ⚠️  Insured details failed for {policy_no}: {e}")
        _close_panel(page)
        return []


# The smallest visible panel that holds the members (falls back to the whole page)
_MEMBERS_TEXT_JS = """(label) => {
  const re = new RegExp(label, 'i');
  const panels = [...document.querySelectorAll("[role='dialog'], [class*='drawer'], [class*='Drawer'], [class*='modal'], [class*='offcanvas'], [class*='sidebar'], [class*='panel']")]
    .filter(el => el.getClientRects().length > 0 && re.test(el.innerText || ''))   // offsetParent is null for fixed drawers
    .sort((a, b) => (a.innerText || '').length - (b.innerText || '').length);
  return (panels[0] || document.body).innerText || '';
}"""


def _close_panel(page):
    try:
        close_btn = page.locator("[aria-label='Close'], button:has-text('×'), button:has-text('✕')").first
        if close_btn.count() > 0 and close_btn.is_visible(timeout=500):
            close_btn.click()
        else:
            page.keyboard.press("Escape")
    except Exception:
        try:
            page.keyboard.press("Escape")
        except Exception:
            pass
    time.sleep(0.3)


_MEMBER_HEAD = re.compile(r"^(Adult|Child)\s*(\d+)$", re.I)
_MEMBER_LABELS = {"title", "first name", "middle name", "last name", "relation with proposer", "date of birth",
                  "height", "weight", "occupation"}


def _to_ddmmyyyy(raw: str) -> str:
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%Y/%m/%d", "%d-%b-%Y", "%d %b %Y"):
        try:
            return datetime.strptime(raw.strip(), fmt).strftime("%d/%m/%Y")
        except ValueError:
            continue
    return ""


def parse_members(text: str) -> list:
    """The View Insured Details panel's text → one dict per 'Adult N' / 'Child N' block.
    Each label is followed by its value; an empty value ('-' or nothing) stays ''."""
    lines = [l.strip() for l in (text or "").splitlines() if l.strip()]
    members, cur = [], None
    for i, line in enumerate(lines):
        head = _MEMBER_HEAD.match(line)
        if head:
            cur = {"n": len(members) + 1, "label": f"{head.group(1).title()} {head.group(2)}", "fields": {}}
            members.append(cur)
            continue
        if cur is None or line.lower() not in _MEMBER_LABELS:
            continue
        nxt = lines[i + 1] if i + 1 < len(lines) else ""
        value = "" if (nxt.lower() in _MEMBER_LABELS or _MEMBER_HEAD.match(nxt) or nxt == "-") else nxt
        cur["fields"].setdefault(line.lower(), value)
    out = []
    for m in members:
        f = m["fields"]
        name = " ".join(x for x in (f.get("first name"), f.get("middle name"), f.get("last name")) if x)
        name = re.sub(r"\s+", " ", name).strip()
        if not name and not f.get("date of birth"):
            continue
        out.append({"n": m["n"], "label": m["label"], "name": name,
                    "relation": (f.get("relation with proposer") or "").upper(),
                    "dob": _to_ddmmyyyy(f.get("date of birth") or "")})
    return out


def self_dob(members: list) -> str:
    """The policyholder's DOB: the member whose relation is SELF (wherever it is in the list);
    '' when the proposer isn't insured on this policy — a wrong DOB is worse than none."""
    return next((m["dob"] for m in members if m["relation"] == "SELF" and m["dob"]), "")


MEMBER_COLUMNS = ["policy_no", "n", "label", "name", "relation", "dob"]


def members_path() -> str:
    """renewals.csv → renewals_members.csv (every insured member, for the customer book)."""
    return os.path.splitext(CSV_PATH)[0] + "_members.csv"


def _save_members(policy_no: str, members: list):
    path = members_path()
    new = not os.path.exists(path)
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=MEMBER_COLUMNS, extrasaction="ignore")
        if new:
            w.writeheader()
        w.writerows({**m, "policy_no": policy_no} for m in members)


def _extract_dob_from_pdf(pdf_path: str) -> str:
    """Extract Adult 1 DOB directly from downloaded renewal notice PDF."""
    if not pdf_path or not os.path.exists(pdf_path):
        return ""
    try:
        import pypdf
        reader = pypdf.PdfReader(pdf_path)
        text = "\n".join([p.extract_text() or "" for p in reader.pages])
        D = r"(\d{2}-[A-Za-z]{3}-\d{4})"
        patterns = [
            re.compile(r"^\s*1\s+[A-Z0-9\.\s]+?\s+" + D, re.MULTILINE),  # '1 <NAME> DD-Mon-YYYY <AGE> Self'
            re.compile(D + r"\s+\d+\s+(?:Self|\d+)"),                     # 'DD-Mon-YYYY <AGE> Self'
            re.compile(D + r"\s+Self\b"),                                  # '… DD-Mon-YYYY Self'
            re.compile(r"^" + D + r"[A-Za-z]", re.MULTILINE),              # row starting 'DD-Mon-YYYY<NAME>'
        ]
        for rx in patterns:
            for m in rx.finditer(text):
                try:
                    dt = datetime.strptime(m.group(1), "%d-%b-%Y")
                except ValueError:
                    continue
                # An adult's DOB — skips policy start/expiry dates in the same PDF
                if 1920 <= dt.year <= datetime.now().year - 17:
                    return dt.strftime("%d/%m/%Y")
    except Exception as e:
        log(f"  ⚠️  Could not extract DOB from PDF {pdf_path}: {e}")
    return ""


def extract_addon_premium_from_text(text: str) -> str:
    """Extract optional Add-on Premium (Indian comma string) from renewal notice text, or ''."""
    import customers as _customers
    val = _customers.extract_addon_premium_from_text(text)
    return _indian_number(int(val)) if val else ""


def extract_addon_premium(pdf_path: str) -> str:
    """Extract optional Add-on Premium directly from a saved Star Health renewal notice PDF."""
    import customers as _customers
    val = _customers.extract_addon_premium(pdf_path)
    return _indian_number(int(val)) if val else ""


def extract_cumulative_bonus(pdf_path: str) -> str:
    """Extract Cumulative Bonus directly from a saved Star Health renewal notice PDF."""
    import customers as _customers
    val = _customers.extract_cumulative_bonus(pdf_path)
    return _indian_number(int(val)) if val else ""


# ─────────────────────────────────────────────────────────────
def _extract_pdf_ground_truth(pdf_path: str) -> dict:
    """
    Extracts authoritative ground truth from the official downloaded renewal notice PDF:
      - policy_no: official policy number (12-20 digits)
      - premium: exact renewal premium including taxes (with Indian comma formatting, e.g. '21,536')
      - addon_premium: optional add-on portion (e.g. '4,645') when present, else ''
      - product_type: exact policy plan name as printed by Star Health
      - dob: Adult 1 DOB (DD/MM/YYYY)
    """
    out = {
        "policy_no": "",
        "premium": "",
        "addon_premium": "",
        "cumulative_bonus": "",
        "product_type": "",
        "dob": ""
    }
    if not pdf_path or not os.path.exists(pdf_path):
        return out

    try:
        import pypdf
        reader = pypdf.PdfReader(pdf_path)
        text = "\n".join([p.extract_text() or "" for p in reader.pages])

        # 1. Authoritative Policy Number (preserves P/... slash IDs as well as 12-20 digit IDs)
        m_pol = re.search(r"Policy\s+No\s*[:\-–]?\s*([A-Za-z0-9/\-]+)", text, re.IGNORECASE)
        if m_pol:
            raw_pol = _clean_str(m_pol.group(1))
            if "/" in raw_pol:
                first_part = raw_pol.split("/")[0]
                out["policy_no"] = first_part if len(first_part) >= 8 and first_part.isdigit() else raw_pol
            else:
                out["policy_no"] = raw_pol

        # 2. Authoritative Product / Plan Name
        m_prod = re.search(r"Product\s+Name\s*[:\-–]?\s*([^\n\r]+?)(?:\s+Policy|\s+UIN|\s+Period|\n|$)", text, re.IGNORECASE)
        if m_prod:
            out["product_type"] = m_prod.group(1).strip()
        else:
            m_plan = re.search(r"Plan\s+Name\s*[:\-–]?\s*([^\n\r]+)", text, re.IGNORECASE)
            if m_plan:
                out["product_type"] = m_plan.group(1).strip()

        # 3. Authoritative Total Renewal Premium (including GST / taxes)
        prem_patterns = [
            re.compile(r"The\s+renewal\s+premium,\s+including\s+applicable\s+taxes,\s+works\s+out\s+to\s+Rs\.?\s*([0-9,]+(?:\.[0-9]{1,2})?)", re.IGNORECASE),
            re.compile(r"Total\s+Renewal\s+Premium\s+for\s+1\s+year[^\n\r0-9]*([0-9,]+(?:\.[0-9]{1,2})?)", re.IGNORECASE),
            re.compile(r"Total\s+Renewal\s+Premium[^\n\r0-9]*([0-9,]+(?:\.[0-9]{1,2})?)", re.IGNORECASE),
            re.compile(r"Gross\s+Renewal\s+Premium[^\n\r0-9]*([0-9,]+(?:\.[0-9]{1,2})?)", re.IGNORECASE),
        ]
        for rx in prem_patterns:
            m = rx.search(text)
            if m:
                raw = m.group(1).replace(",", "").strip()
                try:
                    f = float(raw)
                    val = int(f + 0.5) if f >= 0 else int(f - 0.5)
                    if val > 0:
                        out["premium"] = _indian_number(val)
                        break
                except ValueError:
                    pass

        # 4. Optional Add-on Premium & Cumulative Bonus
        out["addon_premium"] = extract_addon_premium_from_text(text)
        out["cumulative_bonus"] = extract_cumulative_bonus(pdf_path)

        # 5. Adult 1 DOB
        out["dob"] = _extract_dob_from_pdf(pdf_path)

    except Exception as e:
        log(f"  ⚠️  Could not extract ground truth from PDF {pdf_path}: {e}")

    return out


# ─────────────────────────────────────────────────────────────
# PDF download
# ─────────────────────────────────────────────────────────────

def _pdf_matches_policy(pdf_policy_no: str, expected_policy_no: str) -> bool:
    """Return True if PDF policy_no is empty (unparsed) or matches expected_policy_no."""
    if not pdf_policy_no:
        return True
    p_pdf = _clean_str(pdf_policy_no).upper()
    p_exp = _clean_str(expected_policy_no).upper()
    if p_pdf == p_exp:
        return True
    first_pdf = p_pdf.split("/")[0]
    first_exp = p_exp.split("/")[0]
    return bool(first_pdf == first_exp and len(first_exp) >= 8 and first_exp.isdigit())


def _apply_verified_pdf_ground_truth(customer: dict, gt: dict, expected_policy_no: str, log_premium: bool = False) -> None:
    """Apply PDF ground truth fields to customer without letting a mismatched PDF overwrite policy_no."""
    if gt.get("policy_no") and not _pdf_matches_policy(gt["policy_no"], expected_policy_no):
        raise ValueError(
            f"PDF policy number {gt['policy_no']} does not match card policy {expected_policy_no}"
        )
    if gt.get("premium"):
        card_prem = customer.get("premium", "")
        if log_premium and card_prem and card_prem != gt["premium"]:
            log(f"  📄 Verified Premium from official PDF: ₹{gt['premium']} (card was ₹{card_prem})")
        customer["premium"] = gt["premium"]
    if gt.get("addon_premium"):
        customer["addon_premium"] = gt["addon_premium"]
    if gt.get("cumulative_bonus"):
        customer["cumulative_bonus"] = gt["cumulative_bonus"]
    if gt.get("product_type"):
        if not customer.get("product_type") or len(gt["product_type"]) > len(customer.get("product_type", "")):
            customer["product_type"] = gt["product_type"]
    if gt.get("dob"):
        customer["dob"] = gt["dob"]


def _download_renewal_pdf(page, ctx, customer: dict) -> str:
    """
    Click ••• menu → 'Download Renewal Notice' for this customer.
    Saves as: <Customer Name> (<shortform>) <PolicyNo>.pdf in downloads/<Month Year>/
    Always opens this card's own ••• menu fresh and validates the PDF policy number
    so a customer's second policy never receives/overwrites the first policy.
    """
    policy_no    = _clean_str(customer["policy_no"])
    raw_pno      = _display_policy_no(policy_no)
    name         = sanitize_filename(_display_name(customer.get("name", "Unknown")))
    product_type = customer.get("product_type", "").strip()
    target_name  = generate_pdf_filename(name, product_type, policy_no)
    month_dir    = get_monthly_downloads_dir(customer.get("expiry_date", ""))
    final_path   = os.path.join(month_dir, target_name)

    # A fresh notice every run — Star Health may reissue it (e.g. a changed premium).
    # Reused only when it was already downloaded today (e.g. a run restarted after Stop).
    if os.path.exists(final_path) and datetime.fromtimestamp(os.path.getmtime(final_path)).date() == datetime.now().date():
        gt = _extract_pdf_ground_truth(final_path)
        try:
            _apply_verified_pdf_ground_truth(customer, gt, raw_pno)
            log("  ⏭  PDF already downloaded today, verifying and reusing it.")
            return final_path
        except ValueError as mismatch_err:
            log(f"  ⚠️  Cached PDF mismatch ({mismatch_err}) — re-downloading.")

    # Check if a PDF for this policy was already downloaded today under an older naming format
    import glob
    for existing_file in glob.glob(os.path.join(month_dir, f"*{policy_no}*.pdf")):
        if "_split" in os.path.basename(existing_file).lower() and "_split" not in policy_no.lower():
            continue
        if datetime.fromtimestamp(os.path.getmtime(existing_file)).date() == datetime.now().date():
            gt = _extract_pdf_ground_truth(existing_file)
            try:
                _apply_verified_pdf_ground_truth(customer, gt, raw_pno)
            except ValueError as mismatch_err:
                log(f"  ⚠️  Skipping mismatched existing PDF {os.path.basename(existing_file)}: {mismatch_err}")
                continue
            better_name = generate_pdf_filename(name, customer.get("product_type", ""), customer["policy_no"])
            better_path = os.path.join(month_dir, better_name)
            if existing_file != better_path:
                try:
                    safe_replace(existing_file, better_path)
                    log(f"  🔄 Renamed existing PDF from today → {better_name}")
                    return better_path
                except Exception:
                    return existing_file
            return existing_file

    target_path = final_path + ".download"   # the old notice is replaced only by a valid new PDF

    # Always open this card's own ••• menu fresh so an open menu from a prior card
    # can never download the wrong policy's PDF.
    if not _click_three_dot_menu(page, policy_no):
        raise RuntimeError(f"Could not open ••• menu for {policy_no}")

    # Click the download option
    try:
        download_btn = page.get_by_text(MENU_DOWNLOAD_NOTICE, exact=True).first
        if not download_btn.is_visible(timeout=2_000):
            download_btn = page.locator(f"text={MENU_DOWNLOAD_NOTICE}").first

        with page.expect_download(timeout=30_000) as dl_info:
            download_btn.click(timeout=5_000)
        download = dl_info.value
        log(f"  [DEBUG] Download URL length: {len(download.url)}")

        # Handle data URIs correctly
        if download.url.startswith("data:"):
            import base64
            idx = download.url.find("base64,")
            if idx != -1:
                b64_data = download.url[idx+7:]
                with open(target_path, 'wb') as f:
                    f.write(base64.b64decode(b64_data))
            else:
                download.save_as(target_path)
        else:
            download.save_as(target_path)

        # Verify after saving
        with open(target_path, 'rb') as f:
            header = f.read(4)

        if header != b'%PDF':
            log(f"  ⚠️  Downloaded file is not a pure PDF! Header: {header}")
            with open(target_path, 'rb') as f:
                content = f.read()

            pdf_start = content.find(b'%PDF-')
            if pdf_start == -1:
                log("  ❌ FATAL: Could not find PDF magic bytes in the file!")
                log(f"  First 100 bytes: {content[:100]}")
                raise RuntimeError("Downloaded file does not contain a PDF")

            pdf_end = content.rfind(b'%%EOF')
            if pdf_end != -1:
                pdf_bytes = content[pdf_start:pdf_end + 5]
            else:
                log("  ⚠️  Could not find %%EOF, extracting to end of file.")
                pdf_bytes = content[pdf_start:]

            with open(target_path, 'wb') as f:
                f.write(pdf_bytes)

            log(f"  ✅ Extracted {len(pdf_bytes)} bytes of pure PDF from the multipart response.")
        else:
            log("  ✅ SUCCESS: Valid PDF downloaded.")

        # Extract authoritative ground truth from the valid PDF and verify policy identity
        gt = _extract_pdf_ground_truth(target_path)
        _apply_verified_pdf_ground_truth(customer, gt, raw_pno, log_premium=True)
        if gt.get("product_type"):
            better_name = generate_pdf_filename(name, customer["product_type"], customer["policy_no"])
            if better_name != target_name:
                target_name = better_name
                final_path = os.path.join(month_dir, target_name)

        safe_replace(target_path, final_path)
        log(f"  📄 Verified PDF: {target_name} | Plan: {customer.get('product_type', '')} | Prem: ₹{customer.get('premium', '')}")
        return final_path
    except Exception as e:
        if os.path.exists(target_path):
            os.remove(target_path)
        if "has been closed" in str(e):
            raise
        log(f"  ⚠️  Download failed: {e}")
        raise RuntimeError(f"Could not download PDF for {policy_no}")


# ─────────────────────────────────────────────────────────────

if __name__ == "__main__":
    # Exit code 1 tells the backend Phase 1 failed (it then checks what was scraped).
    sys.exit(0 if run_scraper() else 1)