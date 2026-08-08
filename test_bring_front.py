import subprocess
import time
from playwright.sync_api import sync_playwright

with sync_playwright() as p:
    browser1 = p.chromium.launch(headless=False)
    page1 = browser1.new_page()
    page1.goto("https://example.com")
    
    browser2 = p.chromium.launch(headless=False)
    page2 = browser2.new_page()
    page2.goto("https://httpbin.org/html")
    
    time.sleep(1)
    
    # page1 is in browser1, page2 is in browser2
    # bring page1 to front
    page1.bring_to_front()
    subprocess.run(["osascript", "-e", 'tell application "Chromium" to activate'])
    time.sleep(2)
    
    # bring page2 to front
    page2.bring_to_front()
    subprocess.run(["osascript", "-e", 'tell application "Chromium" to activate'])
    time.sleep(2)
    
    browser1.close()
    browser2.close()
