"""Independent repro of AuthProvider token-clearing on navigation (review only)."""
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
    print("TOKEN at /clients:", (t1[:24] + "...") if t1 else None)

    # navigate to /documents (the M5 route)
    driver.execute_script("window.location.href='/documents/';")
    wait.until(EC.presence_of_element_located((By.TAG_NAME, "body")))
    time.sleep(4)
    t2 = driver.execute_script("return JSON.parse(localStorage.getItem('realtor-auth')||'{}')?.state?.token")
    print("TOKEN at /documents:", (t2[:24] + "...") if t2 else None)
    body = driver.find_element(By.TAG_NAME, "body").text
    print("BODY_HEAD:", body[:220].replace("\n", " | "))
    print("HAS_AUTH_ERROR:", "Authentication required" in body)
    print("VERDICT_TOKEN_CLEARED:", (t1 is not None and t2 is None))
finally:
    driver.quit()
