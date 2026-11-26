"""Trace fetch calls on /deals to see auth header."""
from __future__ import annotations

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

        driver.execute_script("""
        const origFetch = window.fetch.bind(window);
        window.fetch = function(url, init) {
          const headers = init && init.headers ? new Headers(init.headers) : new Headers();
          window.__fetchLogs = window.__fetchLogs || [];
          window.__fetchLogs.push({url: String(url), auth: headers.get('authorization') || null});
          return origFetch(url, { ...init, headers });
        };
        window.__lsBefore = JSON.parse(localStorage.getItem('realtor-auth') || '{}')?.state?.token;
        """)

        driver.get(f"{FRONTEND}/deals")
        wait.until(EC.presence_of_element_located((By.TAG_NAME, "table")))
        time.sleep(5)

        logs = driver.execute_script("return window.__fetchLogs || []")
        print("LS before /deals:", driver.execute_script("return window.__lsBefore"))
        print("FETCH LOGS:")
        for l in logs[:15]:
            print("  ", l["url"], "| auth:", l["auth"][:30] if l["auth"] else None)

        t = driver.execute_script("return JSON.parse(localStorage.getItem('realtor-auth') || '{}')?.state?.token")
        print("TOKEN on /deals:", t[:30] if t else None)
    finally:
        driver.quit()
    return 0


if __name__ == "__main__":
    sys.exit(main())
