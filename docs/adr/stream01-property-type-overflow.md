# Stream 01 — Architectural Decision: property_type Overflow

**Date:** 2026-07-29
**Status:** Proposed
**Context:** Architectural freeze — миграции разрешены только при блокирующих багах

---

## Проблема

`properties.property_type` — `VARCHAR(20)` с CHECK-ограничением:
```sql
CHECK (property_type IN ('apartment', 'house', 'commercial', 'land', 'townhouse', 'penthouse'))
```

OCR-экстрактор (`property_extractor.py:49`) выдаёт строку длиной 57 символов:
```
нежилое, этаж № 4, кадастровый номер 78:07:0003009:1342
```

Consumer (`deal_context_resolution_consumer.py`) падает с overflow при вставке в `properties`, retries 3 раза, уходит в dead.

---

## Анализ

### Корневая причина — две проблемы одновременно

1. **OCR-экстрактор** (`backend/services/processing/extraction/property_extractor.py`): сливает `property_type`, `floor` и `cadastral_number` в одно поле `property_type`. Кадастровый номер уже извлекается отдельно в поле `cadastral_number`.

2. **Схема БД**: `VARCHAR(20)` + жёсткий CHECK не предусматривает свободный текст из несовершенного OCR.

### Точки входа property_type в БД

| Точка входа | Файл | Контроль над значением |
|---|---|---|
| `PropertyResolver._create_from_profile()` | `property_resolver.py:152-163` | OCR → profile → `property_type or "apartment"` |
| `PropertyService.create_property()` | `property_service.py:25` | API/вручную — контролируемый словарь |
| `PropertyRepository.create()` | Через PropertyService | Контролируемый словарь |

**Критический путь**: OCR → `resolver.py:70` → `property_resolver.py:103` → `_create_from_profile()` → INSERT. Именно здесь ломается.

### Почему Option B (нормализация в resolver'е) — плохо

Просто обрезать до 20 символов или маппить на словарь теряет:
- Информацию об этаже (`этаж № 4`)
- Кадастровый номер (дублируется, но это диагностический сигнал о проблеме в экстракторе)
- Возможность аудита: почему property_type содержит мусор

Самое главное: **это маскирует баг в OCR-экстракторе**. Если мы просто обрежем, мы никогда не узнаем, что экстрактор выдаёт неправильные данные.

---

## Решение: Option A (миграция) + фикс экстрактора

### 1. Миграция БД

```sql
-- Убрать жёсткий CHECK (словарь контролируется на уровне приложения)
ALTER TABLE properties DROP CONSTRAINT IF EXISTS valid_property_type;

-- Расширить колонку
ALTER TABLE properties ALTER COLUMN property_type TYPE VARCHAR(100);
```

**Обоснование**: архитектурный freeze разрешает миграции при блокирующих багах. Поток документов стоит — это блокирующий баг.

### 2. Нормализация в resolver'е (без потери данных)

В `property_resolver.py:_create_from_profile()` добавить очистку:
```python
# property_type из OCR может содержать мусор — чистим
if property_type and len(property_type) > 100:
    property_type = property_type[:100]  # safety truncation
if property_type and property_type not in VALID_PROPERTY_TYPES:
    # Логируем аномалию для аудита, но не блокируем поток
    logger.warning(
        "property_type_normalized",
        raw=property_type,
        fallback="apartment",
    )
    property_type = "apartment"
```

### 3. Фикс OCR-экстрактора (долгосрочное)

В `property_extractor.py` разделить извлечение:
- `property_type` → только тип (`нежилое`)
- `floor` → номер этажа (`4`)
- `cadastral_number` → уже извлекается отдельно

Это следующий PR, не блокирует Stream 01.

---

## promote-to-deal Idempotency Gap

### Проблема

В `promote_to_deal.py:187-190`:
```python
if intake["promoted_deal_id"]:
    existing = await conn.fetchrow(
        "SELECT id, status, lifecycle_stage FROM public.deals WHERE id = $1",
        intake["promoted_deal_id"],
    )
    if existing:
        return {"deal_id": ..., "status": "existing", ...}
```

При `"status": "existing"` возвращается early **без**:
1. Повторной эмиссии `document.ready` в `event_outbox` (строка 335-349)
2. Обновления `public.document_intake.promoted_deal_id` (строка 259-273)

### Когда это создаёт проблему

Сценарий: promote-to-deal вызывается, сделка создаётся, `document.ready` эмитится в outbox, но consumer **не успевает обработать** (или падает после обработки outbox-записи до commit'а consumer state). При повторном вызове возвращается `"status": "existing"`, но Deal остаётся без разрешённого контекста (property_id, participants).

### Решение

**Чинить сейчас — да, но минимально.** Ситуация редкая (outbox гарантирует at-least-once, повторный вызов promote-to-deal — явное действие пользователя), но последствия серьёзные: «пустая» сделка без property и participants.

Предлагаемое изменение в `promote_to_deal.py:188-190`:
```python
if intake["promoted_deal_id"]:
    existing = await conn.fetchrow(
        "SELECT id, status, lifecycle_stage FROM public.deals WHERE id = $1",
        intake["promoted_deal_id"],
    )
    if existing:
        # Re-emit document.ready для гарантии обработки consumer'ом
        await conn.execute(
            text("""
            INSERT INTO event_outbox (event_type, aggregate_id, payload, status, created_at)
            VALUES ('document.ready', $1, $2, 'pending', NOW())
            ON CONFLICT (aggregate_id, event_type) DO UPDATE
            SET status = 'pending', created_at = NOW()
            """),
            document_id,
            {"document_id": document_id, "status": "READY", ...}
        )
        return {"deal_id": str(existing["id"]), "status": "existing", ...}
```

**Важно**: заменить `DO NOTHING` на `DO UPDATE SET status = 'pending'` — это гарантирует переобработку consumer'ом при повторном вызове.

---

## Рекомендация

| Действие | Приоритет | Блокирует поток? |
|---|---|---|
| Миграция VARCHAR(20) → VARCHAR(100) + удаление CHECK | **P0** | Да |
| Нормализация property_type в resolver'е | **P0** | Да (защита от будущего мусора) |
| Фикс promote-to-deal idempotency (DO UPDATE) | **P1** | Нет (редкий сценарий) |
| Фикс OCR-экстрактора (разделение полей) | **P2** | Нет (технический долг) |

**Итог: Option A (ALTER TABLE) — правильный выбор.** Нормализация в resolver'е (Option B) — необходимый комплементарный слой защиты, а не альтернатива миграции.

---

## Affected Files

| Файл | Действие |
|---|---|
| `backend/models/property.py:16` | `String(20)` → `String(100)` |
| `backend/migrations/versions/2026_06_07_001_001_initial_schema.py:278-281` | Удалить CHECK `valid_property_type` (новая миграция) |
| `backend/services/deal_context_resolution/property_resolver.py:152-163` | Добавить нормализацию property_type |
| `backend/api/routes/promote_to_deal.py:335-349` | `DO NOTHING` → `DO UPDATE` |
| `backend/services/processing/extraction/property_extractor.py:49` | Разделить property_type / floor (P2) |
