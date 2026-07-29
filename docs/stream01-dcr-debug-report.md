# Stream 01 — Deal Context Resolution Debug

**Status:** CLOSED ✅
**Date:** 2026-07-29
**Branch:** master
**Commits:** d19df47, 3ff11ad, 6025a23, 46fa913

---

## Remediation Status

| Area | Status |
|------|:------:|
| Root Cause Identified | ✅ |
| Root Cause Fixed | ✅ |
| Architecture Changes Required | ❌ |
| Business Logic Fixed | ✅ |
| Regression Verified | ✅ |

---

## Root Cause

**Profile serialization gap:** `promote_to_deal` передавал `extracted_fields` (flat OCR) вместо `profile` (structured document context) в `document.ready` event payload. DCR consumer ожидал `profile.profile.sections` но получал flat JSON без структуры.

**Вторичные причины:**
1. `promote_to_deal` читал из `accounting.document_intake`, где нет колонки `profile`
2. `file_hash` → `checksum` mismatch в запросах к `public.document_intake`
3. `status="lead"` нарушал CHECK constraint `valid_client_status`
4. `property_type` VARCHAR(20) overflow — OCR выдавал 57 символов
5. `client_resolver` маппил `type` на невалидное значение (`legal`)

---

## Fixes Applied

| # | Файл | Fix |
|---|------|-----|
| 1 | `promote_to_deal.py` | JOIN `public.document_intake` для canonical `profile` |
| 2 | `promote_to_deal.py` | `json.dumps()` + `::jsonb` для asyncpg event_outbox INSERT |
| 3 | `promote_to_deal.py` | `ON CONFLICT DO UPDATE` вместо `DO NOTHING` |
| 4 | `promote_to_deal.py` | `checksum` вместо `file_hash` в `public.document_intake` запросах |
| 5 | `promote_to_deal.py` | Re-emit `document.ready` при existing deal |
| 6 | Миграция 041 | `property_type` VARCHAR(20)→VARCHAR(100) |
| 7 | `client_resolver.py` | `status="lead"`→`"active"` |
| 8 | `client_resolver.py` | `type` mapping fix (`legal`→`seller`) |
| 9 | `property_resolver.py` | Нормализация `property_type` — fallback `"apartment"` |

---

## Validated Invariants

1. ✅ `public.document_intake.profile` is the canonical document profile
2. ✅ `accounting.document_intake` is a projection and must not replace the canonical profile
3. ✅ `document.ready` events must carry the canonical profile as a structured JSON object
4. ✅ `DealContextResolver` assumes the canonical profile contract (`profile.profile.sections`)
5. ✅ Re-emitting `document.ready` after `promote_to_deal` is idempotent (`ON CONFLICT DO UPDATE`)
6. ✅ `public.document_intake.document_id` (TEXT) ≠ `accounting.document_intake.id` (UUID) — bridge via `checksum`
7. ✅ `property_type` must accommodate OCR output (VARCHAR 100, no CHECK constraint)
8. ✅ `client.status` = `"active"` (not `"lead"`) — `valid_client_status` CHECK constraint
9. ✅ `client.type` ∈ `{buyer, seller, tenant, landlord, investor, partner}` — `valid_client_type` CHECK constraint

---

## E2E Verification

| Stage | Result |
|-------|:------:|
| **Upload** | ✅ |
| **Pipeline → READY** | ✅ |
| **Promote-to-deal** | ✅ |
| **document.ready payload** | ✅ JSONB with structured profile |
| **DCR consumer** | ✅ |
| **PropertyResolver** | ✅ 1 property created |
| **ClientResolver** | ✅ 2 clients (buyer + seller) |
| **DealParticipants** | ✅ 2 participants |
| **Deal updated** | ✅ property_id attached |
| **deal.accounting_ready** | ⚠️ Pending |

---

## Final Execution Trace

```
document.ready
    ↓
DealContextResolutionConsumer.consume()       ✅
    ↓
_find_deal_by_document()                ✅ promoted_deal_id → Deal
    ↓
DealContextResolver.resolve()                ✅
    ↓
profile.get("profile", {}).get("sections", {})  ✅ structured profile
    ↓
PropertyResolver.resolve()                ✅ cadastral 78:07:0003009:1342 → NOT_FOUND → created
    ↓
ClientResolver.resolve() (buyer)          ✅ Шульгина И.Ю. → NOT_FOUND → created
    ↓
ClientResolver.resolve() (seller)         ✅ Комитет → NOT_FOUND → created
    ↓
DealApplicationService.attach_property()  ✅
    ↓
DealApplicationService.add_participant()  ✅ buyer + seller
    ↓
session.commit()                          ✅
    ↓
_emit_accounting_ready()                  ⚠️ Pending
```

---

## Technical Debt (Not Fixed)

1. `deal.accounting_ready` не эмитится — требует отдельного investigation
2. `accounting.document_intake` не синхронизируется для новых документов (pipeline gap)
3. Consumer observability — structlog не пишет логи в systemd journal
4. `entity_alias` in `client_resolver._create_from_profile` — hardcoded type mapping

---

## Conclusion

Stream 01 завершён. Root cause найден и исправлен без архитектурных изменений.

DCR business logic работает:
- Property, Client, DealParticipant создаются
- Deal обновляется с property_id
- Consumer получает profile как structured dict (не строка, не extracted_fields)

Следующий шаг: **Stream 02 — Knowledge Runtime Debug** (независимо от DCR).
