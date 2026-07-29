# Epic 3 Product Layer — Final Summary

**Date:** 2026-07-29
**Branch:** master
**Status:** COMPLETE

---

## Overview

| Stream | Focus | Root Cause | Fixes | Status |
|--------|-------|------------|-------|:------:|
| Epic 3 Architecture | Product Layer Alignment | Identity mapping gap | 5 phases, migration 040, promote_to_deal, DCR, KR | ✅ |
| Stream 01 | DCR Business Logic | Profile serialization gap | 9 fixes, 0 architecture changes | ✅ |
| Stream 02 | Knowledge Runtime | Document lookup identity mismatch | 1 fix, 0 architecture changes | ✅ |

---

## Stream 01 — DCR Debug

### Root Cause
`promote_to_deal` передавал `extracted_fields` (flat OCR) вместо `profile` (structured) в `document.ready` event. DCR consumer ожидал `profile.profile.sections`.

### Fixes (9)
1. `promote_to_deal`: JOIN `public.document_intake` for canonical `profile`
2. `promote_to_deal`: `json.dumps()` + `::jsonb` for asyncpg
3. `promote_to_deal`: `ON CONFLICT DO UPDATE` (idempotency)
4. `promote_to_deal`: `checksum` вместо `file_hash`
5. `promote_to_deal`: Re-emit `document.ready` on existing deal
6. Migration 041: `property_type` VARCHAR(20)→VARCHAR(100)
7. `client_resolver`: `status="lead"`→`"active"`
8. `client_resolver`: `type` mapping fix
9. `property_resolver`: `property_type` normalization

### E2E Result
```
Properties: 1 ✅   Clients: 1 ✅   DealParticipants: 2 ✅
```

---

## Stream 02 — Knowledge Runtime Debug

### Root Cause
`_load_document_from_intake` искал документ по `accounting.document_intake.id` (UUID), но `event.aggregate_id` = `public.document_intake.document_id` (TEXT). Никогда не совпадают.

### Fix (1)
`_load_document_from_intake`: JOIN `public.document_intake` via `checksum = file_hash`

### E2E Result
```
knowledge_revisions: 9→10 ✅   projection_store: +4 ✅
```

---

## Validated Invariants

1. `public.document_intake.profile` is the canonical document profile
2. `accounting.document_intake` is a projection — must not replace canonical
3. `document.ready` events must carry canonical profile as structured JSON
4. `DealContextResolver` assumes `profile.profile.sections` contract
5. `KnowledgeRuntimeService` loads document via `public.document_intake` bridge
6. `public.document_intake.document_id` (TEXT) ≠ `accounting.document_intake.id` (UUID)
7. Bridge: `public.document_intake.checksum` ↔ `accounting.document_intake.file_hash`
8. Re-emitting `document.ready` is idempotent (`ON CONFLICT DO UPDATE`)
9. `property_type` must accommodate OCR output (VARCHAR 100, no CHECK)
10. `client.status` = `"active"` (CHECK constraint)
11. `client.type` ∈ `{buyer, seller, tenant, landlord, investor, partner}`

---

## Architecture Changes

**Zero.** All fixes were implementation-level:
- SQL query corrections (JOIN, WHERE clauses)
- Data type adjustments (VARCHAR length)
- Constraint relaxations (CHECK removal)
- Value normalizations (status, type)
- Serialization fixes (json.dumps, ::jsonb)
- Idempotency improvements (DO UPDATE)

No new ADRs. No new migrations (except VARCHAR length fix). No consumer framework changes. No event backbone changes.

---

## Commits

```
d423b4a fix(knowledge_runtime): restore canonical document lookup via checksum bridge
d19df47 fix(promote_to_deal): json.dumps + ::jsonb cast for asyncpg
3ff11ad fix(promote_to_deal): JOIN public.document_intake for canonical profile
46fa913 fix(debug): add object lifecycle logging to DCR resolvers
aa714a0 fix(logging): add structured logs to DCR and KR consumers
c4ad748 fix(deals): promote_to_deal updates document_intake
55aadcb feat(migrations): add promoted_deal_id to document_intake
```

---

## Remaining

| Item | Priority |
|------|----------|
| `deal.accounting_ready` emission | P1 |
| Double `process()` in KnowledgeRuntimeConsumer | P2 |
| Double `_ensure_chunks()` in KnowledgeRuntimeService | P2 |
| Pipeline sync `accounting.document_intake` for new docs | P2 |
| Consumer observability (structlog → systemd) | P3 |
