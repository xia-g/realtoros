"""Diagnostic: instrument localStorage after page load to catch token clearing."""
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
    
    # Instrument AFTER page load
    driver.execute_script("""
    window.__storageEvents = [];
    const origRemove = localStorage.removeItem.bind(localStorage);
    const origSet = localStorage.setItem.bind(localStorage);
    localStorage.removeItem = function(key) {
        window.__storageEvents.push({action: 'removeItem', key, time: Date.now(), stack: new Error().stack});
        return origRemove(key);
    };
    localStorage.setItem = function(key, val) {
        if (key === 'realtor-auth') {
            window.__storageEvents.push({action: 'setItem', key, valPreview: val ? val.slice(0,60) : null, time: Date.now()});
        }
        return origSet(key, val);
    };
    """)
    
    driver.find_element(By.NAME, "email").send_keys(EMAIL)
    driver.find_element(By.NAME, "password").send_keys(PASSWORD)
    driver.find_element(By.XPATH, "//button[contains(text(),'Войти')]").click()
    wait.until(EC.url_contains("/clients"))
    t1 = driver.execute_script("return JSON.parse(localStorage.getItem('realtor-auth')||'{}')?.state?.token")
    print("1) After login - URL:", driver.execute_script("return window.location.href"))
    print("   TOKEN:", (t1[:24] + "...") if t1 else None)
    events1 = driver.execute_script("return window.__storageEvents")
    removes1 = [e for e in events1 if e.get('action')=='removeItem' and e.get('key')=='realtor-auth']
    print("   realtor-auth REMOVE events after login:", len(removes1))

    # Navigate to /clients/
    driver.execute_script("window.location.href='/clients/';")
    wait.until(EC.url_contains("/clients"))
    time.sleep(2)
    t2 = driver.execute_script("return JSON.parse(localStorage.getItem('realtor-auth')||'{}')?.state?.token")
    print("2) After nav to /clients/ - TOKEN:", (t2[:24] + "...") if t2 else None)
    events2 = driver.execute_script("return window.__storageEvents")
    removes2 = [e for e in events2 if e.get('action')=='removeItem' and e.get('key')=='realtor-auth']
    print("   realtor-auth REMOVE events total:", len(removes2))
    for r in removes2[-3:]:
        print("   REMOVE stack:")
        for line in (r.get('stack','').split('\n')[1:5]):
            print("      ", line.strip()[:120])

finally:
    driver.quit()
