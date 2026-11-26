"""Detailed diagnostic: token persistence across reload with localStorage checks."""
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
    
    def get_state():
        return driver.execute_script("""
            const raw = localStorage.getItem('realtor-auth');
            if (!raw) return { hasRaw: false, token: null };
            try {
                const p = JSON.parse(raw);
                return { hasRaw: true, token: p?.state?.token ?? null, user: p?.state?.user ?? null, isAuthenticated: p?.state?.isAuthenticated ?? null };
            } catch(e) { return { hasRaw: true, token: null, error: String(e) }; }
        """)
    
    s1 = get_state()
    print("1) After login - URL:", driver.execute_script("return window.location.href"))
    print("   localStorage:", s1)

    # Reload
    driver.refresh()
    time.sleep(5)
    
    s2 = get_state()
    print("2) After reload - URL:", driver.execute_script("return window.location.href"))
    print("   localStorage:", s2)
    print("   BODY_HEAD:", driver.find_element(By.TAG_NAME, "body").text[:200].replace("\n", " | "))

finally:
    driver.quit()
