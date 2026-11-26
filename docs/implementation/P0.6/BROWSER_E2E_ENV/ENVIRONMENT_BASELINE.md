# ENVIRONMENT_BASELINE.md

**Task:** P0.6-BROWSER-E2E-ENV-1 — Restore Browser E2E Verification Environment  
**Phase:** Phase A — Read-Only Environment Baseline  
**Repository:** `/home/xiag/real-estate-os`  
**Branch:** `master`  
**HEAD:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Date:** 2026-11-25  
**Dirty tree:** 408 entries (preserved)

---

## 1. Git Integrity

| Check | Result |
|-------|--------|
| `git rev-parse HEAD` | `faabf30fe6fead08088f83ba971ba4d154b3e109` |
| Expected HEAD match | **MATCH** |
| `git branch --show-current` | `master` |
| Modified entries | 133 |
| Untracked entries | 207 |
| Total dirty | 408 |

---

## 2. Runtime Inventory

| Component | Version | Source |
|-----------|---------|--------|
| OS | Linux online-port.ru 6.17.0-41-generic #41-Ubuntu | `uname -a` |
| Kernel | Linux 6.17.0-41-generic x86_64 | `/proc/version` |
| Node.js | v20.19.4 | `node --version` |
| npm | 9.2.0 | `npm --version` |
| Python | 3.13.7 | `python3 --version` |
| Selenium | Not installed in system python | `import selenium` failed |
| Selenium | Installed in `venv` python | Previously used for failed E2E |
| Firefox | 158.0 | `firefox --version` |
| geckodriver | 0.37.1 (2026-10-08) | `geckodriver --version` |
| Playwright | Not installed | `import playwright` failed |
| Chrome/Chromium | Not installed | `google-chrome` / `chromium-browser` not found |
| Vitest | ^5.1.1 | frontend/package.json |
| @playwright/test | ^1.51.1 | frontend/package-lock.json (transitive) |

**Memory:** 121Gi total, 107Gi available  
**Disk:** 469G total, 343G available

---

## 3. Environment Variables (relevant)

| Variable | Value |
|----------|-------|
| `HTTP_PROXY` | `http://127.0.0.1:10809` |
| `HTTPS_PROXY` | `http://127.0.0.1:10809` |
| `ALL_PROXY` | `socks5h://127.0.0.1:10808` |
| `no_proxy` / `NO_PROXY` | `localhost,127.0.0.1,::1,.ru,.su,.xn--p1ai,192.168.0.0/16,10.0.0.0/8,172.16.0.0/12` |

**Note:** `ALL_PROXY=socks5h://127.0.0.1:10808` may cause Firefox to route through a SOCKS proxy that doesn't exist, potentially hanging navigation. This is a prime suspect for the `d.get()` hang.

---

## 4. Service Health

| Endpoint | Status Code |
|----------|-------------|
| `http://127.0.0.1:8090/api/v1/auth/session` | 403 (expected — no token) |
| `http://127.0.0.1:3000/` | 200 |

Both services are healthy.

---

## 5. Existing E2E Configuration

| Item | Finding |
|------|---------|
| `pytest.ini` | `asyncio_mode = auto` |
| `pyproject.toml` | Does not exist |
| `frontend/package.json` | vitest ^5.1.1, NO playwright dependency |
| `frontend/package-lock.json` | @playwright/test ^1.51.1 (transitive, not installed) |
| `frontend/vitest.config.ts` | vitest config, no browser mode |
| `frontend/tests/` | vitest unit tests only (deals, auth, clients, properties, documents, integration, setup) |
| Browser E2E test files | None found in `frontend/tests/` |
| Previous E2E attempts | Used `venv/bin/python` + Selenium + headless Firefox |

**No existing browser E2E test infrastructure.** Previous attempts were standalone Python/Selenium scripts that hung on `d.get()`.

---

## 6. Previous Failure Evidence

Previous attempts to run Selenium headless Firefox:
- `webdriver.Firefox()` → session created successfully
- `d.get('http://127.0.0.1:3000/login')` → hangs (Timeout 124)
- `d.quit()` → never reached
- Firefox processes accumulated and had to be killed manually

**Suspected root cause:** `ALL_PROXY=socks5h://127.0.0.1:10808` causing Firefox to attempt SOCKS proxy routing for localhost navigation, hanging indefinitely.

---

**Report path:** `docs/implementation/P0.6/BROWSER_E2E_ENV/ENVIRONMENT_BASELINE.md`

**Next action:** Phase B — reproduce minimal browser failure and diagnose root cause.
