#!/bin/bash

# Move into the directory where this script is located
cd "$(dirname "$0")"

# Function to clean up background processes when the terminal is closed
cleanup() {
    echo ""
    echo "🛑 Shutting down servers..."
    kill $BACKEND_PID $FRONTEND_PID 2>/dev/null
    exit 0
}

# Trap the exit signals so we clean up cleanly
trap cleanup EXIT INT TERM

echo "============================================================"
echo "🌟 Starting Star Health Automation..."
echo "============================================================"

# Start Backend
echo "→ Starting Backend (FastAPI)..."
cd backend
/opt/homebrew/bin/python3.11 main.py &
BACKEND_PID=$!
cd ..

# Start Frontend
echo "→ Starting Frontend (React/Vite)..."
cd frontend
npm run dev &
FRONTEND_PID=$!
cd ..

# Give servers a couple of seconds to boot up
sleep 2

# Open the user's default browser to the app
echo "→ Opening Application in Browser..."
open http://localhost:5173

echo ""
echo "============================================================"
echo "✅ Application is Running!"
echo "⚠️ IMPORTANT: Keep this terminal window open while using the app."
echo "To stop everything, simply close this window or press Ctrl+C."
echo "============================================================"

# Wait indefinitely until the user closes the window
wait
