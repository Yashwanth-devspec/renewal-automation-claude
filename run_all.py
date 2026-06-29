"""
run_all.py
──────────
Orchestrates Phase 1 (scrape) and optionally Phase 2 (send).

IMPORTANT — Notice mode now requires a manual review step:
  After Phase 1 scrapes the portal, you must review customers in the UI
  and click "Confirm & Start WhatsApp Sending" to trigger Phase 2.
  Phase 2 will only be called automatically here in --send-only or --reminder mode.

Usage:
    python3 run_all.py --scrape-only    # only scrape; review + send via UI
    python3 run_all.py --send-only      # only send from existing CSV (skips review)
    python3 run_all.py --reminder       # scrape + send in reminder mode (no PDF, no review gate)

Date range: set RENEWAL_FROM / RENEWAL_TO environment variables, e.g.:
    RENEWAL_FROM=2026-06-18 RENEWAL_TO=2026-07-01 python3 run_all.py --reminder
"""

import os
import sys

SCRAPE_ONLY = "--scrape-only" in sys.argv
SEND_ONLY   = "--send-only"   in sys.argv
REMINDER    = "--reminder"    in sys.argv

if REMINDER:
    os.environ["RENEWAL_MODE"] = "reminder"
else:
    os.environ.setdefault("RENEWAL_MODE", "notice")

from phase1_scraper import run_scraper
from phase2_whatsapp import run_whatsapp_sender

mode_label = os.environ["RENEWAL_MODE"].upper()

if not SEND_ONLY:
    print("=" * 60)
    print(f"  PHASE 1 — Star Health Portal Scraper  [{mode_label} mode]")
    print("=" * 60)
    run_scraper()

if SEND_ONLY:
    # --send-only: immediately run Phase 2 from existing CSV
    print("\n" + "=" * 60)
    print(f"  PHASE 2 — WhatsApp Sender  [{mode_label} mode]")
    print("=" * 60)
    run_whatsapp_sender()
elif REMINDER:
    # Reminder mode: no review gate needed (no PDFs, no new notices)
    print("\n" + "=" * 60)
    print(f"  PHASE 2 — WhatsApp Sender  [{mode_label} mode]")
    print("=" * 60)
    run_whatsapp_sender()
elif not SCRAPE_ONLY:
    # Notice mode (default): Phase 1 is done; Phase 2 must be confirmed via the UI.
    print()
    print("=" * 60)
    print("  ✅ Phase 1 complete — renewals.csv has been saved.")
    print()
    print("  ⚠️  MANUAL REVIEW REQUIRED before sending WhatsApp messages.")
    print("  Open the app UI, review the customer list, uncheck any")
    print("  customers you want to exclude, then click:")
    print("  'Confirm & Start WhatsApp Sending'.")
    print()
    print("  To skip the review and send immediately (not recommended),")
    print("  run:  python3 run_all.py --send-only")
    print("=" * 60)

print("\n🎉 Done!")