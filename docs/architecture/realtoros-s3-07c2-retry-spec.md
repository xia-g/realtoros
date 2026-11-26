# S3-07C2 — Retry Depth Specification (закрытие условия C2)

> **Статус**: S3-07B — STARTUP PROBE + RETRY/BACKOFF AUDIT, 2026-08-15
> **Закрывает**: условие C2 «Spec retry depth (counts, backoff, idempotency guarantee) — Area 16» из
> `docs/architecture/realtoros-s3-07-enablement-gate.md` (§4, таблица freeze-условий)
> **Режим**: AUDIT / EVIDENCE ONLY — документ фиксирует ФАКТИЧЕСКОЕ состояние кода (цитаты с путями/строками)
> и GAP-таблицу. Правки кода НЕ вносились; всё, что требует код-изменение, помечено
> «требует код-изменение → Enablement Plan».
> **Проверено против**: `backend/infrastructure/storage/s3.py`, `backend/infrastructure/storage/service.py`,
> `backend/infrastructure/storage/local.py`, `backend/config.py`, `backend/main.py`,
> `backend/api/routes/documents.py`, `backend/services/document_lifecycle.py`,
> `backend/tests/unit/storage/`, `backend/tests/integration/test_s3_06_e2e_failure.py`.
> **Environment**: boto3 1.43.72 / botocore (`.venv`, Python 3.13) — константы retry-модуля botocore проверены
> интроспекцией (`botocore.retries.standard.ExponentialBackoff`).

---

## 1. Статус и объём

- Дата аудита: 2026-08-15. Этап: S3-07B (секции C и F gate S3-07).
- Вердикт аудита: **PASS** (evidence собраны; код соответствует зафиксированному профилю; C2 закрыт данным
  документом; gap-пункты, требующие кода, делегированы в Enablement Plan).
- Действующие флаги (S3-07A, не перепроверялись): `(local, 0, 1)` — `STORAGE_BACKEND=local`,
  `STORAGE_S3_WRITES_ENABLED=False`, `STORAGE_LEGACY_READ_FALLBACK_ENABLED=True`. S3 writes в production НЕ включены.
- Freeze-инварианты, к которым привязан документ: FD-02 (детерминированный ключ), FD-03 (нет 2PC; orphan candidate),
  FD-05 (нет silent S3-fail→local), FD-06 (fail-closed startup probe), FD-10 (3 флага).

---

## 2. Фактический retry-профиль операций (код, 2026-08-15)

### 2.1 Единственная точка конфигурации retry/timeout — botocore `Config` (s3.py)

`backend/infrastructure/storage/s3.py:246-261`:

```python
client_config = Config(
    retries={"mode": "standard", "max_attempts": int(self._max_attempts)},
    connect_timeout=int(self._connect_timeout),
    read_timeout=int(self._read_timeout),
    # Private-only: never auto-apply any public ACL default.
    s3={"addressing_style": "auto"},
)
self._client = boto3.client(
    "s3", endpoint_url=self._endpoint_url, aws_access_key_id=self._access_key,
    aws_secret_access_key=self._secret_key, region_name=self._region, config=client_config,
)
```

- **Механизм retry**: botocore **standard retry mode** (`mode: "standard"`), `max_attempts` (default 3).
  Применяется к ОБЩЕМУ клиенту → покрывает все операции адаптера (put/get/head/delete), включая multipart-части
  `upload_fileobj` (каждая часть `UploadPart` ходит через тот же клиент).
- **Backoff**: botocore-internal, **экспоненциальный с джиттером**. Проверено интроспекцией venv
  (`botocore.retries.standard.ExponentialBackoff`): `_BASE = 2`, `_MAX_BACKOFF = 20` (сек),
  `_DEFAULT_BACKOFF_CONFIG = {'throttling_base_scale': 1, 'non_throttling_base_scale': 0.05}`,
  поддержка заголовка `x-amz-retry-after` (+макс. 5 с). Т.е. для throttling-ошибок база 1 с, для прочих 0.05 с,
  удвоение, потолок 20 с, случайный джиттер. **Константы НЕ настраиваются приложением** — это SDK-дефолты.
- **Timeouts**: `connect_timeout` (default 5 с), `read_timeout` (default 30 с) — ограничены, бесконечных ожиданий нет.
- **Дефолты**: `s3.py:156-158` `_DEFAULT_CONNECT_TIMEOUT = 5`, `_DEFAULT_READ_TIMEOUT = 30`, `_DEFAULT_MAX_ATTEMPTS = 3`.
- **Значения из конфига**: `config.py:131-133` `STORAGE_S3_CONNECT_TIMEOUT=5`, `STORAGE_S3_READ_TIMEOUT=30`,
  `STORAGE_S3_MAX_ATTEMPTS=3`; пробрасываются в адаптер в `service.py:77-79` (build_storage_adapter) и `service.py:145-147` (probe_storage).

### 2.2 Профиль по операциям

| Операция | Метод адаптера | Попытки | Backoff | Timeout | Retryable-исключения (фактически) |
|---|---|---|---|---|---|
| **put** (вкл. multipart) | `s3.py:345-458` (`upload_fileobj`) | 3 (1 + 2) на уровне клиента; **плюс** transfer-manager retry для download — см. get; для upload в этой версии boto3 `TransferConfig` не имеет `max_attempts` (проверено: только `num_download_attempts=5`) | exponential+jitter (SDK) | connect 5s / read 30s | Throttling/5xx/429/connection/timeout — botocore standard; **переклассификация после исчерпания**: `_translate_error` `s3.py:302-327` → `StorageUnavailable` (network/timeout/403), `UploadFailed` (прочие ClientError на put, `s3.py:319-322`) |
| **get_to_temp** | `s3.py:460-509` (`get_object`) | 3 (клиент) + **5 попыток download на уровне transfer-manager** (`TransferConfig.num_download_attempts=5`, дефолт boto3, проверено) | exponential+jitter (SDK) | connect 5s / read 30s | те же; после исчерпания → `StorageUnavailable` / `ObjectNotFound` (404) / `IntegrityError` (checksum mismatch, `s3.py:499-507`) |
| **head / exists** | `s3.py:329-341` (`_head_object_sync`), `s3.py:511-526` (`exists`) | 3 (клиент) | exponential+jitter (SDK) | connect 5s / read 30s | после исчерпания: `ObjectNotFound` (404 → `False` у exists), `StorageUnavailable` (403/network НЕ маскируется в `False`, `s3.py:336-341`) |
| **delete** | `s3.py:528-546` (`delete_object`) | 3 (клиент) | exponential+jitter (SDK) | connect 5s / read 30s | после исчерпания: `UploadFailed` (ClientError на delete, `s3.py:319-322`) или `StorageUnavailable` |
| **list** | — | **N/A** | — | — | В `ObjectStoragePort` (put/get_to_temp/exists/delete) и в адаптере **операции list НЕТ**. Prefix-scan для reconciliation (FD-04) невозможен текущим портом → относится к gap-пункту G1 (reconciler не реализован) |

- `local.py`: retry/timeout **отсутствуют** (grep пуст) — чистые локальные FS-операции, без сети.
- `service.py`: retry-логики нет; только проброс timeouts/max_attempts в конфиг адаптера (`service.py:77-79, 145-147`).
- `documents.py` upload-path: **app-level retry-обёртки НЕТ** — один `await adapter.put(...)` (`documents.py:167`) с re-raise
  без fallback (`documents.py:168-170`). DB-commit `repo.save(doc)` (`documents.py:219-220`) — без retry.
- tenacity/кастомных retry-обёрток в storage-коде нет (grep пуст).

### 2.3 Retryable-классификация (факт)

Классификация существует только на уровне перевода SDK-ошибок в иерархию `StorageError`
(`s3.py:302-327`): `ConnectTimeoutError/EndpointConnectionError/ReadTimeoutError` → `StorageUnavailable`;
403 → `StorageUnavailable`; 404 → `ObjectNotFound`; ClientError на put/delete → `UploadFailed`; прочие BotoCore → `StorageUnavailable`.
**Признак retryable/не-retryable в иерархии НЕ кодифицирован** — нет поля/типа «retryable», нет app-level retry-цикла,
который бы эту классификацию потреблял. Какой именно SDK-вызов retry-ится, решает botocore standard mode
(только идемпотентные операции; PUT детерминированного ключа безопасен для retry — см. §3).

---

## 3. Idempotency guarantee на паре S3+DB

### 3.1 Детерминированный ключ (FD-02)

`backend/api/routes/documents.py:131, 146-148`:

```python
doc_id = str(uuid.uuid4())
...
if s3_writes:
    # Deterministic key (FD-02): organizations/{org_id}/documents/{doc_id}/original
    key = f"organizations/{org_id}/documents/{doc_id}/original"
```

- Ключ объекта **детерминирован** от `(org_id, doc_id)`; случайного UUIDv7/случайного имени для объекта НЕТ.
  `doc_id` — UUIDv4, генерируется ОДИН раз на запрос и является идентичностью документа (FD-02: gen doc_id → compute key);
  повторная попытка PUT для того же документа использует тот же ключ.
- Filename в идентичности не участвует (FD-02). Проверено тестом `test_flag_on_s3_put_called_deterministic_key_and_columns`
  (`tests/unit/storage/test_s3_04_upload_path.py:230-266`) — `adapter.put` вызван ровно 1 раз с ключом
  `organizations/{org_id}/documents/{doc_id}/original`, `storage_uri=""`, split-колонки заполнены.

### 3.2 Same-content idempotency и overwrite-refusal (s3.py:377-400)

```python
# Idempotency probe.
try:
    head = self._head_object_sync(ref.key)
except ObjectNotFound:
    head = None
if head is not None:
    stored = (head.get("Metadata", {}) or {}).get(_META_CHECKSUM_SHA256)
    if stored == checksum:
        # Same content already stored — idempotent no-op success.
        return StorageReference(provider="s3", bucket=self._bucket, key=ref.key,
                                version_id=head.get("VersionId"), ...)
    raise UploadFailed(
        f"refusing to overwrite {ref.key!r} with differing content "
        "(deterministic-key overwrite protection)", ref=ref, key=ref.key,
    )
```

- **Гарантия**: объект отсутствует → PUT; объект есть + SHA-256 совпадает → идемпотентный no-op success
  (повторный `upload_fileobj` НЕ выполняется); объект есть + контент отличается → `UploadFailed`,
  перезапись запрещена. Шифрование контроля — SHA-256, вычисляется локально до PUT и верифицируется после GET
  (`s3.py:360-375, 499-507`; ETag НЕ используется — `s3.py:66-71`).
- **Следствие для retry**: повторный PUT на тот же ключ после частичного успеха безопасен и идемпотентен
  (same-content no-op), поэтому botocore-ретраи PUT детерминированного ключа не создают дубликатов/повреждений.
  Overwrite-refusal исключает «тихую» перезапись разного контента под тем же ключом.

### 3.3 Порядок S3+DB и orphan candidate (FD-03, нет 2PC)

`backend/api/routes/documents.py:161-170, 219-220`:

```python
# FD-03 order: S3 PUT → (checksum verify inside adapter) → DB COMMIT.
# An S3 failure surfaces as UploadFailed/StorageUnavailable and is NOT
# downgraded to a local write (FD-05). On DB failure after a successful
# put the object is an ORPHAN CANDIDATE (reconciled out-of-band, NOT a
# 2PC rollback here).
try:
    put_ref = await adapter.put(ref, content, org_id)
except Exception:
    # No local fallback (FD-05). Re-raise so the request fails cleanly.
    raise
...
repo = _get_repo()
repo.save(doc)          # DB COMMIT — без retry
```

- Порядок: gen doc_id → compute key → S3 PUT (checksum verify внутри адаптера) → DB COMMIT.
- DB-коммит упал после успешного PUT ⇒ объект = **orphan candidate** — обрабатывается **out-of-band**
  reconciliation-джобом, НЕ in-request rollback (2PC нет). ВНИМАНИЕ: reconciliation job (FD-04) **не реализован**
  (известный открытый gap S3-07, направление E/G) → recovery-контур пары S3+DB в production отсутствует до его реализации.
- **Граница гарантии**: идемпотентность гарантирована на уровне same-key PUT (адаптер) и на уровне
  повторной попытки с тем же `doc_id`. На HTTP-уровне повторный запрос загрузки создаёт НОВЫЙ `doc_id`
  (`documents.py:131`, uuid4 на каждый запрос) → новый ключ → новый документ. Idempotency-ключа API
  (заголовок `Idempotency-Key` / dedup) НЕТ → см. gap G-4.

---

## 4. GAP-таблица: требование C2 vs фактическое состояние

Требование C2 (gate §4): «Spec retry depth — **число попыток**, **backoff-схема**, **idempotency guarantee на паре S3+DB**».

| # | Аспект C2 | Фактическое состояние (evidence) | Статус | Действие |
|---|---|---|---|---|
| G-0 | Число попыток | `max_attempts=3` (1+2) через botocore standard (`s3.py:246-252`), конфигурируемо (`config.py:133`); + `num_download_attempts=5` (transfer-manager, дефолт boto3) для download | ✅ ЕСТЬ | зафиксировано в §2 |
| G-1 | Backoff-схема | Экспоненциальный с джиттером (SDK-дефолты: база 0.05с/1с, factor 2, cap 20с, `x-amz-retry-after`; `botocore.retries.standard.ExponentialBackoff` — проверено интроспекцией). **Константы не специфицированы в коде/конфиге приложения и не проверяются тестами** | ⚠️ ЧАСТИЧНО | Явная фиксация принята данным документом (§2.1). Для верифицируемости: либо explicit retry-policy объект (код), либо явное решение Enablement Plan «принять SDK-дефолты» — **требует код-изменение (опционально) → Enablement Plan** |
| G-2 | App-level retry пары S3+DB | retry-обёртки НЕТ: transient S3-ошибка → request fail (`documents.py:166-170`); DB commit без retry (`documents.py:219-220`); повторная попытка после частичного успеха (S3 ok + DB fail → повтор с ТЕМ ЖЕ ключом) в request path не реализована; восстановление — out-of-band (FD-03), но reconciliation job (FD-04) не реализован | ❌ ОТСУТСТВУЕТ | **требует код-изменение → Enablement Plan**: retry-протокол пары (см. §5.2) + реализация reconciler (отдельный gap направления E/G) |
| G-3 | Retryable-классификация | `StorageError`-иерархия есть (`application/storage/errors.py`), но признак retryable/не-retryable не кодифицирован; классификацию выполняет только botocore standard mode внутри SDK | ⚠️ ЧАСТИЧНО | **требует код-изменение → Enablement Plan**: явный retryable-признак (StorageUnavailable=retryable; UploadFailed/IntegrityError=нет) + retry-цикл, который его использует |
| G-4 | Idempotency на паре S3+DB | Детерминированный ключ FD-02 (`documents.py:148`) + same-content idempotency / overwrite-refusal (`s3.py:377-400`) + orphan-candidate при DB fail (FD-03) — **реализованы**. HTTP-level idempotency (повторный запрос → новый doc_id → дубликат) — НЕТ | ✅ ЧАСТИЧНО (ядро есть; HTTP-уровень нет) | HTTP-часть: **требует код-изменение (опционально) → Enablement Plan** — решение по `Idempotency-Key`/dedup либо явный scope-out |
| G-5 | Тесты retry/backoff | Тесты идемпотентности есть (см. §6); **тестов фактического retry-поведения НЕТ** (ни одного assert на количество попыток/backoff; E2E failure-тесты используют `max_attempts=1` fail-fast) | ❌ ОТСУТСТВУЕТ | **требует код-изменение (тесты) → Enablement Plan**: тест «transient error → N попыток с backoff» на mocked-boto3 + E2E retry-after-partial-success |

---

## 5. Целевой retry-профиль (рекомендация для Enablement Plan — НЕ реализация)

### 5.1 Уровень адаптера (S3, одиночная операция)

- **Put/Get/Head/Delete**: `max_attempts=3` (1 + 2 retry), botocore standard mode — **оставить как есть** (bounded, безопасно для идемпотентных операций).
- **Backoff**: зафиксировать как принятый профиль: экспоненциальный с джиттером, база 1 с (throttling) / 0.05 с (прочие),
  factor 2, cap 20 с, уважать `x-amz-retry-after` (max +5 с). Если требуется наблюдаемость — пробросить явные параметры
  в `Config` (код) и логировать номер попытки; без этого принять SDK-дефолты явным решением.
- **Timeouts**: connect 5 с / read 30 с — оставить; бюджет одной операции ≤ 3 × (5+30) с.
- **Retryable**: `StorageUnavailable` (network/timeout/403/5xx/throttle после классификации) — retryable;
  `UploadFailed` (включая overwrite-refusal) — НЕ retryable (permanent); `IntegrityError` — НЕ retryable (данные повреждены);
  `ObjectNotFound` для get/delete — НЕ retryable (absent).

### 5.2 Уровень пары S3+DB (протокол повторной попытки после частичного успеха)

1. **НИКОГДА не повторять PUT с новым ключом.** Повторная попытка использует тот же детерминированный ключ
   `organizations/{org_id}/documents/{doc_id}/original` (тот же `doc_id`) — гарантирует идемпотентность
   (same-content no-op, overwrite-refusal при расхождении).
2. Последовательность: PUT (retryable-ошибки → до 3 попыток с backoff, same key) → checksum verify (внутри адаптера) →
   DB commit (bounded retry, напр. 3 попытки с backoff, на retryable-ошибках БД) → success.
3. DB-commit исчерпал попытки ⇒ объект = **orphan candidate** (FD-03): ответ клиенту — 5xx, объект НЕ удалять in-request,
   пометить для out-of-band reconciliation (FD-04) — джоб обязателен до enablement (G-2).
4. Повторный HTTP-запрос клиента: решение Enablement Plan — либо `Idempotency-Key` (повтор с тем же ключом →
   вернуть существующий документ), либо явный scope-out «допускаются дубликаты при клиентских ретраях» (G-4).

---

## 6. Evidence (тесты и проверки)

### 6.1 Тесты идемпотентности (покрыто)

- `backend/tests/unit/storage/test_s3_adapter.py:145-160` — `test_put_idempotent_same_content`: HEAD с совпадающим
  checksum → `upload_fileobj` НЕ вызывается, возвращается существующий ref (no-op success).
- `backend/tests/unit/storage/test_s3_adapter.py:162-171` — `test_put_refuses_overwrite_different_checksum`:
  разный контент → `UploadFailed`, `upload_fileobj` НЕ вызывается.
- `backend/tests/unit/storage/test_s3_integration_minio.py:143, 158` — реальный MinIO: same-content idempotent,
  overwrite-refusal (skip без `TEST_MINIO_*`).
- `backend/tests/integration/test_s3_06_e2e_failure.py:619-659` — `test_multiple_runs_idempotent` (E2E, реальные
  MinIO+PG): повторный PUT того же ключа/контента успешен, контент читается, cleanup работает.
- `backend/tests/unit/storage/test_s3_04_upload_path.py:230-266` — детерминированный ключ FD-02 в write-path.

### 6.2 Тесты fail-closed probe (секция C)

- `test_s3_04_upload_path.py:136` — `test_probe_storage_off_is_noop` (writes OFF ⇒ no-op, без сети).
- `test_s3_04_upload_path.py:142` — `test_probe_storage_contradictory_fails_closed` (writes ON + backend local ⇒ `RuntimeError`).
- `test_s3_04_upload_path.py:150-163` — `test_probe_storage_unreachable_fails_closed` (closed port 127.0.0.1:9 ⇒ `RuntimeError`).
- `test_s3_04_upload_path.py:308, 322` — real-MinIO probe ok / put (skip без `TEST_MINIO_*`).

### 6.3 Прогон (2026-08-15, hermetic, без сети/без MinIO-env)

```
PYTHONPATH=/home/xiag/real-estate-os:/home/xiag/real-estate-os/backend \
  .venv/bin/python -m pytest tests/unit/storage/test_s3_04_upload_path.py tests/unit/storage/test_s3_adapter.py -q
→ 34 passed, 2 skipped (real-MinIO тесты, нет TEST_MINIO_*), 1.32s
```

### 6.4 Retry-поведение: НЕ покрыто (gap G-5)

- Нет теста, утверждающего фактическое число попыток / backoff-задержки при transient-ошибке (mocked-boto3).
- E2E failure-тесты намеренно используют `max_attempts=1` («Fail fast») — `test_s3_06_e2e_failure.py:355, 691` —
  т.е. retry-ветку в реальном MinIO они не упражняют.
- NOT VERIFIED: фактическое срабатывание retry против реального MinIO (сколько попыток, какие задержки) —
  не проверялось интеграционным тестом; профиль зафиксирован по коду и интроспекции botocore.

---

## 7. NOT VERIFIED / оговорки

- Точные значения base/cap backoff взяты из кода botocore (`ExponentialBackoff._BASE=2, _MAX_BACKOFF=20,
  _DEFAULT_BACKOFF_CONFIG`), проверены интроспекцией `.venv` 2026-08-15; поведение против реального MinIO
  (реальные задержки/количество попыток) — NOT VERIFIED (см. §6.4).
- `num_download_attempts=5` — дефолт boto3 `TransferConfig` (проверено интроспекцией); в коде адаптера
  `TransferConfig` создаётся без переопределения (`s3.py:425-428`).
- Lifespan-уровневый тест (запуск FastAPI с writes ON + probe fail ⇒ старт abort) отсутствует; re-raise проверен
  код-ревью `main.py:96-99` (C3). Unit-тесты покрывают логику probe.
