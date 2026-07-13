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
"""

import os
import re
import time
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

# ── Mode: "notice" (full run, downloads PDFs) or "reminder" (fast, no PDFs) ────
RENEWAL_MODE = os.environ.get("RENEWAL_MODE", "notice").strip().lower()
SKIP_DOWNLOAD = (RENEWAL_MODE == "reminder")


# ─────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────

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
    "name", "policy_no", "expiry_date", "premium", "mobile",
    "pdf_path", "notice_sent", "reminder_sent", "scraped_at", "product_type",
    "send_whatsapp",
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
        # Ensure all expected columns exist
        for col in COLUMNS:
            if col not in df.columns:
                df[col] = ""
        return df
    return pd.DataFrame(columns=COLUMNS)


def save_csv_safe(df: pd.DataFrame, path: str):
    """Write CSV atomically — prevents corruption if crash during write."""
    tmp_path = path + ".tmp"
    df.to_csv(tmp_path, index=False)
    os.replace(tmp_path, path)  # atomic on all OS — either succeeds fully or not at all


def save_csv(df: pd.DataFrame):
    save_csv_safe(df, CSV_PATH)
    log(f"CSV saved → {CSV_PATH}  ({len(df)} records)")


def upsert_row(df: pd.DataFrame, row: dict) -> pd.DataFrame:
    """Add row or update existing by policy_no."""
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
    #
    # ── Bug 5 fix: backup the old CSV before wiping ───────────────
    # If the scraper crashes mid-run, the backup preserves whatever was
    # already scraped so you can recover it instead of losing everything.
    if os.path.exists(CSV_PATH) and os.path.getsize(CSV_PATH) > 100:
        ts  = datetime.now().strftime("%Y%m%d_%H%M%S")
        bak = CSV_PATH.replace(".csv", f"_backup_{ts}.csv")
        shutil.copy2(CSV_PATH, bak)
        log(f"📁 Previous data backed up → {os.path.basename(bak)}")

        # H-3 fix: keep only the 5 most recent backups so files don't accumulate forever.
        import glob as _glob
        all_backups = sorted(_glob.glob(CSV_PATH.replace(".csv", "_backup_*.csv")))
        for old_bak in all_backups[:-5]:
            try:
                os.remove(old_bak)
                log(f"   🗑️  Removed old backup: {os.path.basename(old_bak)}")
            except Exception:
                pass

    df = pd.DataFrame(columns=COLUMNS)
    save_csv_safe(df, CSV_PATH)  # write headers-only file immediately
    log(f"🗑️  renewals.csv cleared — starting fresh scrape")

    log(f"Mode: {RENEWAL_MODE}  (skip_download={SKIP_DOWNLOAD})")
    renewal_from = os.environ.get("RENEWAL_FROM")
    renewal_to = os.environ.get("RENEWAL_TO")
    log(f"📅 Date range: {renewal_from} → {renewal_to}")

    # ── 1. Build temp Chrome profile ──────────────────────────
    try:
        temp_dir = _build_temp_profile()
    except Exception as e:
        log(f"❌ Could not build Chrome profile: {e}")
        return False

    # ── 2. Kill any existing Chrome on the debug port ─────────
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
    # M-4 fix: 6s startup sleep (was 3s) — Chrome needs more time to initialise
    # its CDP endpoint, especially on first launch with a freshly copied profile.
    time.sleep(6)

    success = False
    try:
        _run_with_playwright(chrome_proc, df)
        success = True
    except Exception as e:
        log(f"❌ Fatal error during scraping: {e}")
        import traceback; traceback.print_exc()
    finally:
        try:
            chrome_proc.terminate()
            time.sleep(2)  # Give Chrome time to fully exit before Phase 2 starts
        except Exception:
            pass

    # Even if there was an error mid-way, if we managed to save some rows to the
    # CSV then Phase 2 can still run and send to whoever was scraped.
    csv_has_data = os.path.exists(CSV_PATH) and os.path.getsize(CSV_PATH) > 100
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
                    log(f"❌ Could not connect after 15 attempts: {e}")
                    return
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
                log("❌ Timed out waiting for login. Exiting.")
                return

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

def _process_all_cards(page, ctx, df: pd.DataFrame) -> pd.DataFrame:
    """
    Single-pass over all renewal cards:
      1. Find currently visible cards
      2. For each new card (not in seen_ids): extract data, get mobile,
         and (in notice mode only) download PDF
      3. Scroll down to load more
      4. Repeat until no new cards appear

    Processing in-place prevents virtual-scroll unmounting issues.

    In reminder mode (SKIP_DOWNLOAD=True), this also acts as the "who's still
    pending" check: Star Health removes a customer from this list once they've
    paid, so whoever still appears here genuinely still needs a reminder.
    """
    seen_ids             = set()
    still_pending_policies = set()  # all policy numbers seen on the portal this run

    # Since the CSV is always cleared at the start of every run, there is
    # no previously-scraped data to skip. Every card on the portal today
    # gets processed fresh.
    fully_done = set()  # CSV is always cleared at start of run — nothing to skip

    total_processed = 0
    no_new_streak   = 0
    MAX_TEST_CARDS  = 9999
    failed_pdfs     = []   # Bug 4 fix: collect failed PDFs instead of crashing

    while True:
        # Get all currently visible policy numbers on the page
        visible_policies = _get_visible_policy_numbers(page)
        still_pending_policies.update(visible_policies)  # accumulate for Paid-marking
        log(f"  Visible policies: {visible_policies}")

        added_this_round = 0
        for policy_no in visible_policies:
            if policy_no in seen_ids:
                continue
            if policy_no in fully_done:
                log(f"  Skipping {policy_no} (already fully scraped)")
                seen_ids.add(policy_no)
                continue

            # ── Stop check: honours /api/stop from the backend ─────────────
            stop_flag_path = os.path.join(BASE_DIR, ".stop_requested")
            if os.path.exists(stop_flag_path):
                os.remove(stop_flag_path)
                log(f"\n⛔ Stop requested — halting scraper after {total_processed} customer(s)")
                return df

            seen_ids.add(policy_no)
            added_this_round += 1
            total_processed += 1

            if total_processed > MAX_TEST_CARDS:
                log(f"🛑 Test limit reached — stopping at {MAX_TEST_CARDS} cards")
                break

            log(f"\n  Processing card #{total_processed}: policy {policy_no}")


            # ── Extract card data ───────────────────────────
            card_data = _extract_single_card(page, policy_no)
            if not card_data:
                log(f"  ⚠️  Could not parse card for {policy_no}")
                continue

            # ── Programmatic Date Filter ─────────────────────
            # Even if the portal's 'Apply' button fails to filter the cards properly,
            # this ensures we ONLY process cards within the requested date range.
            env_from = os.environ.get("RENEWAL_FROM")
            env_to   = os.environ.get("RENEWAL_TO")
            if env_from and env_to:
                try:
                    exp_date = datetime.strptime(card_data['expiry_date'].strip(), "%d/%m/%Y")
                    from_d   = datetime.strptime(env_from, "%Y-%m-%d")
                    to_d     = datetime.strptime(env_to, "%Y-%m-%d")
                    if not (from_d <= exp_date <= to_d):
                        log(f"  ⏭  Skipping {policy_no} (expiry {card_data['expiry_date']} is outside {env_from} to {env_to})")
                        continue
                except Exception as e:
                    log(f"  ⚠️ Could not parse expiry date for filter: {e}")

            log(f"  Name: {card_data['name']}  |  Product: {card_data.get('product_type', '')}  |  Expiry: {card_data['expiry_date']}  |  Premium: {card_data.get('premium','')}")

            # ── Get mobile number ─────────────────────────────
            try:
                mobile = _get_mobile_number(page, policy_no)
                card_data["mobile"] = mobile
                log(f"  📞 Mobile: {mobile or '(not found)'}")
            except Exception as e:
                log(f"  ⚠️  Could not get mobile: {e}")
                card_data["mobile"] = ""

            # ── Download PDF (notice mode only) ────────────────
            if SKIP_DOWNLOAD:
                log(f"  ⏭  Skipping PDF download (reminder mode)")
                card_data["pdf_path"] = ""
            else:
                try:
                    pdf_path = _download_renewal_pdf(page, ctx, card_data)
                    card_data["pdf_path"] = pdf_path
                    log(f"  📄 PDF: {pdf_path}")
                except Exception as e:
                    # ── Bug 4 fix: log the failure and CONTINUE to the next customer ──
                    # Previously this raised RuntimeError and crashed the entire scrape.
                    # Now we record the failure, mark this customer as PDFFailed so
                    # Phase 2 can skip them cleanly, and move on to the next card.
                    customer_label = f"{card_data.get('name', '?')} ({policy_no})"
                    log(f"  ❌  PDF download failed for {customer_label}: {e}")
                    log(f"      → Skipping PDF, continuing to next customer.")
                    failed_pdfs.append(customer_label)
                    card_data["pdf_path"] = ""
                    card_data["notice_sent"] = "PDFFailed"

            # Fresh run — always default sent-flags to empty/No
            # (only if not already set to PDFFailed above)
            if card_data.get("notice_sent") != "PDFFailed":
                card_data["notice_sent"]  = "No"
            card_data["reminder_sent"] = ""

            # Default send_whatsapp = "Yes" for every newly scraped row.
            # The frontend review step may later set it to "No" for excluded customers.
            card_data["send_whatsapp"] = "Yes"

            card_data["scraped_at"] = datetime.now().isoformat(timespec="seconds")
            df = upsert_row(df, card_data)
            save_csv(df)
            time.sleep(0.5)

        log(f"  Round complete: {added_this_round} new card(s). Total: {total_processed}")

        if total_processed >= MAX_TEST_CARDS:
            break

        if added_this_round == 0:
            no_new_streak += 1
            # Bug 1 fix: raise threshold from 3 → 8 to handle virtual-scroll lazy loading.
            # The portal sometimes pauses mid-list for 2-3 scroll rounds before rendering more.
            if no_new_streak >= 8:
                log(f"  No new cards after 8 scrolls — reached end of list. Done.")
                break
            log(f"  No new cards this round (streak {no_new_streak}/8) — scrolling more...")
        else:
            no_new_streak = 0

        # ── Bug 1 fix: JS-based direct scroll on the list container ──────────
        # Mouse-wheel scroll is fragile — after card interactions (menus, modals,
        # PDF downloads) the DOM mutates and hover targets the wrong element.
        # Direct JS scroll on the actual scrollable container is always reliable.
        try:
            scrolled = page.evaluate("""
            () => {
                // Try known list container selectors first
                const candidates = [
                    document.querySelector('[class*="renewal"][class*="list"]'),
                    document.querySelector('[class*="card-list"]'),
                    document.querySelector('[class*="list-container"]'),
                    // Fall back: find deepest element with overflow:auto/scroll
                    ...Array.from(document.querySelectorAll('div')).filter(el => {
                        const s = getComputedStyle(el);
                        return (s.overflow === 'auto' || s.overflow === 'scroll' ||
                                s.overflowY === 'auto' || s.overflowY === 'scroll') &&
                               el.scrollHeight > el.clientHeight + 100;
                    })
                ].filter(Boolean);

                if (candidates.length > 0) {
                    // Scroll the deepest / most specific scrollable container
                    const target = candidates[candidates.length - 1];
                    const before = target.scrollTop;
                    target.scrollTop += 2500;
                    return `scrolled container: ${target.className.slice(0,60)} by ${target.scrollTop - before}px`;
                }

                // Absolute fallback: scroll the document
                window.scrollBy(0, 2500);
                return 'scrolled window';
            }
            """)
            log(f"  [scroll] {scrolled}")
        except Exception as e:
            log(f"  [scroll] JS scroll failed ({e}), falling back to mouse wheel")
            try:
                page.locator("text='Policy Number'").last.hover()
                page.mouse.wheel(delta_x=0, delta_y=2000)
            except Exception:
                pass

        # Bug 1 fix: 4s settle time (was 2.5s) — virtual list needs more time to render
        time.sleep(4.0)

    # In reminder mode: mark anyone who DROPPED OFF the list as paid.
    # Star Health removes customers from the renewal list once they've paid.
    # So if a customer was in our CSV from a previous notice run but is no
    # longer visible on the portal, they've paid — mark them so Phase 2 skips them.
    if SKIP_DOWNLOAD:
        in_range_mask = df["policy_no"].isin(still_pending_policies)
        dropped_off = df[
            ~in_range_mask &
            (df["notice_sent"].str.strip().str.lower() == "yes") &
            (~df["reminder_sent"].str.strip().str.lower().isin(["yes", "paid"]))
        ]
        if not dropped_off.empty:
            log(f"\n  \U0001f4b0 {len(dropped_off)} customer(s) no longer on portal — already paid, skipping reminder:")
            for _, r in dropped_off.iterrows():
                log(f"     \u2022 {r['name']} ({r['policy_no']})")
            df.loc[dropped_off.index, "reminder_sent"] = "Paid"
            save_csv(df)

    log(f"\n✅ Processed {total_processed} customer(s) total.")

    # Bug 4 fix: print summary of any PDF failures at the end
    if failed_pdfs:
        log(f"")
        log(f"⚠️  {len(failed_pdfs)} customer(s) had PDF download failures — they were saved")
        log(f"    with notice_sent=PDFFailed and will be SKIPPED in Phase 2:")
        for label in failed_pdfs:
            log(f"    • {label}")
        log(f"    To send these customers their notices, re-run after fixing any portal issues.")

    return df


def _get_visible_policy_numbers(page) -> List[str]:
    """
    Return a list of all policy numbers currently visible on the page.
    Uses the 'Policy Number' label text node as anchor.
    """
    return page.evaluate("""
    () => {
        const results = [];
        // Find all elements whose ONLY text content is 'Policy Number'
        const all = document.querySelectorAll('*');
        for (const el of all) {
            if (!el.offsetParent) continue;     // not visible
            const text = (el.textContent || '').trim();
            if (text !== 'Policy Number') continue;  // exact match only
            if (el.children.length > 0) continue;    // must be a leaf text node

            // Walk up to find a sibling or nearby element with the 16-digit number
            let parent = el.parentElement;
            for (let i = 0; i < 5; i++) {
                if (!parent) break;
                const pText = parent.innerText || '';
                const m = pText.match(/\\b(\\d{10,20})\\b/);
                if (m) {
                    results.push(m[1]);
                    break;
                }
                parent = parent.parentElement;
            }
        }
        // Deduplicate
        return [...new Set(results)];
    }
    """)


def _extract_single_card(page, policy_no: str) -> Optional[dict]:
    """
    Extract all data from the card containing policy_no.
    Walks up from the policy number text to find the card container.
    Returns a dict with name, policy_no, expiry_date, premium.
    """
    result = page.evaluate(f"""
    () => {{
        const policyNo = '{policy_no}';

        // Find the element whose text IS the policy number (leaf node)
        let policyEl = null;
        for (const el of document.querySelectorAll('*')) {{
            if (el.children.length === 0) {{
                const t = (el.textContent || '').trim();
                if (t === policyNo) {{ policyEl = el; break; }}
            }}
        }}
        if (!policyEl) return null;

        // Walk up to find a card container that has Expiry Date
        let card = policyEl.parentElement;
        for (let i = 0; i < 10; i++) {{
            if (!card) break;
            const t = card.innerText || '';
            if (t.includes('Expiry Date') && t.includes('Total Premium')) break;
            card = card.parentElement;
        }}
        if (!card) return null;

        const cardText = card.innerText;
        // Log the raw card text for debugging (first 400 chars)
        console.log('CARD TEXT:', cardText.slice(0, 400));

        // Extract customer name
        // The name is the first meaningful text before the policy data.
        // Walk siblings of the policy element's ancestor to find the name element.
        let name = '';
        let productType = '';
        // Strategy: get text lines from the card, skip known non-name lines
        const lines = cardText.split('\\n').map(l => l.trim()).filter(Boolean);
        const skipWords = new Set(['policy number', 'expiry date', 'sum insured',
            'upsell sum insured', 'total premium', 'send link', 'expiring today',
            'expiring soon', 'full payment', 'payment pending', 'non contactable',
            'contactable', 'renewals', 'r4+', 'r0', 'r1', 'r2', 'r3', 'r4']);
        for (let i = 0; i < Math.min(lines.length, 10); i++) {{
            const line = lines[i];
            const ll = line.toLowerCase();
            if (skipWords.has(ll)) continue;
            if (/^[\\d\\s₹,\\.%-]+$/.test(line)) continue;  // pure numbers
            if (/^[\\u20b9₹\\d]/.test(line)) continue;         // starts with rupee sign
            if (/^(Policy|Expiry|Sum|Total|Upsell|Full|Payment|Contactable|R[0-9])/i.test(line)) continue;
            // Likely a name: starts with a letter, >= 3 chars
            if (/^[A-Za-z]/.test(line) && line.length >= 3 && line.length < 60) {{
                // Skip 2-letter initials (avatar circle text like "GC")
                if (line.length > 2 || line.length === 2 && !/^[A-Z]{{2}}$/.test(line)) {{
                    name = line;
                    // The next valid line is usually the product type
                    for (let j = i + 1; j < Math.min(lines.length, 12); j++) {{
                        const nextLine = lines[j];
                        const nll = nextLine.toLowerCase();
                        if (skipWords.has(nll)) continue;
                        if (/^[\\d\\s₹,\\.%-]+$/.test(nextLine)) continue;
                        if (/^[\\u20b9₹\\d]/.test(nextLine)) continue;
                        if (/^(Policy|Expiry|Sum|Total|Upsell|Full|Payment|Contactable|R[0-9])/i.test(nextLine)) continue;
                        if (/^[A-Za-z]/.test(nextLine) && nextLine.length >= 3) {{
                            productType = nextLine;
                            break;
                        }}
                    }}
                    break;
                }}
            }}
        }}

        // Extract expiry date
        const expMatch = cardText.match(/Expiry Date\\s*\\n?\\s*(\\d{{1,2}}[-/]\\d{{1,2}}[-/]\\d{{4}})/);
        const expiry = expMatch ? expMatch[1] : '';

        // Extract premium
        const premMatch = cardText.match(/Total Premium\\s*\\n?\\s*(₹[\\d,]+)/);
        const premium = premMatch ? premMatch[1] : '';

        return {{ name, policy_no: policyNo, expiry_date: expiry, premium, product_type: productType }};
    }}
    """)

    if result and result.get('policy_no') and result.get('name'):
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
    Navigate to the Renewals page, click Upcoming tab, then apply
    a custom date filter for next month.
    """
    renewal_url = f"{STARHEALTH_URL}/renewal"
    log(f"  Navigating to {renewal_url}")
    page.goto(renewal_url, wait_until="domcontentloaded", timeout=30_000)
    _wait_for_page_ready(page, timeout_ms=12_000)

    # Click Upcoming tab
    try:
        upcoming = page.locator("text=Upcoming").first
        if upcoming.is_visible(timeout=4_000):
            upcoming.click()
            time.sleep(2)
            log("  ✅ Clicked 'Upcoming' tab")
    except Exception:
        pass

    env_from = os.environ.get("RENEWAL_FROM")
    env_to   = os.environ.get("RENEWAL_TO")

    if env_from and env_to:
        # Convert YYYY-MM-DD to DD-MM-YYYY
        try:
            start_date = datetime.strptime(env_from, "%Y-%m-%d").strftime("%d-%m-%Y")
            end_date   = datetime.strptime(env_to, "%Y-%m-%d").strftime("%d-%m-%Y")
            log(f"  📅 Applying custom date filter: {start_date} → {end_date}")
            _apply_date_filter(page, start_date, end_date)
        except Exception as e:
            log(f"  ⚠️ Invalid date format from UI: {e}. Falling back to Next 30 days.")
            env_from = None # trigger fallback

    if not (env_from and env_to):
        try:
            # Click the 'Expiry In' chip directly to open the drawer on the correct tab
            page.locator("text='Expiry In'").first.click(timeout=5000)
            time.sleep(1.5)
            
            # Ensure the Expiry In tab is active inside the drawer (in case it opened on Sort)
            try:
                page.locator("text='Expiry In'").last.click(timeout=2000)
            except:
                pass
            time.sleep(1)
            
            # Select Next 30 days
            page.locator("text='Next 30 days'").first.click(timeout=5000)
            time.sleep(1)
            
            # Click Apply using robust JS evaluation
            page.evaluate("""
                () => {
                    for (const btn of document.querySelectorAll('button')) {
                        if ((btn.innerText || '').trim().toLowerCase() === 'apply') {
                            btn.click();
                        }
                    }
                }
            """)
            time.sleep(4)
            log("  ✅ Selected 'Next 30 days' filter to reveal all upcoming customers")
        except Exception as e:
            log(f"  ⚠️ Could not apply 'Next 30 days' filter: {e}")

def _apply_date_filter(page, start_date: str, end_date: str):
    """
    From screenshots:
    - Clicking 'Next 7 days' button opens the Filter drawer with 'Expiry In' pre-selected
    - The right panel shows: Today / Next 3 days / Next 7 days / Next 15 days /
      Next 30 days / Custom Date (radio button)
    - Selecting 'Custom Date' shows Start Date + End Date inputs (placeholder: DD-MM-YYYY)
    - Click Apply button at bottom

    date format: DD-MM-YYYY (e.g. 01-07-2026)
    """

    # ── Step 1: Open the Filter drawer by clicking "Expiry In" ──
    try:
        # Click the "Expiry In" chip on the main page
        page.locator("text='Expiry In'").first.click(timeout=5_000)
        time.sleep(1.5)
        
        # Click "Expiry In" again to make sure it's the active tab in the drawer
        try:
            page.locator("text='Expiry In'").last.click(timeout=2_000)
        except:
            pass
        time.sleep(1)
        log("  Opened Expiry In filter drawer")
    except Exception as e:
        log(f"  ⚠️  Could not open Expiry In filter drawer: {e}")
        return


    # ── Step 2: Click 'Custom Date' using Playwright native click ──
    # JS input.click() does NOT trigger React's onChange on MUI radios.
    # force=True bypasses any MUI backdrop overlay that might block the click.
    try:
        custom_label = page.locator("text=Custom Date").first
        custom_label.click(timeout=5_000, force=True)
        time.sleep(1)
        log("  ✅ Selected Custom Date")
    except Exception as e:
        log(f"  ⚠️  Could not click 'Custom Date': {e}")
        page.keyboard.press("Escape")
        return

    # Wait for date inputs to appear after selection
    try:
        page.wait_for_selector(
            "input[placeholder='DD-MM-YYYY'], input[placeholder='dd-mm-yyyy']",
            timeout=5_000
        )
        log("  Date inputs visible")
    except Exception:
        log("  ⚠️  Date inputs didn't appear — taking screenshot")
        page.keyboard.press("Escape")
        return


    # ── Step 3: Fill Start Date and End Date ─────────────────────
    # Portal uses "DD-MM-YYYY" placeholder for both inputs
    _fill_date_field(page, 0, start_date)
    _fill_date_field(page, 1, end_date)


    # ── Step 4: Click Apply ───────────────────────────────────────
    applied = page.evaluate("""
    () => {
        for (const btn of document.querySelectorAll('button')) {
            if ((btn.innerText || '').trim().toLowerCase() === 'apply') {
                btn.click();
                return true;
            }
        }
        return false;
    }
    """)
    time.sleep(3)

    # Force close any remaining popovers (like the calendar)
    page.keyboard.press("Escape")
    time.sleep(0.5)
    page.keyboard.press("Escape")
    time.sleep(1)

    if applied:
        log(f"  ✅ Date filter applied: {start_date} → {end_date}")
    else:
        log("  ⚠️  Apply button not found — filter may auto-apply")


def _fill_date_field(page, index: int, date_str: str):
    """
    Fill the Start Date (index=0) or End Date (index=1) input in the filter drawer.
    Portal inputs use placeholder 'DD-MM-YYYY'. date_str format: DD-MM-YYYY
    """
    label = "Start Date" if index == 0 else "End Date"
    time.sleep(0.5) # Wait for potential MUI transitions
    for sel in ["input[placeholder='DD-MM-YYYY']",
                "input[placeholder='dd-mm-yyyy']",
                "input[type='text']"]:
        try:
            inputs = page.locator(sel).all()
            visible = [inp for inp in inputs if inp.is_visible()]
            if len(visible) > index:
                target = visible[index]
                target.click()               # focus the field
                time.sleep(0.3)

                # Clear all existing text using Mac & Windows shortcuts
                target.press("Meta+a")
                target.press("Control+a")
                target.press("Backspace")

                # Further ensure field is cleared
                for _ in range(12):
                    target.press("Backspace")
                    target.press("Delete")

                # Type character by character, simulating real user
                target.type(date_str, delay=150)
                time.sleep(0.5)

                # Tab out to commit the value
                target.press("Tab")
                time.sleep(0.2)

                # Verify
                val = target.input_value()
                log(f"    ✅ Filled {label}: {val!r} (wanted {date_str!r})")
                return
        except Exception:
            continue
    log(f"  ⚠️  Could not fill {label}")


# ─────────────────────────────────────────────────────────────
# Mobile number extraction
# ─────────────────────────────────────────────────────────────

def _click_three_dot_menu(page, policy_no: str) -> bool:
    """
    Find the card for policy_no and click its ••• button.
    Uses Playwright locators to find the SVG icon and click it.
    """
    try:
        # Scroll the policy number into view
        policy_text = page.locator(f"text={policy_no}").first
        policy_text.scroll_into_view_if_needed(timeout=5_000)
        time.sleep(0.5)

        # Find the card container that holds this policy number and "Total Premium"
        card = page.locator(f"xpath=//*[text()='{policy_no}' or contains(text(), '{policy_no}')]/ancestor::div[contains(., 'Total Premium') and contains(., 'Expiry Date')]").last

        # Inside the card, find the SVG icon (the 3 dots)
        # Using .first because it's usually the first SVG in the card header
        three_dots = card.locator("svg.iconify, svg").first

        # Click the SVG (Playwright will hit the center, bubbling the click up to the parent wrapper)
        three_dots.click(timeout=5_000, force=True)

        time.sleep(1.5)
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
        time.sleep(1.5)
    except Exception:
        log("  ⚠️  'Call' option not found in menu")
        # Aggressively close the dropdown menu so the next click doesn't toggle it off
        page.keyboard.press("Escape")
        time.sleep(0.5)
        page.mouse.click(0, 0)
        time.sleep(1)
        return ""

    # Take a screenshot to see what appeared

    # Extract 10-digit Indian mobile from whatever appeared
    mobile = ""
    for selector in [
        "div[role='dialog']",
        "[class*='modal']",
        "[class*='popup']",
        "[class*='tooltip']",
        "[class*='overlay']",
        "[class*='drawer']",
        "body",
    ]:
        try:
            el = page.locator(selector).first
            if el.is_visible(timeout=2_000):
                raw_text = el.inner_text()
                m = re.search(r'Call\s+([6-9]\d{9})', raw_text)
                if m:
                    mobile = m.group(1)
                    break
        except Exception:
            continue

    try:
        page.keyboard.press("Escape")
        time.sleep(0.5)
        close_btn = page.locator("button[aria-label='Close'], button:has-text('×'), [class*='close']").first
        if close_btn.is_visible(timeout=1000):
            close_btn.click(timeout=1000)
    except Exception:
        pass
    time.sleep(0.5)
    return mobile


# ─────────────────────────────────────────────────────────────
# PDF download
# ─────────────────────────────────────────────────────────────

def _download_renewal_pdf(page, ctx, customer: dict) -> str:
    """
    Click ••• menu → 'Download Renewal Notice' for this customer.
    Saves as: CustomerName_PolicyNo.pdf in downloads/
    """
    policy_no   = customer["policy_no"]
    name        = sanitize_filename(customer.get("name", "Unknown"))
    target_name = f"{name}_{policy_no}.pdf"
    target_path = os.path.join(DOWNLOADS_DIR, target_name)

    if os.path.exists(target_path):
        log(f"  ⏭  PDF already exists, skipping download.")
        return target_path

    # Only click the 3-dots menu if the Download button isn't already visible
    # (The menu might have been left open if 'Call' wasn't found in the previous step)
    download_btn = page.locator("text=Download Renewal Notice").first
    if not download_btn.is_visible():
        if not _click_three_dot_menu(page, policy_no):
            raise RuntimeError(f"Could not open ••• menu for {policy_no}")

    # Screenshot to see what's in the menu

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

        return target_path
    except Exception as e:
        log(f"  ⚠️  Download failed: {e}")
        raise RuntimeError(f"Could not download PDF for {policy_no}")


# ─────────────────────────────────────────────────────────────

if __name__ == "__main__":
    run_scraper()