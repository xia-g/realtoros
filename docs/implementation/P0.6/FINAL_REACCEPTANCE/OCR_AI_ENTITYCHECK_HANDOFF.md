# OCR → AI → сущности: инструкция для агента на втором сервере

Назначение: поднять ветку `opus/p0-6-green-suites` (база `8b6f221`) на второй машине и вместе
с владельцем пройти цепочку «загрузка файла → OCR → распознавание → AI после OCR → создание
сущностей» на новом backend и frontend. Документ не меняет поведение приложения.

Все пути ниже — относительно корня репозитория `realtoros/`. Проверять по факту, а не по
памяти: если код на второй машине расходится с этим текстом, прав код.

## 1. Синхронизация ветки

```bash
cd <repo>/realtoros
git fetch origin
git checkout opus/p0-6-green-suites
git reset --hard origin/opus/p0-6-green-suites
git log --oneline -3
```

Ожидаемо: HEAD — коммит из этой инструкции, дерево чистое (`git status --short` пусто).
Если `reset --hard` нежелателен, использовать `git merge --ff-only`.

## 2. База данных: три обязательных шага, а не один

Канонический bootstrap **не содержит** `accounting.*`. Для цепочки нужны все три файла:

```bash
createdb -h 127.0.0.1 -U postgres realtoros

# 2.1 канонический app/public/compliance (заморожен, не править)
psql -h 127.0.0.1 -U postgres -d realtoros -v ON_ERROR_STOP=1 \
  -f backend/migrations/ddl/canonical_schema_bootstrap.sql

# 2.2 схема accounting
psql -h 127.0.0.1 -U postgres -d realtoros -v ON_ERROR_STOP=1 \
  -f backend/accounting/ddl/accounting_full_schema.sql

# 2.3 accounting.document_intake — НЕ в bootstrap и НЕ в alembic-цепочке.
#     Единственный воспроизводимый источник — legacy-миграция 063 (Alembic-файл,
#     который не подключён к versions/). Применить её _DDL вручную либо
#     вызвать upgrade() точечно. Без этой таблицы /upload/document и
#     /documents/{id}/resolve падают на "relation accounting.document_intake
#     does not exist".
```

Проверка:

```sql
\dn                                   -- app, accounting, compliance, public есть
\dt accounting.document_intake        -- одна строка
select count(*) from app.documents;   -- 0
```

Роль приложения: можно `postgres/postgres` локально, но для проверок tenant isolation
нужна отдельная роль без `BYPASSRLS` (в репозитории — `realtoros_rls`). Для этой цепочки
достаточно обычной роли; RLS-приёмка P0.6-F здесь не повторяется.

## 3. Backend и frontend

Backend (порт 8090, как в `README.md`):

```bash
export PYTHONPATH=$PWD/backend:$PWD
export DATABASE_URL="postgresql+asyncpg://postgres:postgres@127.0.0.1:5432/realtoros"
export DATABASE_SYNC_URL="postgresql://postgres:postgres@127.0.0.1:5432/realtoros"
export SECRET_KEY="<локальный секрет>"
export AI_CHATGPT_API_KEY="<ключ>"      # без него приложение не стартует (нет дефолта)
export OCR_NODE_URL="http://127.0.0.1:8001/api/v1"
export OCR_NODE_FALLBACK="false"
uvicorn backend.main:app --host 0.0.0.0 --port 8090
```

Frontend (порт 3000, `next.config.js` проксирует на `BACKEND_ORIGIN`):

```bash
cd frontend
cat .env.local            # NEXT_PUBLIC_API_URL= (пусто — запросы через rewrite)
export BACKEND_ORIGIN="http://127.0.0.1:8090"
npx next dev -p 3000
```

Не запускать `next build` и `next dev` одновременно — они делят `.next`.

## 4. Сид и логин

```bash
python3 backend/scripts/seed_dev.py     # демо-агентство, клиенты, сделки, документы
```

Логин: `admin@realtoros.local` / `Realtoros2026!`.
API: `POST /api/v1/auth/login {"email","password"}` → HttpOnly-cookie; дальше все запросы с ней.

## 5. Чек-лист проверки (по шагам, каждый — PASS/FAIL)

### A. Загрузка через канонический UI и API

UI: `/login` → `/documents/upload` → выбрать файл (jpg/png/pdf) → отправить.
Ожидаемо: редирект на `/documents/{document_id}`.

API-дубль:

```bash
curl -sS -b cookies.txt -X POST http://127.0.0.1:8090/api/v1/documents/upload \
  -F "file=@sample.pdf" -F "document_type=contract" -F "title=Sample" \
  -F "deal_id=<uuid>" -F "property_id=<uuid>" -F "client_id=<uuid>"
```

PASS: 2xx, в ответе `document_id`; файл лёг на диск (`STORAGE_BACKEND=local`;
  `DOCUMENT_STORAGE_ROOT` пустой → `/tmp/realtoros-uploads`), строка в `app.documents`
и `app.document_versions`. FAIL: 4xx/5xx, `document_id` нет, файла нет.

### B. Состояние и жизненный цикл документа

`GET /api/v1/documents/{id}`, `GET /api/v1/documents/{id}/status`,
`POST /api/v1/documents/{id}/transition`, `POST /api/v1/documents/{id}/mark-ready`.

PASS: статус читается, переходы из допустимого набора принимаются, недопустимый переход
даёт 4xx и не меняет состояние. FAIL: 500 или изменение состояния при отказе.

### C. OCR-pipeline (второй путь, `uploads.py`)

```bash
curl -sS -b cookies.txt -X POST http://127.0.0.1:8090/api/v1/upload/document \
  -F "file=@sample.pdf"
curl -sS -b cookies.txt http://127.0.0.1:8090/api/v1/upload/job/<job_id>
```

PASS: `job_id` возвращён; опрос даёт `completed` / `need_review` / `failed` с понятным
`detail`. Без OCR-сервиса допускается явный 5xx/503 — но **не** «OK с пустым текстом».
FAIL: молчаливый успех без OCR, зависание в `pending` без диагностики.

Этот эндпоинт требует accounting-tenant: организация должна иметь активную строку в
`compliance.company_organization_mapping`, иначе 403 `ACCOUNTING_TENANT_UNMAPPED` — это
корректное поведение, а не дефект. Проверка: `select * from compliance.company_organization_mapping;`

### D. AI после OCR

```bash
curl -sS -b cookies.txt -X POST http://127.0.0.1:8090/api/v1/documents/<id>/resolve
```

PASS: 200 и структурированный результат (README: read-only, сделки не создаёт) либо
явная ошибка о недостающих данных. FAIL: 500 без причины, «успех» с пустым результатом
при наличии текста.

Важно: `resolve` читает `accounting.document_intake` по `document_id + company_id`.
Документ, загруженный только через `/api/v1/documents/upload`, в intake может отсутствовать —
тогда корректный ответ 404/пустой результат; это надо зафиксировать, а не считать PASS OCR.

### E. Создание сущностей

```bash
curl -sS -b cookies.txt -X POST http://127.0.0.1:8090/api/v1/documents/<id>/promote-to-deal \
  -H 'content-type: application/json' -d '{...}'
curl -sS -b cookies.txt -X POST http://127.0.0.1:8090/api/v1/documents/<id>/bind-to-deal/<deal_id>
curl -sS -b cookies.txt http://127.0.0.1:8090/api/v1/deals/<deal_id>/requirements
curl -sS -b cookies.txt http://127.0.0.1:8090/api/v1/deals/<deal_id>/timeline
```

PASS: созданная/привязанная сделка видна в UI и в БД, `deal_stage` — одно из восьми
значений DDL, `transaction_price > 0`, `lead_agent_id` = вызывающий (или admin назначает
другого). FAIL: сущность не появилась при 2xx, либо появилась при 4xx.

### F. Сверка в БД

```sql
select document_id, lifecycle_state, created_at from app.documents order by created_at desc limit 5;
select document_id, version_id, sha256_hash, storage_path from app.document_versions order by uploaded_at desc limit 5;
select id, company_id, status, classification, promoted_deal_id from accounting.document_intake order by created_at desc limit 5;
select deal_id, deal_number, deal_stage, transaction_price, lead_agent_id from app.deals order by created_at desc limit 5;
```

PASS: записи согласованы между API и БД, `promoted_deal_id` ссылается на реальную сделку.

## 6. Известные ловушки на чужой машине (проверить обязательно)

1. **Зашитые абсолютные пути** `/home/xiag/real-estate-os/services/accounting_binding`:
   `backend/api/routes/uploads.py:47` и `backend/api/routes/deal_resolution.py:67`. На втором
   сервере их нет. Последствия: party-классификация при загрузке тихо деградирует
   (warning, пустые `parties`), `resolve` может упасть. Временное решение — создать симлинк
   на `<repo>/realtoros/services/accounting_binding`; правка кода — отдельный work item.
2. **Порт 8001 занят дважды**: дефолт `OCR_NODE_URL` и `AI_QWEN_ENDPOINT`. Разнести.
3. **OCR-сервиса в репозитории нет.** `backend/ai/ocr/__init__.py` — `OCRService` на
   PaddleOCR/Tesseract, но HTTP-эндпоинт `/jobs` предоставляет внешний сервис. Либо поднять
   его отдельно, либо тестировать с `OCR_NODE_FALLBACK=true` и честно записать, что OCR
   проверен на fallback.
4. **`/imports/ocr`** (`frontend/app/imports/ocr/page.tsx`) делает `fetch('/classify')`;
   такого эндпоинта в backend нет — ожидается 404. Это известный дефект страницы, а не
   признак непроверенного OCR.
5. **`accounting.document_intake`** создаётся только legacy-миграцией 063 (см. §2.3).
6. **`DocumentPipeline`** (`backend/ai/pipeline/orchestrator.py`) не подключён ни к одному
   HTTP-маршруту — его можно вызвать только из скрипта. В HTTP-проверке «AI после OCR» —
   это `resolve`, не пайплайн.

## 7. Формат отчёта

Одна таблица, по строке на шаг:

| Шаг | Команда/экран | Результат | Вердикт | Причина отказа |
|---|---|---|---|---|
| A загрузка | `/documents/upload` | 201, doc 8f3c… | PASS | — |
| B статус | `GET /documents/{id}` | 200 | PASS | — |
| C OCR | `/upload/document` | 403 ACCOUNTING_TENANT_UNMAPPED | FAIL | нет mapping |
| D AI | `/resolve` | … | … | … |
| E сущность | `promote-to-deal` | … | … | … |
| F БД | SQL | … | … | … |

Правила: FAIL с причиной (дефект реализации / инфраструктура / противоречие контракту);
успех без реального вызова (только импорт, только UI без ответа API) — не PASS, а «Not verified»;
42501, 0 строк и RLS-скрытие — разные вещи, не смешивать.

## 8. Чего не делать

- Не менять DDL и RLS-политики: `canonical_schema_bootstrap.sql` и политики заморожены.
- Не ослаблять tenant isolation, audit immutability или RLS ради зелёного прогона.
- Не активировать P1 Accounting.
- Не помечать `p0-6-f` как `verified`: нужен независимый review в отдельной сессии с другой
  моделью, здесь его нет.
- Не править четыре docstring (`automation/adapters.py`, `knowledge/security/xml_detector.py`,
  `deal_context_resolution/property_resolver.py`, `automation/sla_scan.py`) без новых
  доказательств расхождения с контрактом.
- Не коммитить `.env.local`, ключи и cookies.
