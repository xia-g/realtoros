"""Debug browser E2E — capture React render errors for deals page."""
from __future__ import annotations

import json
import sys
import time
from selenium import webdriver
from selenium.webdriver.firefox.options import Options
from selenium.webdriver.firefox.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

FRONTEND = "http://127.0.0.1:3000"
EMAIL = "test@example.com"
PASSWORD = "password123"


def main() -> int:
    opts = Options()
    opts.add_argument("-headless")
    driver = webdriver.Firefox(options=opts, service=Service("/snap/bin/geckodriver"))
    wait = WebDriverWait(driver, 15)
    try:
        driver.get(f"{FRONTEND}/login")
        wait.until(EC.presence_of_element_located((By.NAME, "email")))
        driver.find_element(By.NAME, "email").send_keys(EMAIL)
        driver.find_element(By.NAME, "password").send_keys(PASSWORD)
        driver.find_element(By.XPATH, "//button[contains(text(), 'Войти')]").click()
        wait.until(EC.url_contains("/clients"))

        token = driver.execute_script(
            "return JSON.parse(localStorage.getItem('realtor-auth') || '{}')?.state?.token"
        )

        driver.execute_script("""
        window.__jsErrors = [];
        const orig = window.console.error;
        window.console.error = function(...args){ window.__jsErrors.push(args.map(String).join(' ')); orig.apply(window.console, args); };
        window.onerror = function(msg){ window.__jsErrors.push(String(msg)); return false; };
        window.onunhandledrejection = function(e){ window.__jsErrors.push('REJECTION: '+String(e.reason)); };
        """)

        driver.get(f"{FRONTEND}/deals")
        wait.until(EC.presence_of_element_located((By.TAG_NAME, "table")))
        time.sleep(6)

        rows = driver.find_elements(By.TAG_NAME, "tr")
        print("TABLE ROWS:", len(rows))
        for i, r in enumerate(rows):
            print(f"  row{i}:", r.text[:120])

        js_errors = driver.execute_script("return window.__jsErrors || []")
        print("JS ERRORS:", js_errors[:8])

        res = driver.execute_script(
            "return fetch('/api/v1/deals', {headers:{Authorization:'Bearer '+%s}}).then(r=>r.json()).then(j=>({ok:true, total:j.total, itemsLen:j.items?.length, first:j.items?.[0]})).catch(e=>({ok:false, msg:String(e)}))" % json.dumps(token)
        )
        print("DIRECT FETCH:", res)
    finally:
        driver.quit()
    return 0


if __name__ == "__main__":
    sys.exit(main())
