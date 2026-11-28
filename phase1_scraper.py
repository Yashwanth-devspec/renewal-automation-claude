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
"""

import os
import re
import sys
import time
import signal
import csv
import shutil
import subprocess
import json
from typing import Optional, List
from datetime import datetime, timedelta
from pathlib import Path
from calendar import monthrange

import pandas as pd
from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

from config import (
    CHROME_USER_DATA_DIR, PROFILE_DIR,
    STARHEALTH_URL, RENEWAL_DAYS_AHEAD,
    DOWNLOADS_DIR, CSV_PATH,
    BASE_DIR,
    HEADLESS, SLOW_MO_MS,
)

CHROME_BINARY = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
DEBUG_PORT    = 9222
STOP_FLAG     = os.path.join(BASE_DIR, ".stop_requested")

# Let the backend's terminate() unwind through `finally` so Chrome is closed.
signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))

# ── Mode flags ─────────────────────────────────────────────────────────────────
# notice  → full run: card data, mobile, DOB, PDF download
# reminder → fast:   card data, mobile only — no DOB, no PDF
# grace   → grace tab scrape: card data, mobile — no DOB, no PDF, no date filter
#            (grace tab ••• menu does not expose View Insured Details for lapsed policies)
RENEWAL_MODE  = os.environ.get("RENEWAL_MODE", "notice").strip().lower()
SKIP_DOWNLOAD = (RENEWAL_MODE in ("reminder", "grace"))  # no PDF in reminder or grace
SKIP_DOB      = (RENEWAL_MODE in ("reminder", "grace"))  # DOB only scraped in notice mode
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
    path = os.path.join(BASE_DIR, "downloads", month.strftime("%B %Y"))  # "November 2026"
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
    "scraped_at",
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
        # Ensure all expected columns exist
        for col in COLUMNS:
            if col not in df.columns:
                df[col] = ""
        # Clean any formula or quote wrappers from numbers
        if "policy_no" in df.columns:
            df["policy_no"] = df["policy_no"].apply(_clean_str)
        if "mobile" in df.columns:
            df["mobile"] = df["mobile"].apply(_clean_str)
        return df
    return pd.DataFrame(columns=COLUMNS)


def save_csv_safe(df: pd.DataFrame, path: str):
    """Atomically write dataframe to CSV."""
    tmp_path = f"{path}.tmp"
    df.to_csv(tmp_path, index=False)
    os.replace(tmp_path, path)


def save_csv(df: pd.DataFrame):
    df = df.copy()
    if "sum_insured_raw" in df.columns:
        df = df.drop(columns=["sum_insured_raw"])
    if "policy_no" in df.columns:
        df["policy_no"] = df["policy_no"].apply(_clean_str)
    if "mobile" in df.columns:
        df["mobile"] = df["mobile"].apply(_clean_str)
    df["sl_no"] = range(1, len(df) + 1)
    # Reorder columns — only include columns that exist
    ordered = [c for c in COLUMNS if c in df.columns]
    remaining = [c for c in df.columns if c not in COLUMNS]
    df = df[ordered + remaining]
    save_csv_safe(df, CSV_PATH)
    log(f"CSV saved → {CSV_PATH}  ({len(df)} records)")


def upsert_row(df: pd.DataFrame, row: dict) -> pd.DataFrame:
    """Add row or update existing by policy_no."""
    row["policy_no"] = _clean_str(row.get("policy_no", ""))
    row["mobile"] = _clean_str(row.get("mobile", ""))
    mask = df["policy_no"] == row["policy_no"]
    if mask.any():
        for k, v in row.items():
            df.loc[mask, k] = v
    else:
        df = pd.concat([df, pd.DataFrame([row])], ignore_index=True)
    return df


# ─────────────────────────────────────────────────────────────
# Chrome profile setup
# ─────────────────────────────────────────────────────────────

def _close_chrome_gracefully(chrome_proc=None):
    """Quit Chrome like Cmd+Q, so the portal login is saved and no extra tabs come
    back next time. Force-quit only if it hangs."""
    try:
        import urllib.request
        from websockets.sync.client import connect
        with urllib.request.urlopen(f"http://127.0.0.1:{DEBUG_PORT}/json/version", timeout=2) as r:
            ws_url = json.loads(r.read())["webSocketDebuggerUrl"]
        with connect(ws_url, open_timeout=3) as ws:
            ws.send(json.dumps({"id": 1, "method": "Browser.close"}))
        for _ in range(40):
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
            time.sleep(2)
        except Exception:
            pass


def _build_temp_profile() -> str:
    """
    Copy the chosen Chrome profile into a fresh temp directory.
    The temp dir is structured so Chrome sees it as a valid user-data-dir
    with a single 'Default' profile (which is our agent's profile).

    Returns the path to the temp user-data-dir.
    """
    TEMP_DIR = os.path.join(BASE_DIR, "temp_chrome_profile")

    if os.path.exists(TEMP_DIR):
        log("Reusing existing temp profile...")
        return TEMP_DIR

    log("Creating fresh temp profile...")

    src_profile = Path(CHROME_USER_DATA_DIR) / PROFILE_DIR
    if not src_profile.exists():
        raise FileNotFoundError(
            f"Chrome profile '{PROFILE_DIR}' not found at:\n  {src_profile}\n"
            f"Check PROFILE_DIR in config.py.\n"
            f"Available profiles: {[p.name for p in Path(CHROME_USER_DATA_DIR).iterdir() if p.is_dir()]}"
        )

    # Wipe and recreate the temp dir cleanly
    # if os.path.exists(TEMP_DIR):
    #     shutil.rmtree(TEMP_DIR)
    os.makedirs(TEMP_DIR, exist_ok=True)

    # Copy the profile as "Default" (Chrome's default profile slot in a new user-data-dir)
    dst_profile = Path(TEMP_DIR) / "Default"
    log(f"Copying Chrome profile '{PROFILE_DIR}' → temp Default…")
    def copy_ignoring_missing(src, dst, *, follow_symlinks=True):
        try:
            shutil.copy2(src, dst, follow_symlinks=follow_symlinks)
        except FileNotFoundError:
            pass

    shutil.copytree(str(src_profile), str(dst_profile), copy_function=copy_ignoring_missing)

    # Copy Local State so Chrome accepts the user-data-dir
    local_state_src = Path(CHROME_USER_DATA_DIR) / "Local State"
    if local_state_src.exists():
        # Patch Local State: set last_active_profiles to just Default
        try:
            with open(local_state_src, "r", encoding="utf-8") as f:
                ls = json.load(f)
            # Make sure Chrome opens Default profile on first launch
            ls.setdefault("profile", {})["last_used"] = "Default"
            ls["profile"]["last_active_profiles"] = ["Default"]
            # Remove info_cache for all profiles except Default-equivalent
            # (prevents Chrome from showing profile picker)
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

    log("  ✅ Chrome profile ready.")
    return TEMP_DIR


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
    log(f"🗑️  renewals.csv cleared — starting fresh scrape")

    log(f"Mode: {RENEWAL_MODE}  (skip_download={SKIP_DOWNLOAD})")

    # ── 1. Build temp Chrome profile ──────────────────────────
    try:
        temp_dir = _build_temp_profile()
    except Exception as e:
        log(f"❌ Could not build Chrome profile: {e}")
        return False

    # ── 2. Close any Chrome still on the debug port (properly first) ──
    _close_chrome_gracefully()
    try:
        subprocess.run(
            ["pkill", "-f", f"remote-debugging-port={DEBUG_PORT}"],
            check=False, capture_output=True
        )
        time.sleep(1)
    except Exception:
        pass

    # ── 3. Launch Chrome with CDP ──────────────────────────────
    log("Launching Chrome with CDP enabled…")
    chrome_args = [
        CHROME_BINARY,
        f"--remote-debugging-port={DEBUG_PORT}",
        f"--user-data-dir={temp_dir}",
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
    time.sleep(3)  # give Chrome time to start up

    success = False
    try:
        _run_with_playwright(chrome_proc, df)
        success = True
    except Exception as e:
        log(f"❌ Fatal error during scraping: {e}")
        import traceback; traceback.print_exc()
    finally:
        _close_chrome_gracefully(chrome_proc)   # properly, so the portal login is saved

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

    return success or csv_has_data


def _run_with_playwright(chrome_proc, df: pd.DataFrame):
    with sync_playwright() as p:
        # ── Connect to Chrome via CDP (retry up to 30s) ─────────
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
        try:   # behave as if Chrome is in front, so the portal's menus work while the Mac is in use
            page.context.new_cdp_session(page).send("Emulation.setFocusEmulationEnabled", {"enabled": True})
        except Exception as e:
            log(f"  ⚠️  Could not keep the page active in the background: {e}")

        log(f"Current URL: {page.url} | Title: {page.title()}")

        # ── Navigate to portal ──────────────────────────────────
        log(f"Navigating to {STARHEALTH_URL} …")
        page.goto(STARHEALTH_URL, wait_until="domcontentloaded", timeout=60_000)

        # Wait for page to settle (React SPA needs time after DOMContentLoaded)
        _wait_for_page_ready(page, timeout_ms=20_000)

        log(f"After navigation — URL: {page.url} | Title: {page.title()}")

        # ── Login check ─────────────────────────────────────────
        if _is_login_page(page):
            log("")
            log("=" * 60)
            log("  ACTION REQUIRED — Please log in to Star Health portal.")
            log("  The Chrome window is open. Enter your credentials.")
            log("=" * 60)
            log("Waiting up to 3 minutes for login to complete…")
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
                    timeout=180_000
                )
                time.sleep(3)
                log("✅ Login detected. Continuing…")
            except PWTimeout:
                raise RuntimeError("Timed out waiting for the portal login (3 minutes)")

        # ── Navigate to Renewals with next-month filter ────────────
        log("Navigating to Renewals page…")
        _navigate_to_renewals(page)

        # ── Scrape + process all cards in one pass ─────────────────
        # IMPORTANT: We process each card while it's visible in the DOM.
        # The portal uses virtual scroll — cards get unmounted when scrolled away.
        # So we cannot scrape first, then click — we must do both in-place.
        log("Starting card processing (scrape + mobile + PDF for each card)…")
        df = _process_all_cards(page, ctx, df)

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
        menu_item = page.get_by_text("Call", exact=True) \
            .or_(page.get_by_text("Download Renewal Notice", exact=True)) \
            .or_(page.get_by_text("View Insured Details")) \
            .filter(visible=True).first
        if menu_item.is_visible(timeout=200):
            page.keyboard.press("Escape")
            time.sleep(0.2)
    except Exception:
        pass


def _scroll_cards_down(page, step_px: int = 500) -> bool:
    """
    Scroll the renewal card list down by ~one half-viewport (`step_px`) so
    virtual-scroll containers never jump over adjacent cards.
    Returns True if any scroll container (or window) actually moved down.
    """
    _dismiss_open_menus(page)
    try:
        moved = page.evaluate("""
        (step) => {
            // Find the scrollable container holding the renewal cards
            const labels = [...document.querySelectorAll('*')].filter(
                el => el.children.length === 0 &&
                      /Policy\\s*(?:Number|No)/i.test((el.textContent || '').trim()) &&
                      el.getClientRects().length > 0
            );
            let scroller = null;
            if (labels.length > 0) {
                let p = labels[0].parentElement;
                while (p && p !== document.body && p !== document.documentElement) {
                    const st = getComputedStyle(p);
                    if ((st.overflowY === 'auto' || st.overflowY === 'scroll') &&
                        p.scrollHeight > p.clientHeight + 20) {
                        scroller = p;
                        break;
                    }
                    p = p.parentElement;
                }
            }
            const target = scroller || document.scrollingElement || document.documentElement;
            const before = target ? target.scrollTop : window.scrollY;
            if (scroller) {
                scroller.scrollTop += step;
                if (scroller.scrollTop > before) return true;
            }
            window.scrollBy(0, step);
            const after = target ? target.scrollTop : window.scrollY;
            return after > before;
        }
        """, step_px)
        if moved:
            return True
    except Exception:
        pass

    # Fallback: mouse wheel without relying on `.last.hover()` succeeding
    try:
        vp = page.viewport_size or {"width": 1280, "height": 800}
        page.mouse.move(vp["width"] // 2, vp["height"] // 2)
        page.mouse.wheel(delta_x=0, delta_y=step_px)
        return True
    except Exception as e:
        log(f"  [DEBUG] Scroll failed: {e}")
        return False


def _process_all_cards(page, ctx, df: pd.DataFrame) -> pd.DataFrame:
    """
    Single-pass over all renewal cards:
      1. Find currently visible cards
      2. For each new card (not in seen_ids): extract data, get mobile,
         and (in notice mode only) download PDF
      3. Scroll down incrementally so virtual scroll never skips cards
      4. Repeat until no new cards appear

    Every unique policy_no gets its own row in renewals.csv—customers with
    multiple policies (same name, mobile, DOB) are all scraped independently.
    """
    seen_ids        = set()
    seen_name_counts = {}
    total_processed = 0
    no_new_streak   = 0
    MAX_TEST_CARDS  = 9999
    stopped         = False

    while True:
        # Get all currently visible policy numbers on the page
        visible_policies = _get_visible_policy_numbers(page)
        log(f"  Visible policies: {visible_policies}")

        added_this_round = 0
        for raw_policy_no in visible_policies:
            policy_no = _clean_str(raw_policy_no)
            if not policy_no or policy_no in seen_ids:
                continue
            if os.path.exists(STOP_FLAG):
                log("🛑 Stop requested — ending scrape. Customers scraped so far are kept.")
                stopped = True
                break
            seen_ids.add(policy_no)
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
                total_processed -= 1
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
            if SKIP_DOWNLOAD:
                log(f"  ⏭  Skipping PDF download ({RENEWAL_MODE} mode)")
            else:
                for attempt in (1, 2):
                    try:
                        card_data["pdf_path"] = _download_renewal_pdf(page, ctx, card_data)
                        log(f"  📄 PDF: {card_data['pdf_path']}")
                        break
                    except Exception as e:
                        log(f"  ⚠️  PDF download attempt {attempt}/2 failed: {e}")
                        try:
                            page.keyboard.press("Escape")
                            time.sleep(1)
                        except Exception:
                            pass
                if not card_data["pdf_path"]:
                    # Keep scraping the rest; phase 2 won't message this customer.
                    card_data["send_status"] = "PDF failed"
                    log(f"  ❌  No PDF for {policy_no} — marked 'PDF failed', continuing.")

            # ── DOB (Adult 1) — notice mode only ────────────────────
            # If not already extracted from the PDF ground truth,
            # open the portal's View Insured Details panel as fallback.
            if not SKIP_DOB:
                if not card_data.get("dob") and card_data.get("pdf_path"):
                    card_data["dob"] = _extract_dob_from_pdf(card_data["pdf_path"])
                if not card_data.get("dob"):
                    card_data["dob"] = _get_adult1_dob(page, policy_no)
                log(f"  📅 DOB: {card_data.get('dob') or '(not found)'}")

            # "No" = this mode still has to send it; "" = not applicable to this run
            card_data["notice_sent"]   = "No" if RENEWAL_MODE == "notice" else ""
            card_data["reminder_sent"] = "No" if RENEWAL_MODE == "reminder" else ""
            card_data["send_whatsapp"] = "" if IS_GRACE else "Yes"

            card_data["scraped_at"] = datetime.now().isoformat(timespec="seconds")
            df = upsert_row(df, card_data)
            save_csv(df)
            log(f"  ⏱  {time.time() - card_start:.1f}s for this customer")
            time.sleep(0.1)  # minimal settle — was 0.5s, no need to wait longer

        log(f"  Round complete: {added_this_round} new card(s). Total: {total_processed}")

        if stopped or total_processed >= MAX_TEST_CARDS:
            break

        if added_this_round == 0:
            no_new_streak += 1
            if no_new_streak >= 4:
                log("  No new cards after 4 scrolls — done.")
                break
        else:
            no_new_streak = 0

        # Scroll incrementally (~500 px) so virtual-scroll containers never skip rows
        _scroll_cards_down(page, step_px=500)

        # Wait for lazy/virtual-scroll cards to mount
        deadline = time.time() + 3.5
        while time.time() < deadline:
            if any(_clean_str(p) not in seen_ids for p in _get_visible_policy_numbers(page)):
                break
            time.sleep(0.25)

    # Reminder mode needs no "who paid" bookkeeping: Star Health drops paid
    # customers from the list, so everyone scraped above is still unpaid.
    log(f"\n\u2705 Processed {total_processed} customer(s) total.")
    return df


def _get_visible_policy_numbers(page) -> List[str]:
    """
    Return a list of all policy numbers currently visible on the page.
    Uses the 'Policy Number' label text node as anchor and stops before
    entering multi-card parent containers so adjacent cards never collide.
    """
    return page.evaluate("""
    () => {
        const results = [];
        const seen = new Set();
        const isVisible = el => el && el.getClientRects().length > 0;
        const all = document.querySelectorAll('*');
        for (const el of all) {
            if (!isVisible(el)) continue;
            if (el.children.length > 0) continue;    // must be a leaf text node
            const rawText = (el.textContent || '').replace(/\\u00a0/g, ' ').trim();
            const normLabel = rawText.replace(/[:\\s]+$/g, '').toLowerCase();
            if (normLabel !== 'policy number' && normLabel !== 'policy no') continue;

            // Walk up up to 5 levels, stopping BEFORE a multi-card container
            let parent = el.parentElement;
            for (let i = 0; i < 5; i++) {
                if (!parent) break;
                const pText = (parent.innerText || '').replace(/\\u00a0/g, ' ');
                const labelMatches = pText.match(/Policy\\s*(?:Number|No)\\b/gi) || [];
                if (labelMatches.length > 1) break;

                const mAnchor = pText.match(/Policy\\s*(?:Number|No)\\s*[:\\n\\r\\t]*\\s*(\\d{10,20}|[A-Z0-9]{1,4}\\/\\d[\\d\\/-]{6,25})/i);
                if (mAnchor) {
                    const pno = mAnchor[1].trim();
                    if (!seen.has(pno)) { seen.add(pno); results.push(pno); }
                    break;
                }
                // Fallback to 10-20 digit number
                const m = pText.match(/\\b(\\d{10,20})\\b/);
                if (m) {
                    const pno = m[1].trim();
                    if (!seen.has(pno)) { seen.add(pno); results.push(pno); }
                    break;
                }
                parent = parent.parentElement;
            }
        }
        return results;
    }
    """)


def _extract_single_card(page, policy_no: str) -> Optional[dict]:
    """
    Extract all data from the card containing policy_no.
    Walks up from the policy number text to find the card container, stopping
    before any multi-card ancestor so duplicate-name cards stay isolated.
    Returns a dict with name, policy_no, expiry_date, premium.
    """
    result = page.evaluate("""
    (policyNo) => {
        // Find the element whose text IS the policy number (prefer visible leaf node)
        let policyEl = null;
        for (const el of document.querySelectorAll('*')) {
            if (el.children.length === 0) {
                const t = (el.textContent || '').trim();
                const norm = t.replace(/\\D/g, '');
                if (t === policyNo || (norm && norm === policyNo)) {
                    policyEl = el;
                    if (el.getClientRects().length > 0) break;
                }
            }
        }
        if (!policyEl) return null;

        // Walk up to find the single-card container (stop before wrapping >1 card)
        let card = null;
        let cur = policyEl.parentElement;
        for (let i = 0; i < 10; i++) {
            if (!cur) break;
            const t = (cur.innerText || '').replace(/\\u00a0/g, ' ');
            const labelCount = (t.match(/Policy\\s*(?:Number|No)\\b/gi) || []).length;
            if (labelCount > 1) break;
            if ((t.includes('Expiry Date') || t.includes('Grace Expiry')) &&
                (t.includes('Total Premium') || t.includes('Renewal Premium'))) {
                card = cur;
                break;
            }
            cur = cur.parentElement;
        }
        if (!card) return null;

        const cardText = card.innerText;
        console.log('CARD TEXT:', cardText.slice(0, 400));

        // Extract customer name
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
        const expMatch = cardText.match(/Expiry Date\\s*\\n?\\s*(\\d{1,2}[-/]\\d{1,2}[-/]\\d{4})/);
        const expiry = expMatch ? expMatch[1] : '';

        // Extract grace expiry (visible on Grace tab cards as "Grace Expiry")
        const graceMatch = cardText.match(/Grace Expiry\\s*\\n?\\s*(\\d{1,2}[-/]\\d{1,2}[-/]\\d{4})/);
        const graceExpiry = graceMatch ? graceMatch[1] : '';

        // Extract premium — multi-pattern robust match
        let premium = '';
        const premRegexes = [
            /(?:Total\\s*Renewal\\s*Premium|Renewal\\s*Premium|Total\\s*Premium|Total\\s*Amount)\\s*[:\\-]?\\s*[\\n\\r\\t]*\\s*(?:[₹\\u20b9]|Rs\\.?|INR)?\\s*([\\d,]+(?:\\.\\d+)?)/i,
            /(?:Total\\s*Premium|Renewal\\s*Premium)[\\s\\S]{1,50}?(?:[₹\\u20b9]|Rs\\.?|INR)\\s*([\\d,]+(?:\\.\\d+)?)/i,
            /(?:[₹\\u20b9]|Rs\\.?|INR)\\s*([\\d,]+(?:\\.\\d+)?)\\s*[\\n\\r\\t]*\\s*(?:Total\\s*Premium|Renewal\\s*Premium)/i
        ];
        for (const rx of premRegexes) {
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
        for (let i = 0; i < lines.length; i++) {
            if (lines[i].toLowerCase() === 'sum insured') {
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
            const siMatch = cardText.match(/(?:^|\\n)\\s*Sum Insured\\s*\\n?\\s*(₹?[\\d,.]+(?:\\s*(?:Lakh|Lac|Crore|Cr))?)/i);
            if (siMatch) {
                sumInsuredRaw = siMatch[1].trim();
            }
        }

        return { name, policy_no: policyNo, expiry_date: expiry, grace_expiry: graceExpiry, premium, product_type: productType, sum_insured_raw: sumInsuredRaw };
    }
    """, policy_no)

    if result and result.get('name'):
        # Portal sometimes shows "NAME -" — drop trailing dashes/commas (it lands in the greeting)
        result['name'] = re.sub(r"[\s\-–,]+$", "", result['name'])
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

    if any(kw in url   for kw in ("login", "sso", "sign-in", "auth")):
        return True
    if any(kw in title for kw in ("login", "sso", "sign in")):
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
            f"{STARHEALTH_URL}/renewal"
            f"?appliedFilter={encoded}"
            f"&renewalType=upcoming&renewalSubType=defaults"
        )
        log(f"  Navigating to Renewals with date filter pre-applied in URL")
        log(f"    Range: {env_from} → {env_to}")
    else:
        renewal_url = f"{STARHEALTH_URL}/renewal"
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

    if "/renewal" not in page.url:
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

    if IS_GRACE:
        # Grace mode: click the 'Grace' tab — no date filter needed
        try:
            grace_tab = page.locator("text=Grace").first
            if grace_tab.is_visible(timeout=4_000):
                grace_tab.click()
                time.sleep(2)
                log("  ✅ Clicked 'Grace' tab")
        except Exception:
            log("  ⚠️  Could not click 'Grace' tab — scraping whatever is visible")
    else:
        # Notice / Reminder: click Upcoming tab
        try:
            upcoming = page.locator("text=Upcoming").first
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
            () => {
                const els = document.querySelectorAll('p, span, div, button, li');
                for (const el of els) {
                    if ((el.textContent || '').trim() === 'Expiry In') {
                        el.click();
                        return true;
                    }
                }
                return false;
            }
        """)
        time.sleep(2)
    except Exception as e:
        log(f"  Could not click Expiry In (JS): {e}")
        return False

    if not clicked_expiry:
        log("  Could not find 'Expiry In' element in DOM")
        return False

    # CLICK CUSTOM DATE — also use JS click to be safe
    try:
        clicked_custom = page.evaluate("""
            () => {
                const els = document.querySelectorAll('p, span, div, button, li, label');
                for (const el of els) {
                    if ((el.textContent || '').trim() === 'Custom Date') {
                        el.click();
                        return true;
                    }
                }
                return false;
            }
        """)
        time.sleep(1.5)
        if not clicked_custom:
            log("  Could not find 'Custom Date' element in DOM")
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
    Find the card for policy_no and click its ••• button.
    Dismisses any previously open menu first so clicks never hit another card's menu.
    """
    try:
        _dismiss_open_menus(page)

        # Scroll the policy number into view
        policy_text = page.locator(f"text={policy_no}").first
        policy_text.scroll_into_view_if_needed(timeout=5_000)
        time.sleep(0.2)  # brief settle after scroll

        # Find the single card container for this policy_no (supporting Total Premium / Renewal Premium
        # and Expiry Date / Grace Expiry while excluding outer wrappers enclosing >1 card)
        card = page.locator(
            f"xpath=//*[text()='{policy_no}' or contains(text(), '{policy_no}')]"
            f"/ancestor::div[(contains(., 'Total Premium') or contains(., 'Renewal Premium'))"
            f" and (contains(., 'Expiry Date') or contains(., 'Grace Expiry'))"
            f" and count(.//*[contains(text(), 'Policy Number') or contains(text(), 'Policy No')]) <= 1]"
        ).last

        # Click the ••• SVG
        three_dots = card.locator("svg.iconify, svg").first
        three_dots.click(timeout=5_000, force=True)

        # Wait for any menu item to show. (The old "text=A, text=B" selector was
        # read as ONE text and never matched, costing 3.8s per menu open.)
        try:
            page.get_by_text("Call", exact=True) \
                .or_(page.get_by_text("Download Renewal Notice", exact=True)) \
                .or_(page.get_by_text("View Insured Details")) \
                .filter(visible=True).first.wait_for(timeout=3_000)
        except Exception:
            time.sleep(0.5)  # fallback if the menu text differs
        return True
    except Exception as e:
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
        call_btn = page.get_by_text("Call", exact=True).first
        if not call_btn.is_visible(timeout=2_000):
            call_btn = page.locator("text=Call").first
        if not call_btn.is_visible(timeout=2_000):
            call_btn = page.locator("li:has-text('Call')").first
        if not call_btn.is_visible(timeout=2_000):
            call_btn = page.locator("div:has-text('Call')").nth(-1)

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
        close_btn = page.locator("button[aria-label='Close'], button:has-text('×'), [class*='close']").first
        if close_btn.is_visible(timeout=500):
            close_btn.click(timeout=500)
    except Exception:
        pass
    time.sleep(0.3)
    return mobile


def _get_adult1_dob(page, policy_no: str) -> str:
    """
    Opens View Insured Details panel, extracts Adult 1 DOB.
    Returns DOB as DD/MM/YYYY string or empty string on failure.
    """
    try:
        if not _click_three_dot_menu(page, policy_no):
            log(f"  ⚠️  Could not click ••• menu for DOB: {policy_no}")
            return ""

        # Click View Insured Details
        details_btn = None
        for sel in [
            "text=/View.*Insured.*Details/i",
            "text=/Insured.*Details/i",
            "text=/Member.*Details/i",
            "text=/Insured.*Member/i",
            "li:has-text('Insured')",
            "div:has-text('Insured Details')",
            "button:has-text('Insured Details')",
            "[role='menuitem']:has-text('Insured')",
        ]:
            try:
                b = page.locator(sel).first
                if b.is_visible(timeout=1000):
                    details_btn = b
                    break
            except Exception:
                continue

        if not details_btn:
            log(f"  ⚠️  'View Insured Details' not visible in menu for {policy_no}")
            page.keyboard.press("Escape")
            return ""

        details_btn.click(timeout=5000)

        # Wait for the insured details panel to actually render
        try:
            page.wait_for_selector(
                "text=/Date of Birth|DOB|Insured Details/i",
                timeout=5000
            )
        except Exception:
            time.sleep(0.8)  # fallback

        # Extract Adult 1 DOB via comprehensive JavaScript strategies
        dob_raw = page.evaluate("""
        () => {
            const modal = document.querySelector(
                "[role='dialog'], [class*='drawer'], [class*='modal'], [class*='panel'], [class*='popup']"
            ) || document.body;

            const modalText = modal.innerText || '';

            // Strategy 1: Direct regex on text for label + date
            const regexList = [
                /(?:Date\s*of\s*Birth|DOB|D\.O\.B)\s*[:\n\r\t]+\s*([0-9]{1,4}[-/][0-9A-Za-z]{2,3}[-/][0-9]{2,4})/i,
                /(?:Date\s*of\s*Birth|DOB|D\.O\.B)[\s\S]{1,40}?([0-9]{1,4}[-/][0-9A-Za-z]{2,3}[-/][0-9]{2,4})/i
            ];
            for (const r of regexList) {
                const m = modalText.match(r);
                if (m && m[1]) {
                    return m[1].trim();
                }
            }

            // Strategy 2: Walk DOM leaf elements inside modal
            const allEls = Array.from(modal.querySelectorAll('*'));
            for (let i = 0; i < allEls.length; i++) {
                const el = allEls[i];
                if (el.children.length > 0) continue;
                const txt = (el.textContent || '').trim();
                if (/^(Date\s*of\s*Birth|DOB|D\.O\.B)[:]?$/i.test(txt)) {
                    for (let j = i + 1; j < Math.min(i + 10, allEls.length); j++) {
                        const siblingText = (allEls[j].textContent || '').trim();
                        const dateMatch = siblingText.match(/\b([0-9]{1,4}[-/][0-9A-Za-z]{2,3}[-/][0-9]{2,4})\b/);
                        if (dateMatch) {
                            return dateMatch[1];
                        }
                    }
                    let parent = el.parentElement;
                    if (parent && parent.nextElementSibling) {
                        const nextText = (parent.nextElementSibling.textContent || '').trim();
                        const dateMatch = nextText.match(/\b([0-9]{1,4}[-/][0-9A-Za-z]{2,3}[-/][0-9]{2,4})\b/);
                        if (dateMatch) return dateMatch[1];
                    }
                }
            }

            // Strategy 3: Check input fields inside modal
            const inputs = modal.querySelectorAll('input');
            for (const inp of inputs) {
                const val = inp.value || '';
                if (/^[0-9]{1,4}[-/][0-9]{1,2}[-/][0-9]{2,4}$/.test(val)) {
                    return val;
                }
            }

            return '';
        }
        """)

        print(f"  📅 DOB raw value: '{dob_raw}'")

        # Close panel — prefer explicit close button, fallback to Escape
        try:
            close_btn = page.locator(
                "[aria-label='Close'], button:has-text('×'), "
                "button:has-text('✕')"
            ).first
            if close_btn.count() > 0 and close_btn.is_visible(timeout=500):
                close_btn.click()
            else:
                page.keyboard.press("Escape")
        except Exception:
            page.keyboard.press("Escape")

        time.sleep(0.3)  # brief settle before next action

        if not dob_raw:
            return ""

        # Convert to DD/MM/YYYY
        from datetime import datetime
        for fmt in ["%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%Y/%m/%d", "%d-%b-%Y", "%d/%b/%Y"]:
            try:
                dt = datetime.strptime(dob_raw.strip(), fmt)
                return dt.strftime("%d/%m/%Y")
            except:
                continue

        return dob_raw.strip()

    except Exception as e:
        print(f"  ⚠️  DOB extraction failed for {policy_no}: {e}")
        try:
            page.keyboard.press("Escape")
            time.sleep(0.3)
        except:
            pass
        return ""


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


def _extract_pdf_ground_truth(pdf_path: str) -> dict:
    """
    Extracts authoritative ground truth from the official downloaded renewal notice PDF:
      - policy_no: official policy number (12-20 digits)
      - premium: exact renewal premium including taxes (with Indian comma formatting, e.g. '21,536')
      - product_type: exact policy plan name as printed by Star Health
      - dob: Adult 1 DOB (DD/MM/YYYY)
    """
    out = {"policy_no": "", "premium": "", "product_type": "", "dob": ""}
    if not pdf_path or not os.path.exists(pdf_path):
        return out
    try:
        import pypdf
        reader = pypdf.PdfReader(pdf_path)
        text = "\n".join([p.extract_text() or "" for p in reader.pages])

        # 1. Policy Number (preserve full alphanumeric/slash IDs instead of truncating "P/..." -> "P")
        pol_m = re.search(r"Policy\s*No\s*:\s*([A-Za-z0-9/\-]+)", text, re.I)
        if pol_m:
            raw_pol = _clean_str(pol_m.group(1))
            if "/" in raw_pol:
                first_part = raw_pol.split("/")[0]
                out["policy_no"] = first_part if len(first_part) >= 8 and first_part.isdigit() else raw_pol
            else:
                out["policy_no"] = raw_pol

        # 2. Final Renewal Premium (includes taxes)
        prem_patterns = [
            re.compile(r"The renewal premium.*?works out to Rs\.\s*([\d,]+(?:\.\d+)?)/-", re.I),
            re.compile(r"Total Renewal Premium for \d+ year\**\s*([\d,]+(?:\.\d+)?)", re.I),
            re.compile(r"Total Renewal Premium\s*[:\-]?\s*(?:Rs\.?)?\s*([\d,]+(?:\.\d+)?)", re.I),
            re.compile(r"Total\s+([\d,]+)\s+Applicable Tax", re.I),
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

        # 3. Product Type
        prod_m = re.search(r"notice that (?:your\s+)?(.*?)\s+is due", text, re.I)
        if prod_m:
            out["product_type"] = prod_m.group(1).strip()

        # 4. Adult 1 DOB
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
            _apply_verified_pdf_ground_truth(customer, gt, policy_no)
            log(f"  ⏭  PDF already downloaded today, verifying and reusing it.")
            return final_path
        except ValueError as mismatch_err:
            log(f"  ⚠️  Cached PDF mismatch ({mismatch_err}) — re-downloading.")

    # Check if a PDF for this policy was already downloaded today under an older naming format
    import glob
    for existing_file in glob.glob(os.path.join(month_dir, f"*{policy_no}*.pdf")):
        if datetime.fromtimestamp(os.path.getmtime(existing_file)).date() == datetime.now().date():
            gt = _extract_pdf_ground_truth(existing_file)
            try:
                _apply_verified_pdf_ground_truth(customer, gt, policy_no)
            except ValueError as mismatch_err:
                log(f"  ⚠️  Skipping mismatched existing PDF {os.path.basename(existing_file)}: {mismatch_err}")
                continue
            better_name = generate_pdf_filename(name, customer.get("product_type", ""), customer["policy_no"])
            better_path = os.path.join(month_dir, better_name)
            if existing_file != better_path:
                try:
                    os.replace(existing_file, better_path)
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
        download_btn = page.get_by_text("Download Renewal Notice", exact=True).first
        if not download_btn.is_visible(timeout=2_000):
            download_btn = page.locator("text=Download Renewal Notice").first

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
            # The server returned a multipart/form-data response. We must extract the PDF bytes.
            with open(target_path, 'rb') as f:
                content = f.read()

            # Find where the actual PDF starts and ends
            pdf_start = content.find(b'%PDF-')
            if pdf_start == -1:
                log(f"  ❌ FATAL: Could not find PDF magic bytes in the file!")
                log(f"  First 100 bytes: {content[:100]}")
                raise RuntimeError("Downloaded file does not contain a PDF")

            # Often PDFs end with %%EOF
            pdf_end = content.rfind(b'%%EOF')
            if pdf_end != -1:
                pdf_bytes = content[pdf_start:pdf_end + 5]
            else:
                # If %%EOF is missing, just strip the multipart boundary at the end if possible,
                # or just use everything from %PDF- onwards (which might have trailing boundary junk but often works)
                log("  ⚠️  Could not find %%EOF, extracting to end of file.")
                pdf_bytes = content[pdf_start:]

            # Overwrite with pure PDF bytes
            with open(target_path, 'wb') as f:
                f.write(pdf_bytes)

            log(f"  ✅ Extracted {len(pdf_bytes)} bytes of pure PDF from the multipart response.")
        else:
            log(f"  ✅ SUCCESS: Valid PDF downloaded.")

        # Extract authoritative ground truth from the valid PDF and verify policy identity
        gt = _extract_pdf_ground_truth(target_path)
        _apply_verified_pdf_ground_truth(customer, gt, policy_no, log_premium=True)
        if gt.get("product_type"):
            better_name = generate_pdf_filename(name, customer["product_type"], customer["policy_no"])
            if better_name != target_name:
                target_name = better_name
                final_path = os.path.join(month_dir, target_name)

        os.replace(target_path, final_path)
        log(f"  📄 Verified PDF: {target_name} | Plan: {customer.get('product_type', '')} | Prem: ₹{customer.get('premium', '')}")
        return final_path
    except Exception as e:
        log(f"  ⚠️  Download failed: {e}")
        if os.path.exists(target_path):
            os.remove(target_path)
        raise RuntimeError(f"Could not download PDF for {policy_no}")


# ─────────────────────────────────────────────────────────────

if __name__ == "__main__":
    # Exit code 1 tells the backend Phase 1 failed (it then checks what was scraped).
    sys.exit(0 if run_scraper() else 1)