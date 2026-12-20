"""
build_windows_package.py — makes StarRenewals-<version>.zip: ONE package for Windows and Mac.
Windows: double-click Install.bat.  Mac: double-click Install.command.

    python3 tools/build_windows_package.py             # just the zip
    python3 tools/build_windows_package.py --publish   # zip + publish it: laptops offer "Update now"

--publish creates a release of the GitHub repo (via the gh CLI) with the
zip and SHA256.txt. The commit must be pushed first. Versions are v<build>-<commit>,
where <build> is at least the commit count and greater than the latest published build.

The program comes ONLY from what's committed in git (git archive), so customer
data, logins, phone numbers or browser sessions on this Mac can never end up in
the zip. The dashboard is built here, so the laptop doesn't need Node.
Output: dist/StarRenewals-<version>.zip
"""
import hashlib
import io
import json
import re
import os
import subprocess
import sys
import tarfile
import zipfile
from datetime import date

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LEAVE_OUT = ("Dockerfile", "docker-compose.yml", "Caddyfile", ".dockerignore", ".env.example", "DEPLOY.md",
             ".githooks/", ".github/", "cloud/", "docs/", "tests/", "tools/",
             "frontend/src/", "frontend/public/", "frontend/tests/", "frontend/node_modules/", "frontend/dist/")
WINDOWS_TEXT = (".bat", ".ps1", ".txt")
EXECUTABLE = (".command", ".sh")       # Mac: must keep "can run" permission inside the zip
FORBIDDEN = (".csv", ".pdf", ".db", ".sqlite", ".age", ".env", "settings.json", "accounts.json", "local_settings.json")


def run(cmd, cwd=ROOT):
    return subprocess.run(cmd, cwd=cwd, check=True, capture_output=True, text=True).stdout


def clean_for_release(status: str) -> bool:
    # The laptop's unstaged Worker config is deliberate and never copied to the
    # desktop package. Everything else must be committed before building.
    return all(line == " M cloud/wrangler.toml" for line in status.splitlines() if line)


def next_build(count: int, tags: list[str]) -> int:
    published = [int(m.group(1)) for tag in tags
                 if (m := re.fullmatch(r"(?:win-)?v(\d+)-[0-9a-f]{6,40}", tag))]
    return max([count, *(n + 1 for n in published)])


def main() -> int:
    if not clean_for_release(run(["git", "status", "--porcelain"])):
        print("Commit your changes first — the package is built from git only.")
        return 1
    publish = "--publish" in sys.argv
    commit = run(["git", "rev-parse", "--short", "HEAD"]).strip()
    build = int(run(["git", "rev-list", "--count", "HEAD"]).strip())
    previous = ""
    if publish:
        branch = run(["git", "rev-parse", "--abbrev-ref", "HEAD"]).strip()
        run(["git", "fetch", "-q", "origin"])
        if run(["git", "rev-parse", "HEAD"]).strip() != run(["git", "rev-parse", f"origin/{branch}"]).strip():
            print(f"Push {branch} first — a published version must match GitHub."); return 1
        releases = json.loads(run(["gh", "release", "list", "--limit", "100", "--json", "tagName,isDraft,isPrerelease"]))
        tags = [r["tagName"] for r in releases if not r["isDraft"] and not r["isPrerelease"]]
        if tags:
            previous = run(["gh", "release", "view", "--json", "tagName", "-q", ".tagName"]).strip()
            build = next_build(build, [*tags, previous])
            if previous.removeprefix("win-").split("-")[-1] == commit:
                print("This commit is already the latest published release."); return 0
    version = f"v{build}-{commit}"

    print("Building the dashboard…")
    subprocess.run(["npm", "ci", "--no-audit", "--no-fund", "--silent"], cwd=os.path.join(ROOT, "frontend"), check=True)
    subprocess.run(["npm", "run", "build", "--silent"], cwd=os.path.join(ROOT, "frontend"), check=True)

    archive = subprocess.run(["git", "archive", "--format=tar", "HEAD"], cwd=ROOT, check=True, capture_output=True).stdout
    os.makedirs(os.path.join(ROOT, "dist"), exist_ok=True)
    out_path = os.path.join(ROOT, "dist", f"StarRenewals-{version}.zip")
    for old in os.listdir(os.path.join(ROOT, "dist")):        # keep only the newest package
        if old.startswith("StarRenewals-") and old.endswith(".zip"):
            os.remove(os.path.join(ROOT, "dist", old))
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
            elif name == "mac/Install.command":
                name = "Install.command"
            elif name == "windows/How to install.txt":
                name = "How to install.txt"
            if name.endswith(WINDOWS_TEXT):
                data = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")   # Windows line endings
            info = zipfile.ZipInfo(f"{top}/{name}", date_time=(2020, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (0o100755 if name.endswith(EXECUTABLE) else 0o100644) << 16
            z.writestr(info, data)
            files += 1
        dist = os.path.join(ROOT, "frontend", "dist")
        for folder, _, names in os.walk(dist):
            for n in names:
                full = os.path.join(folder, n)
                z.write(full, f"{top}/frontend/dist/{os.path.relpath(full, dist).replace(os.sep, '/')}")
                files += 1
        z.writestr(f"{top}/VERSION.txt", f"Star Renewals {version}  ({date.today():%Y-%m-%d})\r\n")
    print(f"✅ {out_path}  ({files} files, {os.path.getsize(out_path) // 1024} KB)")
    sha_path = os.path.join(ROOT, "dist", "SHA256.txt")
    with open(out_path, "rb") as f:
        digest = hashlib.sha256(f.read()).hexdigest()
    with open(sha_path, "w") as f:
        f.write(f"{digest}  {os.path.basename(out_path)}\n")
    if not publish:
        return 0
    since = f"{previous.removeprefix('win-').split('-')[-1]}..HEAD" if previous else "-10"
    try:
        notes = run(["git", "log", "--no-merges", "--format=- %s", since]).strip()
    except subprocess.CalledProcessError:
        notes = run(["git", "log", "--no-merges", "--format=- %s", "-10"]).strip()
    # Upload both assets to a draft first. An interrupted upload must not
    # advertise an incomplete update to every laptop.
    tag = f"win-{version}"
    subprocess.run(["gh", "release", "create", tag, out_path, sha_path, "--target", commit_full(),
                    "--title", f"Star Renewals {version}", "--notes", notes or "- Small improvements",
                    "--draft"], cwd=ROOT, check=True)
    subprocess.run(["gh", "release", "edit", tag, "--draft=false", "--latest"], cwd=ROOT, check=True)
    print(f"🚀 Published {version} — Windows laptops and Macs will offer \"Update now\" within 12 hours (or at their next start).")
    return 0


def commit_full() -> str:
    return run(["git", "rev-parse", "HEAD"]).strip()


if __name__ == "__main__":
    sys.exit(main())

