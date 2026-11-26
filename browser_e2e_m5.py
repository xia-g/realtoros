"""Browser E2E M5 — Document list / upload form / detail with injected token.

Known pre-existing blocker (documented in M4_FINAL_ACCEPTANCE_REPORT.md §5.3):
the frontend AuthProvider calls ``session()`` without the Bearer token on
navigation, receives 403, and logs the user out. This script injects a real
token directly and reports what the browser actually shows — it does NOT
mask a logout redirect as success.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from selenium import webdriver
from selenium.common.exceptions import TimeoutException, WebDriverException
from selenium.webdriver.common.by import By
from selenium.webdriver.firefox.options import Options
from selenium.webdriver.firefox.service import Service
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

FRONTEND = "http://127.0.0.1:3000"
TOKEN = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/opencode/m5_token.txt").read_text().strip()
DOC_ID = Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/opencode/m5_doc_id.txt").read_text().strip()


def main() -> int:
    opts = Options()
    opts.add_argument("-headless")
    driver = webdriver.Firefox(options=opts, service=Service("/snap/bin/geckodriver"))
    wait = WebDriverWait(driver, 20)
    results: list[tuple[str, bool, str]] = []

    def record(name: str, ok: bool, detail: str = "") -> None:
        results.append((name, ok, detail))
        print(("PASS " if ok else "FAIL ") + name + (f" — {detail}" if detail else ""))

    try:
        driver.get(f"{FRONTEND}/documents")
        driver.execute_script(
            "localStorage.setItem('realtor-auth', JSON.stringify({state:{token:%s,user:{id:'test-dev'}}}));"
            % json.dumps(TOKEN)
        )
        driver.refresh()
        time.sleep(5)

        body = driver.find_element(By.TAG_NAME, "body").text
        token_after = driver.execute_script(
            "return JSON.parse(localStorage.getItem('realtor-auth') || '{}')?.state?.token || null"
        )
        print("URL:", driver.current_url)
        print("TOKEN_PRESENT_AFTER_LOAD:", bool(token_after))
        print("BODY_HEAD:", body[:300].replace("\n", " | "))

        if not token_after:
            record(
                "auth session persists on /documents",
                False,
                "pre-existing AuthProvider session() bug cleared the token (M4 report §5.3)",
            )
        else:
            record("auth session persists on /documents", True)

        # NOTE: the sidebar contains the word "Документы" on every page, so
        # the list page is identified by its upload CTA instead.
        record(
            "/documents renders the list page CTA",
            "Загрузить документ" in body,
            "" if "Загрузить документ" in body else "list CTA not found",
        )
        record(
            "/documents shows the uploaded document or empty state",
            "Live API upload" in body or "Документов пока нет" in body,
        )

        # Upload page
        driver.get(f"{FRONTEND}/documents/upload")
        time.sleep(4)
        upload_body = driver.find_element(By.TAG_NAME, "body").text
        print("UPLOAD_URL:", driver.current_url)
        record(
            "/documents/upload renders the upload form",
            "Загрузка документа" in upload_body and "Выберите файл" not in upload_body,
        )

        # Detail page
        driver.get(f"{FRONTEND}/documents/{DOC_ID}")
        time.sleep(5)
        detail_body = driver.find_element(By.TAG_NAME, "body").text
        print("DETAIL_URL:", driver.current_url)
        print("DETAIL_BODY_HEAD:", detail_body[:400].replace("\n", " | "))
        record(
            "/documents/{id} renders canonical metadata",
            "Live API upload" in detail_body or "UPLOADED" in detail_body,
        )
        record(
            "detail shows the linked deal (promotion visible)",
            "fc0d30e2" in detail_body or "Сделка" in detail_body,
        )
        token_detail = driver.execute_script(
            "return JSON.parse(localStorage.getItem('realtor-auth') || '{}')?.state?.token || null"
        )
        record("auth session persists on detail navigation", bool(token_detail))
    except (TimeoutException, WebDriverException, AssertionError) as exc:
        record("browser E2E completed without exceptions", False, str(exc)[:200])
    finally:
        driver.quit()

    failed = [r for r in results if not r[1]]
    print(f"\nSUMMARY: {len(results) - len(failed)}/{len(results)} checks passed")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
