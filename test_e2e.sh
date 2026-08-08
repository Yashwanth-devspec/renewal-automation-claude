export RENEWAL_MODE="notice"
export RENEWAL_FROM="01/08/2026"
export RENEWAL_TO="10/08/2026"
export WHATSAPP_MESSAGE="TEST MESSAGE NOTICE {name}"
export REMINDER_MESSAGE="TEST MESSAGE REMINDER {name}"

echo "=== Running Phase 1 ==="
python3 phase1_scraper.py

echo "=== Review Gate (Simulated) ==="
sleep 2

echo "=== Running Phase 2 ==="
python3 phase2_whatsapp.py
