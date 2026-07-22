from playwright.sync_api import sync_playwright
import os, time
BASE_DIR = "/Users/yashwanth/Documents/renewal automation claude"
TEMP_DIR = os.path.join(BASE_DIR, "temp_chrome_profile_wa")
with sync_playwright() as p:
    browser = p.chromium.launch_persistent_context(
        TEMP_DIR,
        headless=True,
        args=["--no-sandbox"]
    )
    page = browser.pages[0] if browser.pages else browser.new_page()
    page.goto("https://web.whatsapp.com", timeout=60000)
    time.sleep(10)
    page.screenshot(path="wa_screenshot.png")
    browser.close()
    print("Screenshot saved to wa_screenshot.png")
