# S3-07 — Production Readiness / Enablement Gate

> Документ: `docs/architecture/realtoros-s3-07-enablement-gate.md`
> Дата: 2026-08-15
> Тип: определение Gate (checklist + criteria). Сам аудит и вердикт — отдельные артефакты после исполнения.
> Статус программы: **IMPLEMENTATION COMPLETE / ENABLEMENT PENDING** — S3 writes НЕ включены.

---

## 1. Статус программы

| Этап | Статус | Примечание |
|---|---|---|
| S3-01 .. S3-06 | **DONE** | Все этапы миграции завершены |
| S3-04 write-path | **IMPLEMENTED, flag OFF** | Код write-path на месте, `STORAGE_S3_WRITES_ENABLED=0` |
| S3-06 (E2E + observability + failure injection) | **VERIFIED** | `tests/unit/storage/` — 83 pass; `tests/unit/test_s3_05_ocr_integration.py` — 14 pass; `tests/integration/test_s3_06_e2e_failure.py` — 5 pass (E2E + obs + idempotency + db-failure-cleanup); 3 failure-injection теста ожидаемо падают (негативные сценарии — не баг) |
| **S3-07 (данный Gate)** | **СЛЕДУЮЩИЙ ЭТАП** | Аудит production-готовности ПЕРЕД любым enablement |
| S3 writes | **НЕ включены** | Ни в одной среде |

### Целевая последовательность rollout (расширяет FD-10)

```
(local, 0, 1) → (s3, 0, 1) → (s3, 1, 1) → observation → (позже) (s3, 1, 0)
backend   writes   legacy     backend   writes   legacy read     writes   legacy read
          OFF      read ON    = s3      ON       read ON                     OFF
```

Начальное состояние сегодня — `(local, 0, 1)`. Каждый переход — отдельный шаг с наблюдением; последний шаг `(s3, 1, 0)` (выключение legacy read fallback) — отдельный этап S3-08 и НЕ входит в данный Gate.

### Исходный контекст S3-G0 review

- Вердикт: **GO WITH CONDITIONS** (`docs/architecture/realtoros-s3-integration-review.md`, ~строка 609).
- Инварианты I-S3-01..12: **12 PASS / 0 PARTIAL / 0 FAIL**.
- 21 review area: **19 PASS / 2 PARTIAL** (Area 16 — retry depth; Area 20 — migration flag-sequence).
- 6 critical questions: **ALL RESOLVED**.
- Drift: **0 FAIL**.

---

## 2. Цель Gate

S3-07 — это **аудит production-готовности ПЕРЕД любым enablement S3 write-path** (переход `(s3,0,1)` и далее). Результат Gate — **вердикт GO/NO-GO** на выпуск отдельного документа **Production Enablement Plan**.

- Gate НЕ вносит изменений в код, флаги, конфиги, инфраструктуру.
- Gate НЕ пишет сам Enablement Plan — только даёт/не даёт разрешение на его выпуск.
- Production Enablement Plan — **отдельный документ ПОСЛЕ Gate**, в текущей задаче не создаётся.
- Аудит подтверждает: конфиг безопасен по умолчанию, creds/perms корректны, probe fail-closed работает, наблюдаемость есть, reconciliation/retry/flag-sequence определены, orphan policy соответствует FD-11.

---

## 3. Аудит-чеклист (8 направлений A–H)

### A. Production config audit

- **Что проверяем**: значения флагов в .env / deploy / systemd (backend): `STORAGE_BACKEND`, `STORAGE_S3_WRITES_ENABLED` (default 0/OFF), `STORAGE_LEGACY_READ_FALLBACK_ENABLED` (default 1); отсутствие противоречий (например, `STORAGE_BACKEND=s3` при отсутствии S3-конфигурации); корректная работа `validate_storage_config` (backend/config.py).
- **Где evidence**: backend/config.py (флаги + validate_storage_config); .env / deploy unit / systemd unit окружения.
- **Как проверить**: grep флагов во всех средах; запуск валидации конфига; проверка, что default-состояние безопасно (writes OFF, legacy read ON).
- **Критерий pass/fail**: PASS — все флаги выставлены явно и непротиворечиво, defaults безопасны, `validate_storage_config` не пропускает невалидные комбинации. FAIL — любое противоречие, отсутствие явной установки, либо конфиг, допускающий silent S3-fail→local (нарушение FD-05).

### B. Credentials & permissions audit

- **Что проверяем**: SA `realtoros-storage` — scoped policy (Put/Get/Delete/GetObjectVersion/ListBucket/ListBucketVersions только на `realtoros-private`; НЕТ admin/CreateBucket/DeleteBucket); creds только в `/root/realtoros-storage-integration.env` (0600 root:root); отсутствие creds в git, логах, БД, API-ответах, object metadata; bucket `realtoros-private` — private + versioning ENABLED.
- **Где evidence**: MinIO policy config; `/root/realtoros-storage-integration.env`; `git log -S` / grep по репо; metadata объекта.
- **Как проверить**: просмотр policy; проверка прав файла creds (0600); поиск секретов в репо/логах/БД/метаданных; проверка bucket ACL/versioning.
- **Критерий pass/fail**: PASS — policy scoped, creds 0600 и нигде более, bucket private + versioning. FAIL — любая утечка creds, избыточные права, bucket не private или без versioning.

### C. Startup probe (FD-06)

- **Что проверяем**: при `STORAGE_S3_WRITES_ENABLED=1` на старте выполняется `probe_storage` (endpoint + bucket + creds + perms + read/write); probe FAIL ⇒ startup FAILS (re-raise `RuntimeError`), **никогда** local fallback; probe вызывается в lifespan (backend/main.py) после DB check; sentinel put/get/delete отрабатывает.
- **Где evidence**: backend/main.py (lifespan), backend/infrastructure/storage/service.py (`build_storage_adapter`, `probe_storage`).
- **Как проверить**: запуск с неверными creds → ожидаемый fail-fast; запуск с корректными creds → startup ok; код-ревью probe-цепочки; подтверждение отсутствия веток local fallback при S3 probe fail.
- **Критерий pass/fail**: PASS — fail-closed подтверждён (probe FAIL = startup FAIL), sentinel r/w ok. FAIL — старт с S3 probe fail, либо любое поведение silent fallback (нарушение FD-05/FD-06).

### D. Metrics / alerts (observability)

- **Что проверяем**: метрики storage ops (успех/ошибка по типам операций: PUT/GET/DELETE/HEAD), ошибки (UploadFailed/StorageUnavailable), orphan-кандидаты (FD-04); кардинальность labels — БЕЗ org/user id в labels; возможность наблюдения за переходами rollout-последовательности без Prometheus (логи + метрики-счётчики в рамках S3-06 observability).
- **Где evidence**: S3-06 observability implementation; tests/integration/test_s3_06_e2e_failure.py.
- **Как проверить**: просмотр набора метрик и labels; проверка отсутствия высококардинальных labels; тестовая операция → метрика появляется.
- **Критерий pass/fail**: PASS — метрики ошибок и orphan-кандидатов есть, labels низкой кардинальности. FAIL — отсутствие метрик ошибок/orphan либо high-cardinality labels (org/user id).

### E. Reconciliation semantics (FD-03 / FD-04)

- **Что проверяем**: orphan candidate (объект PUT без DB COMMIT — DB fail) обрабатывается **out-of-band** reconciliation job'ом, НЕ in-request rollback (нет 2PC); scan prefix `organizations/{org_id}/documents/{doc_id}/original`; возраст объекта > grace window → нет DB-записи → mark → delete после policy threshold; dry-run режим; метрики; MinIO metadata `x-amz-meta-document-id` / `organization-id` / `checksum-sha256`.
- **Где evidence**: S3-04 write-path (backend/api/routes/documents.py), reconciliation job (FD-04), S3-06 E2E (db-failure-cleanup path).
- **Как проверить**: код-ревью write-path (нет in-request rollback); наличие reconciliation job + dry-run; тесты E2E db-failure.
- **Критерий pass/fail**: PASS — reconciliation определён и работает, dry-run доступен, metadata проставляется. FAIL — любой in-request rollback (нарушение FD-03), отсутствие reconciliation/dry-run.

### F. Retry / backoff (закрывает C2)

- **Что проверяем**: точная спецификация retry depth — число попыток, backoff-схема, idempotency guarantee на уровне пары S3+DB; детерминированный ключ `organizations/{org_id}/documents/{doc_id}/original` (document_id+version) вместо случайного UUIDv7 — повторная попытка PUT идемпотентна.
- **Где evidence**: закрытие C2 (см. §4) → фиксация в этом документе/review; S3-04 write-path.
- **Как проверить**: чтение зафиксированной спецификации C2; код-ревью retry-обёртки; тест повторной попытки после частичного успеха (idempotency E2E уже покрыт S3-06).
- **Критерий pass/fail**: PASS — counts/backoff/idempotency зафиксированы (C2 CLOSED), код соответствует. FAIL — C2 OPEN либо расхождение кода со спецификацией. **F обязателен только после закрытия C2** (см. §5).

### G. Orphan policy (FD-11)

- **Что проверяем**: delete = **logical only**; `deletion_eligibility_timestamp` выставляется при delete-запросе; cleanup worker выполняет hard-delete только после retention; audit + rollback window; **никогда** sync physical delete в запросе.
- **Где evidence**: backend/services/document_lifecycle.py; cleanup worker (FD-11).
- **Как проверить**: код-ревью delete-пути (нет физического удаления в request path); проверка eligibility timestamp и retention-окна; тест rollback.
- **Критерий pass/fail**: PASS — logical-only delete, cleanup worker после retention, audit window есть. FAIL — sync physical delete или отсутствие retention/audit.

### H. Migration flag sequence + rollback (закрывает C3)

- **Что проверяем**: зафиксированные tuple transitions `(local,0,1) → (s3,0,1) → (s3,1,1) → (s3,1,0)`; при новых S3-строках `storage_uri=""` (FD-01) и columns split (storage_provider|storage_bucket|storage_key|storage_version_id|checksum_sha256); per-stage rollback = flag flip; что проверять после отката (read-path работает, writes OFF, orphan-кандидаты не плодятся).
- **Где evidence**: закрытие C3 (см. §4); FD-10; миграция `058_document_storage_columns.py` (additive columns).
- **Как проверить**: чтение зафиксированной последовательности C3; проверка, что каждый переход откатывается флагом; проверка storage_uri-инварианта.
- **Критерий pass/fail**: PASS — последовательность и rollback зафиксированы (C3 CLOSED), storage_uri-инвариант соблюдается. FAIL — C3 OPEN или неопределённый rollback.

---

## 4. Conditions Closure (условия S3-G0 review)

| # | Условие | Статус | Что нужно для CLOSE | Evidence |
|---|---|---|---|---|
| C1 | Reconcile scope `accounting.document_intake` vs `public.document_intake` и applicability storage-column (dual-table caveat) | **OPEN** | Решение по scope: какая таблица является источником истины для document intake, к каким записям применимы storage-колонки (FD-01) — фиксация решения | Решение + обновлённый документ review |
| C2 | Spec retry depth (counts, backoff, idempotency guarantee) — Area 16 | **OPEN** | Точная спецификация: число попыток, backoff-схема, idempotency guarantee на паре S3+DB; зафиксировать в §3.F | Спецификация в этом документе + review §3.F |
| C3 | Pin migration flag-sequence (точные tuple transitions + storage_uri clearing) — Area 20 | **OPEN** | Зафиксировать `(local,0,1) → (s3,0,1) → (s3,1,1) → (s3,1,0)`, правила storage_uri clearing, per-stage rollback | Спецификация в §3.H + review |
| C4 | Fix document section numbering defect (§22 duplicated, §23 skipped) | **OPEN** | Trivial doc-fix: перенумеровать секции документа (§22 → §22, §23) | Исправленный документ |

> Все 4 условия — **OPEN** на дату 2026-08-15. Gate НЕ может быть пройден (GO) до закрытия C1–C4 (C2 и C3 — обязательные для направлений F и H; C1 — для E/маппинга; C4 — тривиальный, блокирует только формальную готовность review-документа).

---

## 5. Критерии GO/NO-GO

### Обязательные пункты

| Направление | Обязательность | Статус на дату Gate |
|---|---|---|
| A. Production config | **Обязательно** | аудит |
| B. Credentials & permissions | **Обязательно** | аудит |
| C. Startup probe | **Обязательно** | аудит |
| D. Metrics / alerts | **Обязательно** | аудит |
| E. Reconciliation semantics | **Обязательно** | аудит |
| F. Retry / backoff | **Обязательно после закрытия C2** | C2 OPEN ⇒ pending |
| G. Orphan policy | **Обязательно** | аудит |
| H. Flag sequence + rollback | **Обязательно после закрытия C3** | C3 OPEN ⇒ pending |

### Правило вердикта

- **GO** — 0 FAIL по всем обязательным направлениям (A/B/C/D/E/G/H + F после закрытия C2, H после закрытия C3) и C1–C4 CLOSED.
- **NO-GO** — любая FAIL по обязательному направлению ИЛИ любое OPEN-условие C1–C4. К вердикту прикладывается список блокеров (failed direction + условие).

---

## 6. Scope guard

Данный Gate **НЕ включает**:

- любые изменения кода, флагов, конфигов, ADR, миграций — **запрещены** в рамках Gate;
- сам Production Enablement Plan — отдельный документ, выпускается **только после** GO;
- этап S3-08 (legacy read fallback OFF — `(s3,1,0)`) — отдельный этап, вне данного Gate;
- изменения инфраструктуры (MinIO, policy, creds) — только аудит текущего состояния.

Всё, что аудит находит за пределами проверяемого, фиксируется как findings и передаётся в Enablement Plan, но не исправляется здесь.

---

## 7. Маппинг на FD и инварианты

### FD-01..FD-11

| FD | Суть | Что аудит подтверждает |
|---|---|---|
| FD-01 | `storage_uri` legacy-only; canonical = split columns; новые S3-строки `storage_uri=""` | §H (storage_uri-инвариант), §A |
| FD-02 | Детерминированный ключ `organizations/{org_id}/documents/{doc_id}/original`; filename не identity | §E, §F |
| FD-03 | Нет 2PC; DB fail ⇒ orphan candidate; reconciliation out-of-band | §E |
| FD-04 | Orphan reconciliation MANDATORY: metadata, prefix scan, grace, dry-run, delete по threshold, метрики | §E, §D |
| FD-05 | LocalStorageAdapter READ YES / WRITE NO; НЕТ silent S3-fail→local; S3 fail surfaced | §A, §C |
| FD-06 | Fail-closed startup probe; probe FAIL ⇒ startup FAILS | §C |
| FD-07 | organization_id только от authenticated actor; adapter не делает authz | NOT VERIFIED в рамках Gate (аудит кода §A–H не покрывает; см. findings) |
| FD-08 | OCR unchanged (get_to_temp → 127.0.0.1:8001 → cleanup) | NOT VERIFIED в рамках Gate (покрыто S3-06 OCR-тестами, 14 pass) |
| FD-09 | Storage fields — данные на Document entity | §H (058 migration additive columns) |
| FD-10 | Ровно 3 флага; transition (s3,0,1)→(s3,1,1)→(s3,1,0) | §1, §H |
| FD-11 | Delete = logical only; eligibility timestamp → cleanup worker; audit + rollback window | §G |

### Инварианты I-S3-01..12

S3-G0 review: **12 PASS / 0 PARTIAL / 0 FAIL**. Gate **пере-подтверждает** каждый инвариант в рамках направлений §3 (конкретный инвариант → направление фиксируется в аудит-логе Gate); любое расхождение при пере-проверке — FAIL направления и блокер GO.

### Непроверяемое в рамках Gate

- FD-07 (authz в adapter) и FD-08 (OCR-путь) не являются предметом аудита §3 — помечаются **NOT VERIFIED** и закрываются ссылкой на существующие тесты (S3-06) и review; при необходимости — отдельной проверкой в Enablement Plan.

---

*Конец документа. Следующий артефакт после прохождения Gate: Production Enablement Plan (отдельный документ, вне данного файла).*
