#!/bin/bash
# Star Renewals — installs (or updates) the renewal automation for this Mac user.
# Run it by double-clicking "Install.command". Safe to run again: it updates the
# program and keeps all data (customers, PDFs, logins, settings).
#
#   Program:  ~/Library/Application Support/StarRenewals/app    (replaced on every install)
#   Python:   ~/Library/Application Support/StarRenewals/venv   (the automation's own packages)
#   Data:     ~/Library/Application Support/StarRenewals/data   (never touched by an install)
#
# --auto: started by "Update now" in the dashboard — no questions, reopens the dashboard at the end.

set -euo pipefail
AUTO=0; [ "${1:-}" = "--auto" ] && AUTO=1
PACKAGE="$(cd "$(dirname "$0")/.." && pwd)"
ROOT="$HOME/Library/Application Support/StarRenewals"
APP="$ROOT/app"
VENV="$ROOT/venv"
source "$PACKAGE/mac/python_env.sh"

say()  { echo "   $1"; }
step() { echo; echo "== $1"; }
fail() { echo; echo "   Something went wrong: $1"; echo "   Take a screenshot of this window and send it — nothing was lost."
         [ $AUTO = 1 ] && read -r -p "   Press Return to close"; exit 1; }
trap 'fail "the step above stopped with an error"' ERR

echo
if [ $AUTO = 1 ]; then echo "  Star Renewals — updating to the new version"; else echo "  Star Renewals — install"; fi
echo "  This takes a few minutes the first time. Keep this window open."

step "[1/6] Checking Python"
if ! PY="$(find_python "$VENV/bin/python" python3 \
    /opt/homebrew/bin/python3 /usr/local/bin/python3 \
    /opt/homebrew/bin/python3.13 /opt/homebrew/bin/python3.12 /opt/homebrew/bin/python3.11 /opt/homebrew/bin/python3.10 \
    /usr/local/bin/python3.13 /usr/local/bin/python3.12 /usr/local/bin/python3.11 /usr/local/bin/python3.10 \
    /usr/bin/python3)"; then
  fail "Python 3.10 or newer is required. Install Python from python.org, or use your existing Homebrew Python, then run Install again."
fi
say "Using $("$PY" -c 'import sys; print(sys.executable, sys.version.split()[0])')"

step "[2/6] Stopping an older copy, if it is running"
pkill -f "StarRenewals/app/backend/main.py" 2>/dev/null && say "Stopped the running copy." || true
sleep 2

step "[3/6] Copying the program"
mkdir -p "$ROOT"
rm -rf "$APP"; mkdir -p "$APP"
( cd "$PACKAGE" && tar --exclude "./Install.command" --exclude "./Install.bat" -cf - . ) | ( cd "$APP" && tar -xf - )
say "Program copied to $APP"

step "[4/6] Installing what the automation needs"
say "Downloads about 150 MB — takes 5 to 10 minutes the first time (updates are faster). Please wait."
prepare_venv "$PY" "$VENV" || fail "could not prepare Python 3.10+; the old environment, if any, is backed up"
"$VENV/bin/python" -m pip install --upgrade pip --disable-pip-version-check --progress-bar on
"$VENV/bin/python" -m pip install -r "$APP/requirements.txt" --disable-pip-version-check --progress-bar on

step "[5/6] Carrying over the old Mac version's memory"
OLD="$HOME/Documents/renewal automation claude"
if [ -f "$ROOT/data/.old_mac_imported" ]; then
  say "Already done before."
else
  mkdir -p "$ROOT/data"
  "$VENV/bin/python" "$APP/mac/import_old_mac_data.py" "$OLD" "$ROOT/data"
  touch "$ROOT/data/.old_mac_imported"
fi

step "[6/6] Creating the \"Star Renewals\" icon"
ICON_APP="$HOME/Desktop/Star Renewals.app"
rm -rf "$ICON_APP"
osacompile -o "$ICON_APP" -e "do shell script \"'$VENV/bin/python' '$APP/desktop/launcher.py' > /dev/null 2>&1 &\"" >/dev/null
mkdir -p "$HOME/Applications"; rm -rf "$HOME/Applications/Star Renewals.app"; cp -R "$ICON_APP" "$HOME/Applications/"
say "Icon added to the Desktop (and to Applications in your home folder)."

echo
echo "== All done"
say "Double-click \"Star Renewals\" on the Desktop to open it."
say "Your data is kept in $ROOT/data — installing an update never touches it."
if [ $AUTO = 1 ]; then ANSWER=y; say "Opening the dashboard again..."; else read -r -p "   Open it now? (Y/n) " ANSWER || ANSWER=y; fi
if [ "${ANSWER:-y}" != "n" ] && [ "${ANSWER:-y}" != "N" ]; then
  "$VENV/bin/python" "$APP/desktop/launcher.py" || fail "the dashboard could not start; check $ROOT/logs/app.log"
fi
