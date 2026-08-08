import subprocess
import time
from playwright.sync_api import sync_playwright

with sync_playwright() as p:
    browser1 = p.chromium.launch(headless=False)
    page1 = browser1.new_page()
    page1.set_content("<title>Portal Dashboard</title><h1>Portal</h1>")
    
    browser2 = p.chromium.launch(headless=False)
    page2 = browser2.new_page()
    page2.set_content("<title>(1) WhatsApp Web</title><h1>WhatsApp</h1>")
    
    time.sleep(1)
    
    script = """
    tell application "Chromium"
        activate
        try
            set targetWindow to (first window whose title contains "WhatsApp")
            set index of targetWindow to 1
        end try
    end tell
    """
    
    # We want to bring the WhatsApp window to front using AppleScript
    subprocess.run(["osascript", "-e", script])
    time.sleep(2)
    
    browser1.close()
    browser2.close()
