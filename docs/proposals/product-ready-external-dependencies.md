# Product Ready — внешние зависимости и решения владельца

Дата: 2026-10-21. Документ фиксирует всё, что **нельзя закрыть кодом в этом
репозитории**: данные владельца, внешние провайдеры и ротация секретов.
Ничего из перечисленного не выполнено автоматически.

## 1. Organization / company mapping (read-only)

Отчёт: `docs/proposals/org-company-mapping-report.sql` (6 секций). Проверен на
disposable-кластере с фикстурами (1 passed).

Действия владельца:

1. Выполнить под read-only ролью:
   `psql -v ON_ERROR_STOP=1 -f docs/proposals/org-company-mapping-report.sql`
2. Прислать результат секций 2 (`organisations without a compliance profile`) и
   5 (`deals.organization_id IS NULL`).
3. Решить по каждой unmapped компании: связать с `compliance.organization_profiles`
   (Gate C: `organization_id = public.companies.id`) либо признать её
   нерабочей — promote для неё отказывает `ACCOUNTING_TENANT_UNMAPPED`.
4. Решение по `deals.organization_id IS NULL`: backfill, оставить как
   исторические, или архивировать.

Автоматическое создание профилей запрещено (Gate D).

## 2. OCR-провайдеры и smoke test

Поддерживаемые пути (по коду):

| Путь | Где | Состояние |
|---|---|---|
| OCRNode (HTTP, `OCR_NODE_URL`, по умолчанию `127.0.0.1:8001`) | `backend/api/routes/uploads.py` | основной путь upload/poll; проверен только stub-ом |
| PaddleOCR 2.9.1 (primary) + Tesseract 5 (fallback) | `backend/ai/ocr/__init__.py` | локальный движок для processing-пайплайна; в этом спринте не запускался |

Stub (`backend/tests/integration/ocr_stub.py`) эмулирует **только API** OCRNode:
submit `202 + job_id`, poll `completed` с `normalized_document`. Реальный движок
не проверялся, и в вердикте это не засчитывается.

Smoke test для владельца (в разрешённом тестовом окружении, не production):

1. Поднять OCRNode, `curl -s http://127.0.0.1:8001/health` → 200.
2. `POST /api/v1/jobs` с реальным ДКП (PDF, 1–2 страницы) → получить `job_id`.
3. `GET /jobs/{job_id}` до `status=completed`; зафиксировать
   `normalized_document.document_type`, `confidence.overall_confidence`,
   наличие `profile.sections.property.address`.
4. Прогнать тот же файл через `POST /api/v1/upload/document` на тестовом
   стенде и сравнить: `classification`, `confidence`, `pipeline_stage`,
   `profile` в `public.document_intake`.
5. Критерий приёмки: `document_type = contract`, `confidence ≥ 0.90`,
   непустой адрес объекта. Иначе promote вернёт `PROPERTY_UNRESOLVED`.

## 3. Контрактные пробелы, требующие решения

| Поле | Текущее значение | Проблема | Варианты |
|---|---|---|---|
| `public.document_intake.uploaded_by` | `'system'` | в `accounting.document_intake` нет колонки автора, поэтому при OCR-переходе автор теряется | (a) добавить `uploaded_by` в accounting-таблицу миграцией; (b) брать автора из аутентифицированной сессии в poll-запросе; (c) оставить `system` и документировать |
| `public.document_intake.storage_uri` | `''` | upload не сохраняет ссылку на объект; promote пишет `documents.file_path = /intake/{id}` | (a) сохранять `storage_uri` при upload; (b) перейти на канонический `storage_key`; (c) оставить legacy-путь |
| `page_count` | `0` | OCRNode может возвращать число страниц, приложение его не сохраняет | добавить в normalized_document и писать при poll |
| `public.document_intake.profile` | только из OCRNode | если провайдер не отдаёт профиль — promote отказывает `PROPERTY_UNRESOLVED` | (a) требовать профиль от провайдера (smoke test п.2); (b) ручной ввод адреса перед promote |

## 4. Ротация DB-credentials

Сейчас: `backend/config.py` читает `DATABASE_URL` / `DATABASE_SYNC_URL` из
окружения; `alembic.ini` DSN не содержит (только `ALEMBIC_DATABASE_URL`).
Literal-DSN встречаются в `backend/config.py` (placeholder), `backend/api/routes/auth.py`,
`backend/api/clients.py`, `backend/api/properties.py`, `backend/scripts/*` —
значения не выводились.

План (выполняет владелец секретов):

1. Сгенерировать новый пароль роли приложения.
2. Обновить секрет в месте хранения (`.env` / secret manager), не в git.
3. `systemctl show realtoros-api -p Environment` — убедиться, что сервис не
   держит старый пароль в unit-файле.
4. Перезапустить API, проверить `/health` и `/health/ready`, один read-only
   запрос через пул.
5. Почистить literal-DSN в перечисленных файлах в пользу `settings`.
6. Старый пароль считать скомпрометированным; **историю Git не переписывать**.

## 5. Что остаётся незакрытым после этого спринта

- реальный OCR-провайдер (только stub);
- mapping-результаты владельца;
- решения по `uploaded_by`, `storage_uri`, `page_count`;
- 88 legacy-failed / 15 collection errors в unit-наборе;
- ротация пароля БД.
