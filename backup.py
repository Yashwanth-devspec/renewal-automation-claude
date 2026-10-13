"""
backup.py — encrypted backups of DATA_DIR (customer lists, PDFs, send history,
settings, logins).

Encryption uses age (https://age-encryption.org) with a PUBLIC key: the server
can make backups but cannot open them. Only the private key — kept by the
admin, never on the server — can. The archive is streamed straight into age,
so unencrypted customer data is never written to disk, not even briefly.

Left out on purpose:
  profiles/   logged-in portal / WhatsApp sessions — a copied WhatsApp session is
              logged out anyway; after a restore, scan the QR / log in again
  snapshots/  failure screenshots, only for diagnosing website changes

Environment:
  BACKUP_AGE_RECIPIENT     the age public key(s) (age1…), space- or comma-separated.
                           Unset = backups off (never written unencrypted).
  BACKUP_DIR               where encrypted backups are kept (default: next to DATA_DIR)
  BACKUP_KEEP              how many to keep there (default 14)
  BACKUP_REMOTE            optional rclone destination, e.g. gdrive:renewal-backups
  BACKUP_REMOTE_KEEP_DAYS  delete remote copies older than this (default 60)

Restore (on a computer with the private key):
  age -d -i renewals-backup-key.txt renewals_<date>.tar.gz.age | tar xz
"""
import json
import os
import re
import shutil
import subprocess
import tarfile
import threading
import time
from datetime import datetime

from config import DATA_DIR

BACKUP_DIR = os.environ.get("BACKUP_DIR") or os.path.join(os.path.dirname(os.path.abspath(DATA_DIR)), "backups")
SUFFIX = ".tar.gz.age"
NAME_RE = re.compile(r"^renewals_\d{4}-\d{2}-\d{2}_\d{6}\.tar\.gz\.age$")
SKIP_DIRS = {"profiles", "snapshots"}
_lock = threading.Lock()


class BackupError(Exception):
    pass


def recipients() -> list:
    return [r for r in re.split(r"[\s,]+", os.environ.get("BACKUP_AGE_RECIPIENT", "")) if r]


def enabled() -> bool:
    return bool(recipients())


def _keep() -> int:
    try:
        return max(1, int(os.environ.get("BACKUP_KEEP", "14")))
    except ValueError:
        return 14


def _status_path() -> str:
    return os.path.join(BACKUP_DIR, "status.json")


def status() -> dict:
    try:
        with open(_status_path(), encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return {}


def _save_status(update: dict):
    os.makedirs(BACKUP_DIR, exist_ok=True)
    current = {**status(), **update}
    tmp = _status_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(current, f)
    os.replace(tmp, _status_path())


def list_backups() -> list:
    """[{name, size, at}] newest first — only finished, encrypted backups."""
    try:
        names = [n for n in os.listdir(BACKUP_DIR) if NAME_RE.match(n)]
    except FileNotFoundError:
        return []
    out = []
    for n in sorted(names, reverse=True):
        st = os.stat(os.path.join(BACKUP_DIR, n))
        out.append({"name": n, "size": st.st_size,
                    "at": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds")})
    return out


def path_of(name: str) -> str:
    """Full path of a listed backup; refuses anything else (no path tricks)."""
    if not NAME_RE.match(name or "") or not os.path.isfile(os.path.join(BACKUP_DIR, name)):
        raise BackupError("No such backup")
    return os.path.join(BACKUP_DIR, name)


def _filter(info: tarfile.TarInfo):
    parts = info.name.split("/")
    if SKIP_DIRS & set(parts[:-1]) or (info.isdir() and parts[-1] in SKIP_DIRS):
        return None
    if info.name.endswith((".tmp", ".partial")) or parts[-1] == ".stop_requested":
        return None
    if not (info.isfile() or info.isdir()):      # no links / devices in a backup
        return None
    return info


def _prune():
    for old in list_backups()[_keep():]:
        os.remove(os.path.join(BACKUP_DIR, old["name"]))


def _upload(path: str) -> str:
    """Copy to BACKUP_REMOTE with rclone (if set); returns '' or what went wrong."""
    remote = os.environ.get("BACKUP_REMOTE", "").strip()
    if not remote:
        return ""
    if not shutil.which("rclone"):
        return "rclone is not installed"
    days = os.environ.get("BACKUP_REMOTE_KEEP_DAYS", "60")
    try:
        subprocess.run(["rclone", "copyto", path, f"{remote.rstrip('/')}/{os.path.basename(path)}"],
                       check=True, capture_output=True, text=True, timeout=1800)
        subprocess.run(["rclone", "delete", remote, "--min-age", f"{int(days)}d", "--include", "renewals_*" + SUFFIX],
                       check=True, capture_output=True, text=True, timeout=600)
        return ""
    except subprocess.CalledProcessError as e:
        lines = (e.stderr or "").strip().splitlines()
        return (lines[-1] if lines else str(e))[:200]
    except (subprocess.TimeoutExpired, ValueError) as e:
        return str(e)[:200]


def make_backup(why: str = "Nightly backup") -> dict:
    """Write one encrypted backup of DATA_DIR. Raises BackupError (and records it) on failure."""
    if not _lock.acquire(blocking=False):
        raise BackupError("A backup is already running")
    started = time.time()
    try:
        if not enabled():
            raise BackupError("Backups are not set up — BACKUP_AGE_RECIPIENT is empty")
        if not shutil.which("age"):
            raise BackupError("The age encryption tool is not installed")
        if os.path.realpath(BACKUP_DIR).startswith(os.path.realpath(DATA_DIR) + os.sep):
            raise BackupError("BACKUP_DIR must be outside DATA_DIR (backups would include older backups)")
        os.makedirs(BACKUP_DIR, exist_ok=True)
        os.chmod(BACKUP_DIR, 0o700)
        name = f"renewals_{datetime.now():%Y-%m-%d_%H%M%S}{SUFFIX}"
        final = os.path.join(BACKUP_DIR, name)
        partial = final + ".partial"
        args = ["age"]
        for r in recipients():
            args += ["-r", r]
        try:
            fd = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "wb") as out:
                proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=out, stderr=subprocess.PIPE)
                try:
                    with tarfile.open(fileobj=proc.stdin, mode="w|gz") as tar:
                        tar.add(DATA_DIR, arcname="data", filter=_filter)
                    proc.stdin.close()
                except (BrokenPipeError, OSError):
                    pass                        # age stopped early — its error is read below
                err = proc.stderr.read().decode(errors="replace").strip()
                if proc.wait() != 0:
                    raise BackupError(f"Encryption failed: {err.splitlines()[-1] if err else 'age exited with an error'}")
            os.replace(partial, final)
        finally:
            if os.path.exists(partial):
                os.remove(partial)
        _prune()
        upload_problem = _upload(final)
        result = {"ok": True, "at": datetime.now().isoformat(timespec="seconds"), "why": why, "file": name,
                  "size": os.path.getsize(final), "seconds": round(time.time() - started, 1),
                  "remote": os.environ.get("BACKUP_REMOTE", "").strip(), "upload_error": upload_problem,
                  "message": "Backed up" + (f", but the copy to {os.environ.get('BACKUP_REMOTE')} failed: {upload_problem}"
                                            if upload_problem else "")}
        _save_status({**result, "last_ok": result["at"]})
        return result
    except BackupError as e:
        _save_status({"ok": False, "at": datetime.now().isoformat(timespec="seconds"), "why": why, "message": str(e)})
        raise
    except Exception as e:                      # disk full, permissions… — never crash the server
        _save_status({"ok": False, "at": datetime.now().isoformat(timespec="seconds"), "why": why,
                      "message": f"Backup failed: {e}"[:300]})
        raise BackupError(f"Backup failed: {e}") from e
    finally:
        _lock.release()


if __name__ == "__main__":       # python3 backup.py — one backup now (e.g. from cron or by hand)
    print(json.dumps(make_backup("By hand")))
