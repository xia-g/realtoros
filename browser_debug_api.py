"""Debug: replicate EXACT bundled api.get (Bearer prefix) in browser."""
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
        window.console.error = function(...args){ window.__jsErrors.push(args.map(String).join(' ')); };
        window.onerror = function(msg){ window.__jsErrors.push(String(msg)); return false; };
        window.onunhandledrejection = function(e){ window.__jsErrors.push('REJECTION: '+String(e.reason)); };
        """)

        driver.get(f"{FRONTEND}/deals")
        wait.until(EC.presence_of_element_located((By.TAG_NAME, "table")))
        time.sleep(8)

        rows = driver.find_elements(By.TAG_NAME, "tr")
        print("TABLE ROWS:", len(rows))
        for i, r in enumerate(rows):
            print(f"  row{i}:", r.text[:120])

        # Exact bundled api.get replication: fetch to ABSOLUTE url with Bearer
        rep = driver.execute_script(
            "return (async()=>{"
            "const t=%s;"
            "const r=await fetch('http://127.0.0.1:8090/api/v1/deals',{headers:{'Content-Type':'application/json',...(t?{Authorization:'Bearer '+t}:{}),'Accept':'application/json'}});"
            "return {ok:r.ok, status:r.status, text:await r.text()};"
            "})()" % json.dumps(token)
        )
        print("BUNDLED-STYLE FETCH:", rep)

        # Also test via relative path (Next.js rewrite)
        rep2 = driver.execute_script(
            "return (async()=>{"
            "const t=%s;"
            "const r=await fetch('/api/v1/deals',{headers:{'Content-Type':'application/json',...(t?{Authorization:'Bearer '+t}:{}),'Accept':'application/json'}});"
            "return {ok:r.ok, status:r.status, text:await r.text()};"
            "})()" % json.dumps(token)
        )
        print("RELATIVE FETCH:", rep2)

        js_errors = driver.execute_script("return window.__jsErrors || []")
        print("JS ERRORS:", js_errors[:10])
    finally:
        driver.quit()
    return 0


if __name__ == "__main__":
    sys.exit(main())
