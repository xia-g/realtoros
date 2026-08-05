# Canonical Data Contract

**Date:** 2026-07-29
**Status:** Architecture Rule (enforced)
**Derived from:** Epic 3 Architecture Review, Stream 01, Stream 02

---

## Principle

**`public.document_intake` is the single canonical source of document identity and profile. All other schemas and tables are derived projections — caches or specialized views, never alternative sources of truth.**

---

## Canonical Identity

| Attribute | Canonical Source |
|-----------|-----------------|
| Document identity | `public.document_intake.document_id` (TEXT UUID) |
| Document content hash | `public.document_intake.checksum` (SHA-256) |
| Bridge to accounting | `public.document_intake.checksum` ↔ `accounting.document_intake.file_hash` |
| Bridge to deals | `public.document_intake.promoted_deal_id` → `deals.id` |

**Rule:** Consumers MUST resolve documents via `public.document_intake.document_id`, never via `accounting.document_intake.id`.

---

## Canonical Profile

| Attribute | Canonical Source |
|-----------|-----------------|
| Structured document context | `public.document_intake.profile` (JSONB) |
| Profile contract | `profile.profile.sections.parties`, `profile.profile.sections.property`, `profile.profile.sections.financial_terms` |

**Rule:** `document.ready` events MUST carry `profile` from `public.document_intake.profile`, never from `accounting.document_intake.extracted_fields`.

---

## Projections (derived, not canonical)

| Schema | Table | Role | Must NOT |
|--------|-------|------|----------|
| `accounting` | `document_intake` | Accounting projection | Replace canonical identity or profile |
| `accounting` | `document_intake.extracted_fields` | Legacy OCR extraction | Be used as profile source for DCR/KR |
| `knowledge` | `knowledge_revisions` | Knowledge extraction history | Replace canonical document |
| `knowledge` | `projection_store` | Materialized projections | — |
| `public` | `graph_nodes` | Operational graph (Graph Sync) | — |

---

## Event Contract

### `document.ready`

```json
{
  "document_id": "<public.document_intake.document_id>",
  "status": "READY",
  "profile": { "<public.document_intake.profile>" },
  "extracted_fields": { "<accounting.document_intake.extracted_fields>" },
  "pipeline_stage": "ANALYZED"
}
```

**Rules:**
- `document_id` MUST be the canonical `public.document_intake.document_id`
- `profile` MUST be the structured profile from `public.document_intake.profile`
- `extracted_fields` MAY be included for backward compatibility
- Re-emitting `document.ready` MUST be idempotent (`ON CONFLICT DO UPDATE`)

---

## Identity Resolution Pattern

When a consumer receives `event.aggregate_id` (canonical `public.document_intake.document_id`) and needs data from `accounting.document_intake`:

```sql
SELECT a.*
FROM accounting.document_intake a
JOIN public.document_intake p ON p.checksum = a.file_hash
WHERE p.document_id = :canonical_document_id
```

**Never:**
```sql
-- WRONG: accounting.id ≠ public.document_id
SELECT * FROM accounting.document_intake WHERE id = :canonical_document_id
```

---

## Validated By

| Stream | Validation |
|--------|-----------|
| Stream 01 (DCR) | `promote_to_deal` restored canonical profile propagation |
| Stream 02 (KR) | `_load_document_from_intake` restored canonical identity lookup |

---

## Consequences

1. Any new consumer of `document.ready` MUST use canonical identity and profile
2. Schema migrations adding columns to projections MUST NOT bypass canonical source
3. Architecture reviews MUST verify that components use canonical sources, not local projections
4. `accounting.document_intake.id` is an internal accounting identifier — never exposed to consumers
