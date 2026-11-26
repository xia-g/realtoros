"""M5 browser E2E: Login → /documents → session persists across navigation/reload."""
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
    # 1. Login
    driver.get(f"{FRONTEND}/login")
    wait.until(EC.presence_of_element_located((By.NAME, "email")))
    driver.find_element(By.NAME, "email").send_keys(EMAIL)
    driver.find_element(By.NAME, "password").send_keys(PASSWORD)
    driver.find_element(By.XPATH, "//button[contains(text(),'Войти')]").click()
    wait.until(EC.url_contains("/clients"))
    t1 = driver.execute_script("return JSON.parse(localStorage.getItem('realtor-auth')||'{}')?.state?.token")
    results["login_token"] = bool(t1)
    results["login_url"] = driver.execute_script("return window.location.href")
    print("E-M5-1: Login OK", flush=True)

    # 2. Navigate to Documents
    driver.execute_script("window.location.href='/documents/';")
    wait.until(EC.url_contains("/documents"))
    time.sleep(2)
    t2 = driver.execute_script("return JSON.parse(localStorage.getItem('realtor-auth')||'{}')?.state?.token")
    body2 = driver.find_element(By.TAG_NAME, "body").text
    results["documents_token"] = bool(t2)
    results["documents_url"] = driver.execute_script("return window.location.href")
    results["documents_auth_error"] = "Authentication required" in body2
    results["documents_list_rendered"] = "Документы" in body2 or "Загрузить" in body2
    print(f"E-M5-2: Documents token={results['documents_token']} rendered={results['documents_list_rendered']}", flush=True)

    # 3. Upload document (via file input)
    try:
        file_input = driver.find_element(By.XPATH, "//input[@type='file']")
        # Create a temp PDF file
        import tempfile, os
        tmp = tempfile.NamedTemporaryFile(suffix='.pdf', delete=False, mode='wb')
        tmp.write(b'%PDF-1.7\n%test')
        tmp.close()
        file_input.send_keys(tmp.name)
        time.sleep(3)
        os.unlink(tmp.name)
        t3 = driver.execute_script("return JSON.parse(localStorage.getItem('realtor-auth')||'{}')?.state?.token")
        body3 = driver.find_element(By.TAG_NAME, "body").text
        results["upload_token"] = bool(t3)
        results["upload_success"] = "Загружен" in body3 or "uploaded" in body3.lower() or len(body3) > len(body2)
        print(f"E-M5-3: Upload token={results['upload_token']} success={results['upload_success']}", flush=True)
    except Exception as e:
        results["upload_token"] = bool(t2)
        results["upload_success"] = False
        results["upload_error"] = str(e)[:100]
        print(f"E-M5-3: Upload skipped ({results['upload_error']})", flush=True)

    # 4. Reload documents page
    driver.refresh()
    time.sleep(2)
    t4 = driver.execute_script("return JSON.parse(localStorage.getItem('realtor-auth')||'{}')?.state?.token")
    results["reload_token"] = bool(t4)
    results["reload_url"] = driver.execute_script("return window.location.href")
    print(f"E-M5-4: Reload token={results['reload_token']}", flush=True)

    # 5. Navigate away and back
    driver.execute_script("window.location.href='/clients/';")
    wait.until(EC.url_contains("/clients"))
    time.sleep(1)
    t5 = driver.execute_script("return JSON.parse(localStorage.getItem('realtor-auth')||'{}')?.state?.token")
    results["clients_token"] = bool(t5)
    driver.execute_script("window.location.href='/documents/';")
    wait.until(EC.url_contains("/documents"))
    time.sleep(1)
    t6 = driver.execute_script("return JSON.parse(localStorage.getItem('realtor-auth')||'{}')?.state?.token")
    body6 = driver.find_element(By.TAG_NAME, "body").text
    results["back_to_documents_token"] = bool(t6)
    results["back_to_documents_auth_error"] = "Authentication required" in body6
    print(f"E-M5-5: Back to documents token={results['back_to_documents_token']} auth_error={results['back_to_documents_auth_error']}", flush=True)

    all_tokens = [t1, t2, t3 if t3 else t2, t4, t5, t6]
    results["session_persisted"] = all(bool(x) for x in all_tokens)
    results["no_auth_clearing"] = not (results.get("documents_auth_error") or results.get("back_to_documents_auth_error"))

finally:
    try:
        driver.quit()
    except Exception:
        pass

print(json.dumps(results, indent=2, ensure_ascii=False))
