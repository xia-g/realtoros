---
title: P0-C3 — 60-minute access token, session expiry without form loss (superseded)
status: SUPERSEDED by the 2026-12-12 session TTL decision (8h via security.session_ttl_hours)
date: 2026-12-02
last_verified: 2026-12-03
owner_decision: W-3
---

# P0-C3 — TTL 60 минут и корректное истечение сессии

## Что изменено

| Файл | Изменение |
|---|---|
| `backend/config.py` | `ACCESS_TOKEN_EXPIRE_MINUTES: int = 60` (было 1440) |
| `backend/api/routes/auth.py` | в ответе login добавлен `iat`; `exp = iat + TTL` |
| `.env.example`, `DEPLOY_MIGRATE.md`, `docs/architecture/backend_bootstrap.md`, `.hermes/backend-context.md`, `PRODUCT_SPECIFICATION.md`, `docs/architecture/P0.6/G_FRONTEND_ARCHITECTURE.md` | 1440 / «24h» → 60 минут (синхронно с кодом) |
| `frontend/lib/form-draft.ts` | снимок незасохранённых полей в `sessionStorage` по пути экрана, `safeReturnTo()` |
| `frontend/lib/api-client.ts` | 401 → снимок формы → событие `auth:expired` (было уже подготовлено) |
| `frontend/providers/auth-provider.tsx` | на `auth:expired`: сброс сессии, `router.replace('/login?expired=1&returnTo=…')`; после возврата — восстановление снимка |
| `frontend/app/login/page.tsx` | плашка «Сессия истекла…», возврат на `returnTo` после входа |
| `tests/integration/f2/test_login_tenant_mint.py` | контракт `exp - iat == 60 мин`; декодирование `provolatile` из bytes |
| `frontend/tests/form-draft.test.ts`, `frontend/tests/session-expiry.test.tsx` | новые тесты снимка, восстановления, `safeReturnTo` и редиректа |

## Проверки

- `pytest backend/tests/unit` → 3120 passed, 11 skipped.
- `pytest tests/integration/f2` → 33 passed (включая новый TTL-контракт).
- `npx tsc --noEmit` → без ошибок; `npm run build` → успешно.
- `npx vitest run tests/form-draft.test.ts tests/session-expiry.test.tsx tests/auth-flow.test.tsx` → 20 passed.
- Браузер, 390×844: `/login?expired=1&returnTo=%2Fclients` показывает плашку, полей 2, ошибок страницы нет.

## Повторный прогон проверок (2026-12-03)

| Проверка | Команда | Результат |
|---|---|---|
| TTL-контракт токена | `pytest tests/integration/f2/test_login_tenant_mint.py` | 3 passed, 1 skipped |
| SLA-ридер, фильтр неактивного tenant (P0-C2/W-2) | `pytest backend/tests/integration/test_sla_scan_reader_*.py` | 6 passed |

- TTL: `backend/config.py` — `ACCESS_TOKEN_EXPIRE_MINUTES = 60`; `backend/api/routes/auth.py` кладёт `iat` и считает `exp = iat + TTL`. Изменений в код не потребовалось.
- Тест ридера теперь ходит под production-ролью `<runtime>_rls` (из `DATABASE_URL`), а не под ad-hoc ролью: политика `tenants_self_select` выдана только этой роли, поэтому прежняя ad-hoc роль видела 0 строк в `public.tenants` и тест ничего не проверял. Фикстура также отдаёт `tenant_inactive`.

## Rollback

1. `backend/config.py` вернуть `ACCESS_TOKEN_EXPIRE_MINUTES = 1440` (или задать переменную окружения на деплое — код читает её значением по умолчанию).
2. Убрать `iat` из payload в `backend/api/routes/auth.py`; тест TTL в `test_login_tenant_mint.py` снять вместе с ним.
3. Frontend: `git checkout -- frontend/providers/auth-provider.tsx frontend/app/login/page.tsx` и удалить `frontend/lib/form-draft.ts`, тесты `form-draft`/`session-expiry`; `api-client.ts` вернуть без импорта обработчика.
4. Скриптов и миграций нет — БД не затрагивается.

## Не сделано

- Миграции 090–092 и 094 к dev-БД не применялись (отдельный work order).
- Коммита и push нет.
