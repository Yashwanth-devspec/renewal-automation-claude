"""
import_old_mac_data.py — run once by the Mac installer: carries over what the OLD Mac
version (the "Start Renewals" folder on port 8000) knows, so nothing is sent twice.

    sent_history.csv   → merged into the new one (same columns; duplicates skipped)
    local_settings.json → advisor phone and test number, only where not set yet

Logins (WhatsApp, portal) are NOT copied: a copied WhatsApp session is treated as a
suspicious device and logged out — link once in the new version instead.
Usage: python import_old_mac_data.py <old program folder> <new data folder>
"""
import csv
import json
import os
import sys

FIELDS = ["sent_at", "mode", "policy_no", "expiry_date", "name", "mobile"]
SETTINGS = ("ADVISOR_PHONE", "TEST_NUMBER")   # test mode is NOT carried: the new copy starts safe


def read_rows(path):
    try:
        with open(path, newline="", encoding="utf-8") as f:
            return [r for r in csv.DictReader(f) if r.get("policy_no")]
    except FileNotFoundError:
        return []


def merge_history(old_dir, ws_dir) -> int:
    new_path = os.path.join(ws_dir, "sent_history.csv")
    have = read_rows(new_path)
    seen = {(r["mode"], r["policy_no"], r["expiry_date"]) for r in have}
    added = [r for r in read_rows(os.path.join(old_dir, "sent_history.csv"))
             if (r["mode"], r["policy_no"], r["expiry_date"]) not in seen]
    if added:
        tmp = new_path + ".tmp"
        with open(tmp, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
            w.writeheader()
            w.writerows(have + added)
        os.replace(tmp, new_path)
    return len(added)


def merge_settings(old_dir, ws_dir) -> list:
    try:
        with open(os.path.join(old_dir, "local_settings.json"), encoding="utf-8") as f:
            old = json.load(f)
    except (FileNotFoundError, ValueError):
        return []
    path = os.path.join(ws_dir, "settings.json")
    try:
        with open(path, encoding="utf-8") as f:
            new = json.load(f)
    except (FileNotFoundError, ValueError):
        new = {}
    taken = [k for k in SETTINGS if k in old and k not in new]
    if taken:
        new.update({k: old[k] for k in taken})
        fd = os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(new, f, indent=2)
        os.replace(path + ".tmp", path)
    return taken


def main(old_dir, data_dir) -> int:
    if not os.path.exists(os.path.join(old_dir, "sent_history.csv")) and \
            not os.path.exists(os.path.join(old_dir, "local_settings.json")):
        print("   No older Mac version found — nothing to carry over.")
        return 0
    ws_dir = os.path.join(data_dir, "advisors", "me")      # the desktop install's one account
    os.makedirs(ws_dir, exist_ok=True)
    n = merge_history(old_dir, ws_dir)
    taken = merge_settings(old_dir, ws_dir)
    print(f"   Carried over from the old version: {n} sent message(s) to remember"
          + (f", and {', '.join(k.lower().replace('_', ' ') for k in taken)}" if taken else "") + ".")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
