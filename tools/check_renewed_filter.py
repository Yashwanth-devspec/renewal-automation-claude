"""Live, read-only acceptance test. Run from the candidate Git worktree.

A fresh temporary browser profile (login is manual) and temporary DATA_DIR
keep the installed desktop app, customer database and saved sessions untouched.
No notices, calls, document downloads or messages are sent. Never prints full
page HTML, URL, credentials or policy data. Only filter evidence and exit status.
"""
import argparse
import os
import sys
import tempfile
from datetime import date
from pathlib import Path
from unittest.mock import patch


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--range", default="last15Days",
                        choices=("today", "last3Days", "last7Days", "last15Days", "last30Days", "custom"))
    parser.add_argument("--from-date")
    parser.add_argument("--to-date")
    args = parser.parse_args()
    if args.range == "custom":
        try:
            if date.fromisoformat(args.from_date) > date.fromisoformat(args.to_date):
                raise ValueError("range")
        except (ValueError, TypeError):
            parser.error("Custom range requires valid YYYY-MM-DD start and end dates.")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    with tempfile.TemporaryDirectory(prefix="sr_filter_check_") as tmp:
        os.environ.update(DATA_DIR=tmp, HEADLESS="0", RENEWED_FILTER=args.range,
                          SCHEDULE_FROM=args.from_date or "", SCHEDULE_TO=args.to_date or "",
                          SCHEDULE_ACTION="fetch")
        import phase4_schedules as schedules
        from playwright.sync_api import sync_playwright
        print("VALIDATION ONLY — log in if prompted. Do not manually select the filter.", flush=True)
        try:
            with sync_playwright() as pw:
                ctx = pw.chromium.launch_persistent_context(
                    user_data_dir=str(Path(tmp) / "browser"),
                    executable_path=schedules.chrome.find_chrome(),
                    headless=False, viewport=None,
                    args=["--window-size=1366,900", "--no-first-run", "--no-default-browser-check"],
                )
                try:
                    page = ctx.pages[0] if ctx.pages else ctx.new_page()
                    # Raw browser snapshots are deliberately disabled in this probe.
                    with patch.object(schedules.chrome, "save_snapshot", return_value=""):
                        schedules._apply_renewed_filter(page, allow_manual=False)
                    schedules._filter_evidence(page, "verify selected period")
                    print("LIVE_FILTER_CHECK: PASS — automatic selection and Apply verified.", flush=True)
                    return 0
                finally:
                    ctx.close()
        except KeyboardInterrupt:
            print("LIVE_FILTER_CHECK: CANCELLED", flush=True)
            return 130
        except Exception as exc:
            print(f"LIVE_FILTER_CHECK: FAIL ({type(exc).__name__}). Copy SR_PORTAL_EVIDENCE lines only.", flush=True)
            return 1


if __name__ == "__main__":
    sys.exit(main())
