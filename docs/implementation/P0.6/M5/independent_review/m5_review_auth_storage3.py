"""Diagnostic: capture setItem/removeItem events for realtor-auth during navigation."""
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
    
    driver.execute_script("""
    window.__storageEvents = [];
    const origSet = localStorage.setItem.bind(localStorage);
    const origRemove = localStorage.removeItem.bind(localStorage);
    localStorage.setItem = function(key, val) {
        if (key === 'realtor-auth') {
            window.__storageEvents.push({action: 'setItem', key, valPreview: val ? val.slice(0,100) : 'NULL', time: Date.now()});
        }
        return origSet(key, val);
    };
    localStorage.removeItem = function(key) {
        window.__storageEvents.push({action: 'removeItem', key, time: Date.now()});
        return origRemove(key);
    };
    """)
    
    driver.find_element(By.NAME, "email").send_keys(EMAIL)
    driver.find_element(By.NAME, "password").send_keys(PASSWORD)
    driver.find_element(By.XPATH, "//button[contains(text(),'Войти')]").click()
    wait.until(EC.url_contains("/clients"))
    t1 = driver.execute_script("return JSON.parse(localStorage.getItem('realtor-auth')||'{}')?.state?.token")
    print("1) After login - URL:", driver.execute_script("return window.location.href"))
    print("   TOKEN:", (t1[:24] + "...") if t1 else None)
    events1 = driver.execute_script("return window.__storageEvents || []")
    sets1_count = sum(1 for e in events1 if e.get('action')=='setItem')
    print("   SET events after login:", sets1_count)
    for e in events1:
        if e.get('action')=='setItem':
            print("   SET:", e.get('valPreview','')[:70])

    # Navigate to /clients/
    driver.execute_script("window.location.href='/clients/';")
    wait.until(EC.url_contains("/clients"))
    time.sleep(2)
    t2 = driver.execute_script("return JSON.parse(localStorage.getItem('realtor-auth')||'{}')?.state?.token")
    print("2) After nav to /clients/ - TOKEN:", (t2[:24] + "...") if t2 else None)
    events2 = driver.execute_script("return window.__storageEvents || []")
    new_events = events2[len(events1):]
    print("   NEW events during nav:", len(new_events))
    for e in new_events:
        print("   ", e.get('action'), e.get('key'), '| val:', str(e.get('valPreview',''))[:60])

finally:
    driver.quit()
