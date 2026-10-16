"""
build_windows_package.py — makes StarRenewals-Windows-<version>.zip to send to a Windows laptop.

    python3 tools/build_windows_package.py

The program comes ONLY from what's committed in git (git archive), so customer
data, logins, phone numbers or browser sessions on this Mac can never end up in
the zip. The dashboard is built here, so the laptop doesn't need Node.
Output: dist/StarRenewals-Windows-<date>-<commit>.zip
"""
import io
import os
import subprocess
import sys
import tarfile
import zipfile
from datetime import date

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LEAVE_OUT = ("Dockerfile", "docker-compose.yml", "Caddyfile", ".dockerignore", ".env.example", "DEPLOY.md",
             ".githooks/", "tests/", "tools/", "frontend/src/", "frontend/public/", "frontend/node_modules/")
WINDOWS_TEXT = (".bat", ".ps1", ".txt")
FORBIDDEN = (".csv", ".pdf", ".db", ".sqlite", ".age", ".env", "settings.json", "accounts.json", "local_settings.json")


def run(cmd, cwd=ROOT):
    return subprocess.run(cmd, cwd=cwd, check=True, capture_output=True, text=True).stdout


def main() -> int:
    if run(["git", "status", "--porcelain"]).strip():
        print("Commit your changes first — the package is built from git only.")
        return 1
    commit = run(["git", "rev-parse", "--short", "HEAD"]).strip()
    version = f"{date.today():%Y-%m-%d}-{commit}"

    print("Building the dashboard…")
    subprocess.run(["npm", "ci", "--no-audit", "--no-fund", "--silent"], cwd=os.path.join(ROOT, "frontend"), check=True)
    subprocess.run(["npm", "run", "build", "--silent"], cwd=os.path.join(ROOT, "frontend"), check=True)

    archive = subprocess.run(["git", "archive", "--format=tar", "HEAD"], cwd=ROOT, check=True, capture_output=True).stdout
    os.makedirs(os.path.join(ROOT, "dist"), exist_ok=True)
    out_path = os.path.join(ROOT, "dist", f"StarRenewals-Windows-{version}.zip")
    top = "StarRenewals"
    files = 0
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as z, tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        for m in tar.getmembers():
            if not m.isfile() or m.name.startswith(LEAVE_OUT) or m.name in LEAVE_OUT:
                continue
            if m.name.lower().endswith(FORBIDDEN) or os.path.basename(m.name).lower() in FORBIDDEN:
                print(f"Refusing to package {m.name} — it looks like data or a secret."); return 1
            data = tar.extractfile(m).read()
            name = m.name
            if name == "windows/Install.bat":
                name = "Install.bat"                       # at the top, where people look
            elif name == "windows/How to install.txt":
                name = "How to install.txt"
            if name.endswith(WINDOWS_TEXT):
                data = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")   # Windows line endings
            z.writestr(f"{top}/{name}", data)
            files += 1
        dist = os.path.join(ROOT, "frontend", "dist")
        for folder, _, names in os.walk(dist):
            for n in names:
                full = os.path.join(folder, n)
                z.write(full, f"{top}/frontend/dist/{os.path.relpath(full, dist).replace(os.sep, '/')}")
                files += 1
        z.writestr(f"{top}/VERSION.txt", f"Star Renewals {version}\r\n")
    print(f"✅ {out_path}  ({files} files, {os.path.getsize(out_path) // 1024} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
