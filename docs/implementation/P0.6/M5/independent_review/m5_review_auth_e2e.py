"""End-to-end: verify token persists on navigation after Bearer fix + rebuild."""
from __future__ import annotations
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

opts = Options(); opts.add_argument("-headless")
driver = webdriver.Firefox(options=opts, service=Service("/snap/bin/geckodriver"))
wait = WebDriverWait(driver, 20)
results = {}
try:
    driver.get(f"{FRONTEND}/login")
    wait.until(EC.presence_of_element_located((By.NAME, "email")))
    driver.find_element(By.NAME, "email").send_keys(EMAIL)
    driver.find_element(By.NAME, "password").send_keys(PASSWORD)
    driver.find_element(By.XPATH, "//button[contains(text(),'Войти')]").click()
    wait.until(EC.url_contains("/clients"))
    t1 = driver.execute_script("return JSON.parse(localStorage.getItem('realtor-auth')||'{}')?.state?.token")
    results['login_token'] = (t1[:24] + "...") if t1 else None
    results['login_url'] = driver.execute_script("return window.location.href")

    # Navigate to /documents/
    driver.execute_script("window.location.href='/documents/';")
    wait.until(EC.url_contains("/documents"))
    time.sleep(2)
    t2 = driver.execute_script("return JSON.parse(localStorage.getItem('realtor-auth')||'{}')?.state?.token")
    results['documents_token'] = (t2[:24] + "...") if t2 else None
    results['documents_url'] = driver.execute_script("return window.location.href")
    body = driver.find_element(By.TAG_NAME, "body").text
    results['documents_body'] = body[:150].replace("\n", " | ")
    results['documents_auth_error'] = "Authentication required" in body

finally:
    driver.quit()

import json
print(json.dumps(results, indent=2, ensure_ascii=False))
