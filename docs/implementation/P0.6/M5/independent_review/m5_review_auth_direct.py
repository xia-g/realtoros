"""Diagnostic: test session() against :8090 directly (what the app actually calls)."""
from __future__ import annotations
import json, time
from selenium import webdriver
from selenium.webdriver.firefox.options import Options
from selenium.webdriver.firefox.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

FRONTEND = "http://127.0.0.1:3000"
EMAIL = "test@example.com"
PASSWORD = "password123"

opts = Options(); opts.add_argument("-headless")
driver = webdriver.Firefox(options=opts, service=Service("/snap/bin/geckodriver"))
wait = WebDriverWait(driver, 20)
try:
    driver.get(f"{FRONTEND}/login")
    wait.until(EC.presence_of_element_located((By.NAME, "email")))
    driver.find_element(By.NAME, "email").send_keys(EMAIL)
    driver.find_element(By.NAME, "password").send_keys(PASSWORD)
    driver.find_element(By.XPATH, "//button[contains(text(),'Войти')]").click()
    wait.until(EC.url_contains("/clients"))
    t1 = driver.execute_script("return JSON.parse(localStorage.getItem('realtor-auth')||'{}')?.state?.token")
    print("1) After login - TOKEN:", (t1[:24] + "...") if t1 else None)

    # Test session() against :8090 directly (what api.ts session() actually calls)
    session_status_8090 = driver.execute_script("""
        const token = JSON.parse(localStorage.getItem('realtor-auth')||'{}')?.state?.token;
        return fetch('http://127.0.0.1:8090/api/v1/auth/session', {
            headers: { Authorization: 'Bearer ' + token }
        }).then(r => r.status).catch(e => 'ERR:' + e.message);
    """)
    print("2) Browser session() vs :8090 (direct):", session_status_8090)

    # Now navigate to /documents/ and check token
    driver.execute_script("window.location.href='/documents/';")
    time.sleep(4)
    url_after = driver.execute_script("return window.location.href")
    t2 = driver.execute_script("return JSON.parse(localStorage.getItem('realtor-auth')||'{}')?.state?.token")
    print("3) After nav to /documents/ - URL:", url_after)
    print("   TOKEN:", (t2[:24] + "...") if t2 else None)
    body = driver.find_element(By.TAG_NAME, "body").text
    print("   BODY_HEAD:", body[:200].replace("\n", " | "))
    print("   HAS_AUTH_ERROR:", "Authentication required" in body)

finally:
    driver.quit()
