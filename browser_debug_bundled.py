"""Debug: call the actual bundled api.get function directly."""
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
        print("token:", token[:30] if token else None)

        driver.get(f"{FRONTEND}/deals")
        wait.until(EC.presence_of_element_located((By.TAG_NAME, "table")))
        time.sleep(8)

        rows = driver.find_elements(By.TAG_NAME, "tr")
        print("TABLE ROWS:", len(rows))
        for i, r in enumerate(rows):
            print(f"  row{i}:", r.text[:120])

        # Check token at time of page load via localStorage
        token2 = driver.execute_script(
            "return JSON.parse(localStorage.getItem('realtor-auth') || '{}')?.state?.token"
        )
        print("token on deals page:", token2[:30] if token2 else None)

        # Try to access the bundled api module
        rep = driver.execute_script(
            "return (async()=>{"
            "try{"
            "const mod = await __webpack_require__.ea(Promise.resolve()).then(()=>__webpack_require__(60071));"
            "console.log('module loaded', Object.keys(mod));"
            "const r = await mod.api.get('/api/v1/deals');"
            "return {ok:true, data:JSON.stringify(r)};"
            "}catch(e){return {ok:false, err:String(e)};"
            "})()"
        )
        print("BUNDLED MODULE CALL:", rep)
    finally:
        driver.quit()
    return 0


if __name__ == "__main__":
    sys.exit(main())
