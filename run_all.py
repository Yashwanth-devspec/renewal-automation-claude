"""
run_all.py
──────────
Runs Phase 1 (scrape) + Phase 2 (send) back-to-back.
Useful once everything is working and you just want one command.

Usage:
    python3 run_all.py
    python3 run_all.py --scrape-only    # only scrape, don't send WhatsApp
    python3 run_all.py --send-only      # only send from existing CSV
    python3 run_all.py --reminder       # run both phases in reminder mode
                                         # (no PDF download, text-only send)

You can combine --reminder with --scrape-only or --send-only, e.g.:
    python3 run_all.py --reminder --send-only

Date range: set RENEWAL_FROM / RENEWAL_TO environment variables before
running, the same way the dashboard backend does, e.g.:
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

if not SCRAPE_ONLY:
    print("\n" + "=" * 60)
    print(f"  PHASE 2 — WhatsApp Sender  [{mode_label} mode]")
    print("=" * 60)
    run_whatsapp_sender()

print("\n🎉 All done!")