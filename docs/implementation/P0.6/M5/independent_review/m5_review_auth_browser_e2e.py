"""M4 + M5 targeted browser E2E re-acceptance."""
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
results = {}
try:
    # ---------- LOGIN ----------
    driver.get(f"{FRONTEND}/login")
    wait.until(EC.presence_of_element_located((By.NAME, "email")))
    driver.find_element(By.NAME, "email").send_keys(EMAIL)
    driver.find_element(By.NAME, "password").send_keys(PASSWORD)
    driver.find_element(By.XPATH, "//button[contains(text(),'Войти')]").click()
    wait.until(EC.url_contains("/clients"))
    t1 = driver.execute_script("return JSON.parse(localStorage.getItem('realtor-auth')||'{}')?.state?.token")
    results["login_ok"] = bool(t1)
    results["login_url"] = driver.execute_script("return window.location.href")
    print("1) LOGIN ok:", results["login_ok"], "| URL:", results["login_url"])

    # ---------- M4: /deals ----------
    driver.execute_script("window.location.href='/deals/';")
    wait.until(EC.url_contains("/deals"))
    time.sleep(2)
    t2 = driver.execute_script("return JSON.parse(localStorage.getItem('realtor-auth')||'{}')?.state?.token")
    body2 = driver.find_element(By.TAG_NAME, "body").text
    results["deals_token_present"] = bool(t2)
    results["deals_url"] = driver.execute_script("return window.location.href")
    results["deals_auth_error"] = "Authentication required" in body2
    results["deals_page_loaded"] = "Сделки" in body2 or "deals" in body2.lower()
    print("2) DEALS token:", results["deals_token_present"], "| auth_error:", results["deals_auth_error"], "| page:", results["deals_page_loaded"])

    # ---------- M5: /documents ----------
    driver.execute_script("window.location.href='/documents/';")
    wait.until(EC.url_contains("/documents"))
    time.sleep(2)
    t3 = driver.execute_script("return JSON.parse(localStorage.getItem('realtor-auth')||'{}')?.state?.token")
    body3 = driver.find_element(By.TAG_NAME, "body").text
    results["documents_token_present"] = bool(t3)
    results["documents_url"] = driver.execute_script("return window.location.href")
    results["documents_auth_error"] = "Authentication required" in body3
    results["documents_page_loaded"] = "Документы" in body3 or "Загрузить" in body3
    print("3) DOCUMENTS token:", results["documents_token_present"], "| auth_error:", results["documents_auth_error"], "| page:", results["documents_page_loaded"])

    # ---------- refresh persistence ----------
    driver.refresh()
    time.sleep(2)
    t4 = driver.execute_script("return JSON.parse(localStorage.getItem('realtor-auth')||'{}')?.state?.token")
    results["after_refresh_token_present"] = bool(t4)
    results["after_refresh_url"] = driver.execute_script("return window.location.href")
    print("4) AFTER REFRESH token:", results["after_refresh_token_present"], "| URL:", results["after_refresh_url"])

    # ---------- navigation back to /clients ----------
    driver.execute_script("window.location.href='/clients/';")
    wait.until(EC.url_contains("/clients"))
    time.sleep(1)
    t5 = driver.execute_script("return JSON.parse(localStorage.getItem('realtor-auth')||'{}')?.state?.token")
    results["after_nav_clients_token_present"] = bool(t5)
    print("5) BACK TO CLIENTS token:", results["after_nav_clients_token_present"])

    results["token_persisted_across_nav"] = all(
        bool(x) for x in (t1, t2, t3, t4, t5)
    )
    results["no_auth_clearing"] = not (
        results["deals_auth_error"] or results["documents_auth_error"]
    )

finally:
    driver.quit()

print(json.dumps(results, indent=2, ensure_ascii=False))
