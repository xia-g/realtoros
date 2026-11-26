"""Diagnostic: capture browser console errors during reload to find what clears token."""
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
try:
    driver.get(f"{FRONTEND}/login")
    wait.until(EC.presence_of_element_located((By.NAME, "email")))
    driver.find_element(By.NAME, "email").send_keys(EMAIL)
    driver.find_element(By.NAME, "password").send_keys(PASSWORD)
    driver.find_element(By.XPATH, "//button[contains(text(),'Войти')]").click()
    wait.until(EC.url_contains("/clients"))
    
    print("1) After login - URL:", driver.execute_script("return window.location.href"))
    s1 = driver.execute_script("return JSON.parse(localStorage.getItem('realtor-auth')||'{}')?.state?.token")
    print("   TOKEN:", (s1[:24] + "...") if s1 else None)

    # Reload
    driver.refresh()
    time.sleep(5)
    
    print("2) After reload - URL:", driver.execute_script("return window.location.href"))
    s2 = driver.execute_script("return JSON.parse(localStorage.getItem('realtor-auth')||'{}')?.state?.token")
    print("   TOKEN:", (s2[:24] + "...") if s2 else None)
    body = driver.find_element(By.TAG_NAME, "body").text
    print("   BODY_HEAD:", body[:200].replace("\n", " | "))
    
    # Check console errors
    logs = driver.get_log("browser")
    auth_errors = [l for l in logs if any(k in l.get('message','').lower() for k in ['session','auth','403','401','fetch'])]
    print("   BROWSER CONSOLE ERRORS (auth/fetch related):")
    for l in auth_errors[-15:]:
        print("   ", l.get('level',''), l.get('message','')[:180])

finally:
    driver.quit()
