import subprocess
import time
from playwright.sync_api import sync_playwright

with sync_playwright() as p:
    browser = p.chromium.launch(headless=False)
    ctx1 = browser.new_context()
    page1 = ctx1.new_page()
    page1.goto("https://example.com")

    ctx2 = browser.new_context()
    page2 = ctx2.new_page()
    page2.goto("https://httpbin.org/html")
    
    time.sleep(2)
    # Bring page1 to front
    page1.bring_to_front()
    subprocess.run(["osascript", "-e", 'tell application "Chromium" to activate'])
    
    # We can check which one has focus. In JS, document.hasFocus()
    time.sleep(1)
    focus1 = page1.evaluate("document.hasFocus()")
    focus2 = page2.evaluate("document.hasFocus()")
    print(f"Page 1 focus: {focus1}")
    print(f"Page 2 focus: {focus2}")
    
    browser.close()
