"""Diagnostic repro of AuthProvider behavior after api-client fix."""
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
    url1 = driver.execute_script("return window.location.href")
    print("1) After login - URL:", url1)
    print("   TOKEN at /clients:", (t1[:24] + "...") if t1 else None)

    # navigate to /documents/
    driver.execute_script("window.location.href='/documents/';")
    time.sleep(3)
    url2 = driver.execute_script("return window.location.href")
    t2 = driver.execute_script("return JSON.parse(localStorage.getItem('realtor-auth')||'{}')?.state?.token")
    print("2) After nav to /documents/ - URL:", url2)
    print("   TOKEN:", (t2[:24] + "...") if t2 else None)
    body = driver.find_element(By.TAG_NAME, "body").text
    print("   BODY_HEAD:", body[:300].replace("\n", " | "))
    print("   HAS_AUTH_ERROR:", "Authentication required" in body)
    print("   REDIRECTED_TO_DASHBOARD:", "Дашборд" in body)

    # Try direct session API check via browser fetch
    session_ok = driver.execute_script("""
        return fetch('/api/v1/auth/session', {
            headers: { Authorization: 'Bearer ' + JSON.parse(localStorage.getItem('realtor-auth')||'{}')?.state?.token }
        }).then(r => r.status).catch(e => 'ERR:' + e.message);
    """)
    print("3) Browser session() with token:", session_ok)

finally:
    driver.quit()
