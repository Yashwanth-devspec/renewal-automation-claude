"""
sync.py — one customer register on every computer (dad's laptop, your Mac…).

Each computer writes its whole register — policies, insured members, endorsements,
birthday wishes and the "already sent" list — as ONE encrypted file into a shared
Google Drive folder ("Star Renewals Sync"), and merges in the files of the other
computers. One file per computer, so two computers never overwrite each other.

Merge rules (the same register comes out on every computer, in any order):
  • one record per policy number — never a duplicate
  • a newer value replaces an older one, but an empty value never wipes a filled one
    (a reminder scrape doesn't erase the members/DOB a notice scrape read)
  • a mobile number from a better source wins (portal > typed > carried from last year)
  • a policy's insured members: the most recently read list wins
  • sent lists and birthday wishes are combined — so neither computer sends twice
  • each computer's own PDF paths stay its own

Encryption: a passphrase typed once on each computer → scrypt → Fernet (AES + HMAC).
Google Drive only ever holds scrambled files; a wrong passphrase can't read them.
"""
import base64
import csv
import gzip
import hashlib
import json
import os
import socket
import uuid
from datetime import datetime

import customers as book

FOLDER_NAME = "Star Renewals Sync"
EXT = ".srsync"
FORMAT = 1
SALT = b"star-renewals-sync-v1"      # fixed, so every computer derives the same key from the passphrase
MIN_PASSPHRASE = 10
HISTORY_FIELDS = ["sent_at", "mode", "policy_no", "expiry_date", "name", "mobile"]
# policy columns NOT merged field-by-field (handled separately or local to this computer)
_SPECIAL = {"policy_no", "mobile", "mobile_source", "pdf_path", "schedule_pdf_path", "sources", "first_seen", "updated_at"}


class SyncError(Exception):
    pass


# ── key & settings (kept in this computer's data folder) ─────────────────────
def _paths(ws_dir: str) -> dict:
    return {"key": os.path.join(ws_dir, "sync_key.txt"), "state": os.path.join(ws_dir, "sync_state.json"),
            "id": os.path.join(ws_dir, "computer_id.txt"), "code": os.path.join(ws_dir, "sync_code.txt")}


CODE_LETTERS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"     # no 0/O, 1/I/L: easy to read off one screen and type


def new_code() -> str:
    """A sync code like 4KQ7-M2XD-9PTR-H6WB (~78 bits) — shown on one computer, typed on the other."""
    import secrets
    raw = "".join(secrets.choice(CODE_LETTERS) for _ in range(16))
    return "-".join(raw[i:i + 4] for i in range(0, 16, 4))


def read_code(ws_dir: str) -> str:
    """The passphrase/code this computer was set up with (kept only here, like the key)."""
    try:
        with open(_paths(ws_dir)["code"], encoding="utf-8") as f:
            return f.read().strip()
    except FileNotFoundError:
        return ""


def normalise(passphrase: str) -> str:
    """A generated code is accepted in any case and with or without dashes/spaces."""
    p = (passphrase or "").strip()
    bare = p.replace("-", "").replace(" ", "").upper()
    if len(bare) == 16 and all(c in CODE_LETTERS for c in bare):
        return "-".join(bare[i:i + 4] for i in range(0, 16, 4))
    return p


def derive_key(passphrase: str) -> bytes:
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    raw = Scrypt(salt=SALT, length=32, n=2 ** 15, r=8, p=1).derive(passphrase.encode("utf-8"))
    return base64.urlsafe_b64encode(raw)


def _fernet(key: bytes):
    from cryptography.fernet import Fernet
    return Fernet(key)


def computer_id(ws_dir: str) -> str:
    path = _paths(ws_dir)["id"]
    try:
        with open(path, encoding="utf-8") as f:
            cid = f.read().strip()
        if cid:
            return cid
    except FileNotFoundError:
        pass
    cid = uuid.uuid4().hex[:12]
    with open(path, "w", encoding="utf-8") as f:
        f.write(cid)
    return cid


def load_state(ws_dir: str) -> dict:
    try:
        with open(_paths(ws_dir)["state"], encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return {}


def save_state(ws_dir: str, state: dict):
    path = _paths(ws_dir)["state"]
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(state, f, indent=1)
    os.replace(path + ".tmp", path)


def read_key(ws_dir: str) -> bytes:
    try:
        with open(_paths(ws_dir)["key"], "rb") as f:
            return f.read().strip()
    except FileNotFoundError:
        return b""


def setup(ws_dir: str, folder: str, passphrase: str, computer_name: str = ""):
    """Turn sync on: check the folder and the passphrase (against the other computers'
    files, if any), then remember both on this computer."""
    passphrase = normalise(passphrase)
    if len(passphrase or "") < MIN_PASSPHRASE:
        raise SyncError(f"Use a passphrase of at least {MIN_PASSPHRASE} characters")
    folder = os.path.expanduser((folder or "").strip())
    if not folder:
        raise SyncError("Choose the Google Drive folder")
    parent = os.path.dirname(folder.rstrip("/\\"))
    if not os.path.isdir(folder):
        if not os.path.isdir(parent):
            raise SyncError("That folder doesn't exist — is Google Drive installed and signed in?")
        os.makedirs(folder, exist_ok=True)
    key = derive_key(passphrase)
    me = computer_id(ws_dir)
    for name in os.listdir(folder):                       # same passphrase as the others?
        if name.endswith(EXT) and not name.startswith(me):
            try:
                _decrypt(os.path.join(folder, name), key)
            except SyncError as e:
                raise SyncError(str(e)) from None
            break
    fd = os.open(_paths(ws_dir)["key"], os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(key)
    fd = os.open(_paths(ws_dir)["code"], os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:     # so Settings can show it for the next computer
        f.write(passphrase)
    state = load_state(ws_dir)
    state.update(folder=folder, name=computer_name or socket.gethostname(), seen={}, exported="")
    save_state(ws_dir, state)


def turn_off(ws_dir: str):
    for p in (_paths(ws_dir)["key"], _paths(ws_dir)["code"]):
        if os.path.exists(p):
            os.remove(p)
    state = load_state(ws_dir)
    state.pop("folder", None)
    save_state(ws_dir, state)


def drive_folders() -> list:
    """Likely Google Drive 'My Drive' folders on this computer → the sync folder inside each."""
    import glob
    import sys
    roots = []
    home = os.path.expanduser("~")
    if sys.platform == "darwin":
        roots += glob.glob(os.path.join(home, "Library", "CloudStorage", "GoogleDrive-*", "My Drive"))
    if sys.platform == "win32":
        roots += [f"{d}:\\My Drive" for d in "GHIJKLMNOPQRSTUVWXYZDEF" if os.path.isdir(f"{d}:\\My Drive")]
    roots += [p for p in (os.path.join(home, "Google Drive", "My Drive"), os.path.join(home, "Google Drive"),
                          os.path.join(home, "My Drive")) if os.path.isdir(p)]
    out = []
    for r in dict.fromkeys(roots):
        out.append({"path": os.path.join(r, FOLDER_NAME), "exists": os.path.isdir(os.path.join(r, FOLDER_NAME))})
    return out


# ── the file ─────────────────────────────────────────────────────────────────
def _decrypt(path: str, key: bytes) -> dict:
    from cryptography.fernet import InvalidToken
    with open(path, "rb") as f:
        blob = f.read()
    try:
        data = json.loads(gzip.decompress(_fernet(key).decrypt(blob)))
    except InvalidToken:
        raise SyncError("The other computer's file doesn't open with this passphrase. Check it's typed exactly the "
                        "same (capitals, spaces) — or, if the passphrase was changed on the other computer a "
                        "moment ago, Google Drive here may still have the old copy: wait a minute and try again.")
    except (OSError, ValueError):
        raise SyncError(f"{os.path.basename(path)} is damaged or still uploading — will retry")
    if data.get("format") != FORMAT:
        raise SyncError("The other computer has a different version — update both to the latest")
    return data


def snapshot(db_path: str, history_path: str) -> dict:
    conn = book.connect(db_path)
    try:
        dates = dict(conn.execute("SELECT expiry,run_at FROM portal_dates ORDER BY expiry"))
        checks = [dict(r) for r in conn.execute("SELECT * FROM portal_checks ORDER BY policy_no, to_date")]
        policies = [dict(r) for r in conn.execute("SELECT * FROM policies")]
        members = [dict(r) for r in conn.execute("SELECT * FROM members")]
        endorsements = [dict(r) for r in conn.execute("SELECT * FROM endorsements")]
        wishes = [dict(r) for r in conn.execute("SELECT * FROM wishes")]
    finally:
        conn.close()
    for p in policies:
        p.pop("pdf_path", None)                           # a path on this computer only
    return {"format": FORMAT, "portal_checks": checks, "portal_dates": dates, "policies": policies, "members": members, "endorsements": endorsements,
            "wishes": wishes, "sent": read_history(history_path)}


def read_history(path: str) -> list:
    try:
        with open(path, newline="", encoding="utf-8") as f:
            return [{k: r.get(k, "") for k in HISTORY_FIELDS} for r in csv.DictReader(f) if r.get("policy_no")]
    except FileNotFoundError:
        return []


def export(ws_dir: str, db_path: str, history_path: str, key: bytes, folder: str, name: str, state: dict) -> bool:
    """Write this computer's register to the shared folder — only when it changed."""
    data = snapshot(db_path, history_path)
    digest = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    if digest == state.get("exported") and os.path.exists(os.path.join(folder, computer_id(ws_dir) + EXT)):
        return False
    data.update(computer=computer_id(ws_dir), name=name, at=datetime.now().isoformat(timespec="seconds"))
    blob = _fernet(key).encrypt(gzip.compress(json.dumps(data).encode("utf-8")))
    target = os.path.join(folder, computer_id(ws_dir) + EXT)
    # rewrite the same file in place: Google Drive then uploads it as a new version of the
    # same item (a rename over it can look like delete + new file to Drive). A reader that
    # catches it half-written just fails to decrypt and retries next round.
    import time
    for attempt in range(5):          # Windows: Drive may hold the file a moment while uploading it
        try:
            with open(target, "wb") as f:
                f.write(blob)
                f.flush()
                os.fsync(f.fileno())
            break
        except PermissionError:
            if attempt == 4:
                raise SyncError("Google Drive is busy with this computer's sync file — will retry")
            time.sleep(1 + attempt)
    state["exported"] = digest
    return True


# ── merging another computer's register into this one ───────────────────────
def merge(db_path: str, history_path: str, data: dict) -> dict:
    stats = {"added": 0, "updated": 0, "members": 0, "sent": 0, "wishes": 0}
    conn = book.connect(db_path)
    try:
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(policies)")]
        with conn:
            book.record_portal_dates(conn, data.get("portal_dates", {}))
            for check in data.get("portal_checks", []):
                book.record_portal_check(conn, **check)
            for r in data.get("policies", []):
                pno = r.get("policy_no")
                if not pno:
                    continue
                local = conn.execute("SELECT * FROM policies WHERE policy_no=?", (pno,)).fetchone()
                if local is None:
                    row = {c: r.get(c, "") or "" for c in cols if c != "pdf_path"}
                    conn.execute(f"INSERT INTO policies ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                                 tuple(row.values()))
                    stats["added"] += 1
                    continue
                newer = (r.get("updated_at") or "") > (local["updated_at"] or "")
                upd = {}
                for c in cols:
                    if c in _SPECIAL:
                        continue
                    rv, lv = r.get(c) or "", local[c] or ""
                    if rv and rv != lv and (not lv or newer):
                        upd[c] = rv
                rm, rs = r.get("mobile") or "", r.get("mobile_source") or ""
                rank = book.MOBILE_RANK
                if rm and rm != local["mobile"] and (
                        not local["mobile"] or rank.get(rs, 0) > rank.get(local["mobile_source"], 0)
                        or (rank.get(rs, 0) == rank.get(local["mobile_source"], 0) and newer)):
                    upd.update(mobile=rm, mobile_source=rs)
                sources = ",".join(sorted(set(filter(None, f"{local['sources']},{r.get('sources', '')}".split(",")))))
                if sources != (local["sources"] or ""):
                    upd["sources"] = sources
                first = min(filter(None, (local["first_seen"], r.get("first_seen"))), default="")
                if first and first != local["first_seen"]:
                    upd["first_seen"] = first
                if upd:
                    upd["updated_at"] = max(local["updated_at"] or "", r.get("updated_at") or "")
                    conn.execute(f"UPDATE policies SET {', '.join(k + '=?' for k in upd)} WHERE policy_no=?",
                                 (*upd.values(), pno))
                    stats["updated"] += 1

            by_policy = {}
            for m in data.get("members", []):
                by_policy.setdefault(m["policy_no"], []).append(m)
            for pno, rows in by_policy.items():
                theirs = max(m.get("updated_at") or "" for m in rows)
                ours = conn.execute("SELECT MAX(updated_at) FROM members WHERE policy_no=?", (pno,)).fetchone()[0] or ""
                if theirs > ours:
                    conn.execute("DELETE FROM members WHERE policy_no=?", (pno,))
                    for m in rows:
                        conn.execute("INSERT OR REPLACE INTO members (policy_no, n, label, name, relation, dob, updated_at) "
                                     "VALUES (?, ?, ?, ?, ?, ?, ?)", (pno, m["n"], m.get("label", ""), m.get("name", ""),
                                                                     m.get("relation", ""), m.get("dob", ""), theirs))
                    stats["members"] += 1

            for e in data.get("endorsements", []):
                conn.execute("INSERT OR IGNORE INTO endorsements (policy_no, endorsement_no, type, date, premium) "
                             "VALUES (?, ?, ?, ?, ?)", (e["policy_no"], e.get("endorsement_no", ""), e.get("type", ""),
                                                        e.get("date", ""), e.get("premium", "")))
            for w in data.get("wishes", []):
                cur = conn.execute("INSERT OR IGNORE INTO wishes (person, dob, year, mobile, sent_at) VALUES (?, ?, ?, ?, ?)",
                                   (w["person"], w["dob"], w["year"], w.get("mobile", ""), w.get("sent_at", "")))
                stats["wishes"] += cur.rowcount
            if stats["added"] or stats["updated"]:
                book.link_renewals(conn)
    finally:
        conn.close()
    stats["sent"] = merge_history(history_path, data.get("sent", []))
    return stats


def merge_history(path: str, rows: list) -> int:
    """Combine the other computer's 'already sent' list into ours (earliest send kept)."""
    have = read_history(path)
    keys = {(r["mode"], r["policy_no"], r["expiry_date"]) for r in have}
    new = [r for r in rows if (r["mode"], r["policy_no"], r["expiry_date"]) not in keys]
    if new:
        tmp = path + ".sync"
        with open(tmp, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=HISTORY_FIELDS, extrasaction="ignore")
            w.writeheader()
            w.writerows(have + new)
        os.replace(tmp, path)
    return len(new)


# ── one round ────────────────────────────────────────────────────────────────
def sync_once(ws_dir: str, db_path: str, history_path: str) -> dict:
    """Import the other computers' changes, then publish ours. Returns what happened."""
    state = load_state(ws_dir)
    key, folder = read_key(ws_dir), state.get("folder", "")
    if not key or not folder:
        raise SyncError("Sync is off")
    if not os.path.isdir(folder):
        raise SyncError("The Google Drive folder isn't there — is Google Drive running and signed in?")
    me = computer_id(ws_dir)
    seen = state.setdefault("seen", {})
    others, problems = [], []
    totals = {"added": 0, "updated": 0, "members": 0, "sent": 0, "wishes": 0}
    for name in sorted(os.listdir(folder)):
        if not name.endswith(EXT) or name.startswith(me):    # ours (also Drive's "name (1)" copies of it)
            continue
        path = os.path.join(folder, name)
        info = seen.get(name, {})
        # one computer's file that can't be read right now (still downloading, offline, a
        # different passphrase) never stops the others — or our own upload — from syncing
        try:
            st = os.stat(path)
            stamp = f"{st.st_mtime_ns}:{st.st_size}"
            if info.get("stamp") != stamp:
                data = _decrypt(path, key)
                for k, v in merge(db_path, history_path, data).items():
                    totals[k] += v
                info = {"stamp": stamp, "name": data.get("name", name), "at": data.get("at", "")}
                seen[name] = info
        except (SyncError, OSError) as e:
            problems.append(f"{info.get('name') or name}: {e}")
        others.append({"name": info.get("name", name), "at": info.get("at", "")})
    try:
        exported = export(ws_dir, db_path, history_path, key, folder, state.get("name") or socket.gethostname(), state)
    except (SyncError, OSError) as e:          # what we merged in is kept; our upload is retried next round
        exported = False
        problems.append(f"this computer's file: {e}")
    state["last"] = datetime.now().isoformat(timespec="seconds")
    save_state(ws_dir, state)
    return {**totals, "computers": others, "exported": exported, "at": state["last"], "problems": problems}
