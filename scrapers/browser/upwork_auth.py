"""Helper script to log into Upwork and save storage state."""

import os
from playwright.sync_api import sync_playwright

def main():
    base_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    auth_path = os.path.join(base_dir, "upwork_auth_state.json")
    
    print("=" * 80, flush=True)
    print("UPWORK AUTHENTICATION SETUP", flush=True)
    print("This utility will open a headed browser so you can log into your Upwork account.", flush=True)
    print("Once logged in, it will save the session state to allow headless runs in production.", flush=True)
    print("=" * 80, flush=True)
    
    print("Step 1: Initializing Playwright...", flush=True)
    with sync_playwright() as p:
        print("Step 2: Launching headed Chromium...", flush=True)
        browser = p.chromium.launch(
            headless=False,
            args=[
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--disable-gpu",
                "--disable-blink-features=AutomationControlled",
            ]
        )
        print("Step 3: Creating browser context...", flush=True)
        context = browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
            viewport={"width": 1920, "height": 1080}
        )
        print("Step 4: Opening new page...", flush=True)
        page = context.new_page()
        
        login_url = "https://www.upwork.com/ab/account-security/login"
        print(f"Step 5: Navigating to login page ({login_url})...", flush=True)
        try:
            page.goto(login_url, timeout=30000)
            print("Step 6: Navigation completed successfully.", flush=True)
        except Exception as e:
            print(f"ERROR: Navigation failed/timed out: {e}", flush=True)
            print("We will attempt to wait in case the page loaded partially...", flush=True)
        
        print("\nPlease enter your credentials and log in manually in the browser window.", flush=True)
        print("Complete any 2FA/Verification checks if prompted.", flush=True)
        input("Once you are fully logged in and see your main Upwork dashboard, press ENTER here to save session...")
        
        context.storage_state(path=auth_path)
        print(f"\nAuthentication state successfully saved to: {auth_path}", flush=True)
        browser.close()

if __name__ == "__main__":
    main()
