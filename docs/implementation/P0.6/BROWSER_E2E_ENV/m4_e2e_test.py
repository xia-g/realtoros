"""M4 browser E2E: Login → /deals → Deal detail → Reload → Session persists → Navigate."""
from selenium import webdriver
from selenium.webdriver.firefox.options import Options
from selenium.webdriver.firefox.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
import time, json

FRONTEND = "http://127.0.0.1:3000"
EMAIL = "test@example.com"
PASSWORD = "password123"

opts = Options(); opts.add_argument("-headless")
driver = webdriver.Firefox(options=opts, service=Service("/snap/bin/geckodriver"))
wait = WebDriverWait(driver, 15)
results = {}
try:
    # 1. Open frontend
    driver.get(f"{FRONTEND}/login")
    wait.until(EC.presence_of_element_located((By.NAME, "email")))
    print("E-M4-1: Login page loaded", flush=True)

    # 2. Authenticate
    driver.find_element(By.NAME, "email").send_keys(EMAIL)
    driver.find_element(By.NAME, "password").send_keys(PASSWORD)
    driver.find_element(By.XPATH, "//button[contains(text(),'Войти')]").click()
    wait.until(EC.url_contains("/clients"))
    t1 = driver.execute_script("return JSON.parse(localStorage.getItem('realtor-auth')||'{}')?.state?.token")
    results["login_token"] = bool(t1)
    results["login_url"] = driver.execute_script("return window.location.href")
    print(f"E-M4-2: Login token present: {results['login_token']}", flush=True)

    # 3. Navigate to Deals
    driver.execute_script("window.location.href='/deals/';")
    wait.until(EC.url_contains("/deals"))
    time.sleep(2)
    t2 = driver.execute_script("return JSON.parse(localStorage.getItem('realtor-auth')||'{}')?.state?.token")
    body2 = driver.find_element(By.TAG_NAME, "body").text
    results["deals_token"] = bool(t2)
    results["deals_url"] = driver.execute_script("return window.location.href")
    results["deals_auth_error"] = "Authentication required" in body2
    results["deals_list_rendered"] = "Сделки" in body2 or "deals" in body2.lower()
    print(f"E-M4-3: Deals token={results['deals_token']} auth_error={results['deals_auth_error']} rendered={results['deals_list_rendered']}", flush=True)

    # 4. Open a deal detail (if any deal cards present)
    deal_links = driver.find_elements(By.XPATH, "//a[contains(@href,'/deals/') and not(contains(@href,'/deals/$'))]")
    if deal_links:
        deal_links[0].click()
        wait.until(EC.url_contains("/deals/"))
        time.sleep(1)
        t3 = driver.execute_script("return JSON.parse(localStorage.getItem('realtor-auth')||'{}')?.state?.token")
        body3 = driver.find_element(By.TAG_NAME, "body").text
        results["detail_token"] = bool(t3)
        results["detail_url"] = driver.execute_script("return window.location.href")
        results["detail_auth_error"] = "Authentication required" in body3
        results["detail_rendered"] = len(body3) > 100
        print(f"E-M4-4: Detail token={results['detail_token']} auth_error={results['detail_auth_error']} rendered={results['detail_rendered']}", flush=True)
    else:
        results["detail_rendered"] = False
        results["detail_token"] = bool(t2)
        print("E-M4-4: No deal links available (empty deal list)", flush=True)

    # 5. Reload detail page
    driver.refresh()
    time.sleep(2)
    t4 = driver.execute_script("return JSON.parse(localStorage.getItem('realtor-auth')||'{}')?.state?.token")
    results["reload_token"] = bool(t4)
    results["reload_url"] = driver.execute_script("return window.location.href")
    print(f"E-M4-5: Reload token={results['reload_token']} url={results['reload_url']}", flush=True)

    # 6. Navigate to Clients and back to Deals
    driver.execute_script("window.location.href='/clients/';")
    wait.until(EC.url_contains("/clients"))
    time.sleep(1)
    t5 = driver.execute_script("return JSON.parse(localStorage.getItem('realtor-auth')||'{}')?.state?.token")
    results["clients_token"] = bool(t5)
    print(f"E-M4-6: Clients token={results['clients_token']}", flush=True)

    driver.execute_script("window.location.href='/deals/';")
    wait.until(EC.url_contains("/deals"))
    time.sleep(1)
    t6 = driver.execute_script("return JSON.parse(localStorage.getItem('realtor-auth')||'{}')?.state?.token")
    body6 = driver.find_element(By.TAG_NAME, "body").text
    results["back_to_deals_token"] = bool(t6)
    results["back_to_deals_auth_error"] = "Authentication required" in body6
    print(f"E-M4-7: Back to deals token={results['back_to_deals_token']} auth_error={results['back_to_deals_auth_error']}", flush=True)

    results["session_persisted"] = all(bool(x) for x in (t1, t2, t3 if t3 else t2, t4, t5, t6))
    results["no_auth_clearing"] = not (results.get("deals_auth_error") or results.get("detail_auth_error") or results.get("back_to_deals_auth_error"))

finally:
    try:
        driver.quit()
    except Exception:
        pass

print(json.dumps(results, indent=2, ensure_ascii=False))
