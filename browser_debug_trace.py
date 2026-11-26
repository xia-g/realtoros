"""Debug: trace token clearing and session() on /deals."""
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

FRONTEND = "http://127.0.0.1:3000"
TOKEN = Path("/tmp/real_token.txt").read_text().strip()


def main() -> int:
    opts = Options()
    opts.add_argument("-headless")
    driver = webdriver.Firefox(options=opts, service=Service("/snap/bin/geckodriver"))
    wait = WebDriverWait(driver, 15)
    try:
        driver.get(f"{FRONTEND}/deals")
        driver.execute_script(
            "localStorage.setItem('realtor-auth', JSON.stringify({state:{token:%s,user:{id:'test-dev'}}}));"
            % json.dumps(TOKEN)
        )
        driver.execute_script("""
        const orig=localStorage.setItem.bind(localStorage);
        localStorage.setItem=function(k,v){ if(k==='realtor-auth'){ console.log('LS_SET '+String(v).slice(0,20)); } orig(k,v); };
        const oR=localStorage.removeItem.bind(localStorage);
        localStorage.removeItem=function(k){ if(k==='realtor-auth'){ console.log('LS_REMOVE'); } oR(k); };
        const of=window.fetch.bind(window);
        window.fetch=function(u,i){ const h=i&&i.headers?new Headers(i.headers):new Headers(); window.__lastFetch={url:String(u),auth:h.get('authorization')||null}; return of(u,i); };
        """)
        driver.refresh()
        wait.until(EC.presence_of_element_located((By.TAG_NAME, "table")))
        time.sleep(3)

        t = driver.execute_script("return JSON.parse(localStorage.getItem('realtor-auth') || '{}')?.state?.token")
        print("TOKEN on /deals:", t[:30] if t else None)
        lf = driver.execute_script("return window.__lastFetch || {}")
        print("LAST FETCH:", lf.get("url"), "| auth:", lf.get("auth"))
    finally:
        driver.quit()
    return 0


if __name__ == "__main__":
    sys.exit(main())
