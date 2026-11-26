"""Diagnostic: check zustand persist rehydration timing on reload."""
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
    t1 = driver.execute_script("return JSON.parse(localStorage.getItem('realtor-auth')||'{}')?.state?.token")
    print("1) After login - URL:", driver.execute_script("return window.location.href"))
    print("   localStorage token:", (t1[:24] + "...") if t1 else None)

    # Check store.token immediately and after delays on a fresh navigation to /clients/
    driver.execute_script("window.location.href='/clients/';")
    wait.until(EC.url_contains("/clients"))
    time.sleep(1)
    checks = driver.execute_script("""
        const raw = localStorage.getItem('realtor-auth');
        const parsed = raw ? JSON.parse(raw) : null;
        return {
          localStorageHasToken: !!parsed?.state?.token,
          localStorageTokenPreview: parsed?.state?.token ? parsed.state.token.slice(0,24) : null,
          timestamp: Date.now()
        };
    """)
    print("2) On /clients/ - localStorage:", checks)

    # Reload /clients/
    driver.refresh()
    time.sleep(3)
    s = driver.execute_script("""
        const raw = localStorage.getItem('realtor-auth');
        const parsed = raw ? JSON.parse(raw) : null;
        return { localStorageHasToken: !!parsed?.state?.token, url: window.location.href };
    """)
    print("3) After reload of /clients/ -", s)

finally:
    driver.quit()
