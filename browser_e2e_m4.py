"""Browser E2E M4 — inject real token directly, verify deal list/detail."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from selenium import webdriver
from selenium.webdriver.firefox.options import Options
from selenium.webdriver.firefox.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException, WebDriverException

FRONTEND = "http://127.0.0.1:3000"
TOKEN = Path("/tmp/real_token.txt").read_text().strip()


def main() -> int:
    opts = Options()
    opts.add_argument("-headless")
    driver = webdriver.Firefox(options=opts, service=Service("/snap/bin/geckodriver"))
    wait = WebDriverWait(driver, 15)
    failures = []
    try:
        # Inject real token directly, bypassing login redirect
        driver.get(f"{FRONTEND}/deals")
        driver.execute_script(
            "localStorage.setItem('realtor-auth', JSON.stringify({state:{token:%s,user:{id:'test-dev'}}}));"
            % json.dumps(TOKEN)
        )
        driver.refresh()
        wait.until(EC.presence_of_element_located((By.TAG_NAME, "table")))
        time.sleep(4)

        rows = driver.find_elements(By.TAG_NAME, "tr")
        deal_texts = [r.text for r in rows]
        found = any("D-M4-001" in t for t in deal_texts)
        print("ROWS:", len(rows))
        for r in rows[1:]:
            print("  ", r.text[:130])
        if not found:
            failures.append("D-M4-001 not found in deal list")

        if found:
            link = wait.until(
                EC.element_to_be_clickable((By.XPATH, "//a[contains(@href, '/deals/')]"))
            )
            deal_id = link.get_attribute("href").split("/")[-1]
            link.click()
            wait.until(EC.presence_of_element_located((By.TAG_NAME, "body")))
            body = driver.find_element(By.TAG_NAME, "body").text
            assert "D-M4-001" in body, "deal number not in detail"
            assert "INITIATION" in body, "stage not in detail"
            print(f"Deal detail OK: id={deal_id}")
            print("Deal number D-M4-001 and stage INITIATION verified")
    except (TimeoutException, WebDriverException, AssertionError) as exc:
        failures.append(str(exc))
    finally:
        driver.quit()

    print("\n=== RESULT ===")
    if failures:
        print("FAIL:")
        for f in failures:
            print("  -", f)
        return 1
    print("PASS — browser E2E all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
