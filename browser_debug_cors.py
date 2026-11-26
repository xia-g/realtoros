"""Debug: test cross-origin absolute URL fetch from browser."""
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
        window.__results = {};
        """)

        # Test absolute URL fetch (what api-client.ts uses)
        abs_res = driver.execute_script(
            "return fetch('http://127.0.0.1:8090/api/v1/deals', {headers:{Authorization:'Bearer '+%s}}).then(r=>({ok:r.ok, status:r.status, body:r.text()})).catch(e=>({ok:false, err:String(e)}))" % json.dumps(token)
        )
        print("ABSOLUTE URL fetch:", abs_res)

        rel_res = driver.execute_script(
            "return fetch('/api/v1/deals', {headers:{Authorization:'Bearer '+%s}}).then(r=>({ok:r.ok, status:r.status, body:r.text()})).catch(e=>({ok:false, err:String(e)}))" % json.dumps(token)
        )
        print("RELATIVE URL fetch:", rel_res)

        # Check CORS headers via options/actual
        cors = driver.execute_script(
            "return fetch('http://127.0.0.1:8090/api/v1/deals', {headers:{Authorization:'Bearer '+%s}}).then(r=>({status:r.status, 'access-control-allow-origin':r.headers.get('access-control-allow-origin')})).catch(e=>({err:String(e)}))" % json.dumps(token)
        )
        print("CORS headers:", cors)
    finally:
        driver.quit()
    return 0


if __name__ == "__main__":
    sys.exit(main())
