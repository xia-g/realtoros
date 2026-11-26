# BROWSER_FAILURE_ROOT_CAUSE.md

**Task:** P0.6-BROWSER-E2E-ENV-1 — Restore Browser E2E Verification Environment  
**Phase:** Phase B — Root-Cause Diagnosis  
**Repository:** `/home/xiag/real-estate-os`  
**Branch:** `master`  
**HEAD:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Date:** 2026-11-25  
**Verdict:** ROOT CAUSE IDENTIFIED

---

## 1. Reproduction

**Minimal test:** Start headless Firefox, navigate to `http://127.0.0.1:3000/`, read `document.readyState`, quit.

**With proxy env vars set** (default shell environment):
- `webdriver.Firefox()` → session created successfully
- `d.get('http://127.0.0.1:3000/')` → **hangs** (Timeout 124)
- `d.quit()` → never reached
- Firefox processes accumulate

**With proxy env vars unset** (`http_proxy`, `https_proxy`, `all_proxy`, `no_proxy`):
- `webdriver.Firefox()` → session created successfully
- `d.get('http://127.0.0.1:3000/')` → **loads instantly** (`document.readyState` = complete)
- `d.quit()` → clean exit

## 2. Root Cause

**Environment variable `ALL_PROXY=socks5h://127.0.0.1:10808`** (and related `http_proxy`/`https_proxy` vars) is set in the shell environment.

Firefox honors `ALL_PROXY`/`all_proxy` and routes all TCP connections through the SOCKS5 proxy at `127.0.0.1:10808`. No SOCKS5 proxy is listening on that port, so every connection attempt hangs indefinitely. Since `http://127.0.0.1:3000/` is a TCP connection, Firefox's navigation blocks forever waiting for the proxy.

This explains:
- `d.get()` hanging while `webdriver.Firefox()` succeeds (WebDriver setup doesn't navigate)
- Timeout 124 on every navigation attempt
- Firefox processes accumulating (never reach `d.quit()`)

## 3. Evidence

| Test | Proxy env | Result |
|------|-----------|--------|
| `d.get('http://127.0.0.1:3000/')` | Set (`ALL_PROXY=socks5h://127.0.0.1:10808`) | Hang → Timeout 124 |
| `d.get('http://127.0.0.1:3000/')` | Unset | Load instantly, `document.readyState` = complete |

**Current shell proxy environment:**
```
HTTP_PROXY=http://127.0.0.1:10809
HTTPS_PROXY=http://127.0.0.1:10809
ALL_PROXY=socks5h://127.0.0.1:10808
no_proxy=localhost,127.0.0.1,::1,...
```

Even though `no_proxy` includes `localhost` and `127.0.0.1`, Firefox does not reliably honor `no_proxy` for `ALL_PROXY` in headless mode via Selenium.

---

**Report path:** `docs/implementation/P0.6/BROWSER_E2E_ENV/BROWSER_FAILURE_ROOT_CAUSE.md`

**Next action:** Phase C — minimal infrastructure repair (unset proxy env vars for browser test invocation).
