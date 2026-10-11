#!/bin/zsh
# ─────────────────────────────────────────────────────────────
# Star Health Renewal Automation — double-click to start.
#
# Starts the backend (which also serves the dashboard) and opens
# http://localhost:8000 in the browser. Keep this window open while
# you work; close it (or press Ctrl+C) to stop everything.
# If it is already running, this just opens the dashboard again.
# ─────────────────────────────────────────────────────────────

# Work from the project folder, even when started through a Desktop shortcut
cd "$(dirname "$(readlink -f "$0")")" || exit 1
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
URL="http://localhost:8000"

pause_and_exit() { echo; echo "Press Return to close this window."; read; exit 1; }

# Already running? Just open the dashboard.
if curl -s -o /dev/null "$URL/health"; then
  echo "Already running — opening the dashboard."
  open "$URL"
  exit 0
fi

# Pick the Python that has the automation's packages installed
PY=""
for candidate in python3 /usr/bin/python3; do
  if command -v "$candidate" >/dev/null && "$candidate" -c "import fastapi, uvicorn, playwright, pandas" 2>/dev/null; then
    PY="$candidate"; break
  fi
done
if [[ -z "$PY" ]]; then
  echo "❌ No Python with the required packages was found."
  echo "   Install them once with:  /usr/bin/python3 -m pip install -r requirements.txt"
  pause_and_exit
fi

# Rebuild the dashboard only when its code changed since the last build
if [[ ! -f frontend/dist/index.html ]] || [[ -n "$(find frontend/src frontend/index.html -newer frontend/dist/index.html -print -quit)" ]]; then
  if command -v npm >/dev/null; then
    echo "Building the dashboard (only after code changes)…"
    (cd frontend && { [[ -d node_modules ]] || npm install --silent; } && npm run build --silent) || {
      echo "❌ Dashboard build failed — see the messages above."; pause_and_exit; }
  elif [[ ! -f frontend/dist/index.html ]]; then
    echo "❌ The dashboard has not been built and npm is not installed."; pause_and_exit
  fi
fi

# Open the browser as soon as the server answers
( for _ in {1..60}; do curl -s -o /dev/null "$URL/health" && { open "$URL"; exit 0; }; sleep 0.5; done ) &

echo ""
echo "  ⭐ Star Health Renewal Automation is running at $URL"
echo "     Keep this window open while you work. Close it to stop."
echo ""
exec "$PY" backend/main.py
