from playwright.sync_api import sync_playwright
import os
BASE_DIR = "/Users/yashwanth/Documents/renewal automation claude"
TEMP_DIR = os.path.join(BASE_DIR, "temp_chrome_profile_wa")
with sync_playwright() as p:
    browser = p.chromium.launch_persistent_context(TEMP_DIR, headless=True)
    page = browser.pages[0] if browser.pages else browser.new_page()
    page.goto("https://web.whatsapp.com", timeout=60000)
    try:
        page.wait_for_selector("#pane-side", timeout=15000)
        print("LOGGED_IN")
        
        # Check search button
        if page.is_visible("[data-testid='chat-list-search']"):
            print("SEARCH_TESTID_FOUND")
        elif page.is_visible("button[aria-label='New chat']"):
            print("SEARCH_ARIA_NEW_CHAT_FOUND")
        elif page.is_visible("button[aria-label='Search']"):
            print("SEARCH_ARIA_SEARCH_FOUND")
        elif page.is_visible("div[contenteditable='true'][data-tab='3']"):
            print("SEARCH_INPUT_FOUND")
        else:
            print("SEARCH_NOT_FOUND")
    except Exception as e:
        print("NOT_LOGGED_IN", e)
    browser.close()
