# Entity Resolution Model — Data Contracts, Statuses, Audit Trail

> **Status:** Draft  
> **Date:** 2026-07-31  
> **Context:** Program C Wave A — ADR-051 companion  
> **Refs:** ADR-051 (Entity Resolution Contract), ADR-0007 (Pipeline), Architecture Freeze v2

---

## 1. Overview

Entity Resolution Model определяет **структуры данных** и **контракты** для Entity Resolution Bounded Context (ADR-051). Модель состоит из трёх слоёв:

1. **Match Layer** — MatchRequest → Candidate → MatchSignal
2. **Decision Layer** — ResolutionDecision → ResolutionStatus → ResolutionAudit
3. **Application Layer** — MergeResult → EntityLink

Модель **не определяет алгоритмы** (pipeline, matchers, scoring), только контракты данных.

---

## 2. Match Layer

### 2.1 MatchRequest

Запрос на resolution одной extracted-сущности против существующих в БД.

```
MatchRequest
├── request_id: UUID           — уникальный идентификатор запроса
├── entity_type: EntityType    — client | property | organization | deal
├── source: MatchSource        — document_extraction | manual_entry | lead_conversion | api_import
├── source_id: UUID            — источник запроса (document_id, lead_id, etc.)
├── organization_id: UUID      — tenant isolation
├── extracted: ExtractedEntity — данные извлечённой сущности
│   ├── canonical_fields: JSONB  — основные поля (ФИО, телефон, адрес)
│   ├── identifiers: JSONB       — идентификаторы (ИНН, паспорт, кадастровый)
│   ├── attributes: JSONB        — дополнительные атрибуты
│   └── extraction_confidence: float — уверенность extraction (0.0–1.0)
├── options: MatchOptions
│   ├── auto_apply: bool         — автоматически применить merge при EXACT/HIGH
│   ├── max_candidates: int      — макс. число кандидатов (default: 10)
│   ├── min_confidence: float    — минимальный порог для кандидатов (default: 0.20)
│   └── skip_embedding: bool     — пропустить Stage 3 (embedding)
└── created_at: datetime
```

### 2.2 MatchCandidate

Кандидат на совпадение — существующая сущность, потенциально совпадающая с extracted.

```
MatchCandidate
├── candidate_id: UUID          — ID существующей сущности
├── entity_type: EntityType
├── display_label: str          — человекочитаемое представление (ФИО, адрес)
├── signals: list[MatchSignal]  — сигналы совпадения
├── aggregated_confidence: float — агрегированная уверенность (0.0–1.0)
├── rank: int                   — ранг среди кандидатов (1 = лучший)
└── match_details: JSONB
    ├── existing_fields: JSONB  — поля существующей сущности
    ├── field_diffs: JSONB      — расхождения с extracted
    └── relationship_count: int — сколько связей в графе (для контекста)
```

### 2.3 MatchSignal

Один атомарный сигнал совпадения между extracted и candidate.

```
MatchSignal
├── signal_type: SignalType     — exact_inn | exact_passport | exact_phone | exact_cadastral
│                                | fuzzy_name | fuzzy_address | embedding_semantic
│                                | composite_property_clients | document_bridge
├── confidence: float           — 0.0–1.0
├── confidence_level: Level     — EXACT | HIGH | MEDIUM | LOW
├── method: str                 — exact | fuzzy_trigram | levenshtein | embedding_cosine | composite
├── field_path: str             — путь к полю (full_name, passport.series, address)
├── extracted_value: str        — значение из extracted
├── matched_value: str          — значение из candidate
├── weight: float               — вес сигнала согласно identity rules
├── metadata: JSONB
│   ├── similarity_score: float — для fuzzy: trigram similarity
│   ├── edit_distance: int      — для levenshtein
│   ├── cosine_distance: float  — для embedding
│   └── normalized: bool        — была ли нормализация
└── timestamp: datetime
```

**SignalType enum:**

```python
class SignalType(str, Enum):
    # Exact identifiers
    EXACT_INN = "exact_inn"
    EXACT_PASSPORT = "exact_passport"
    EXACT_PHONE = "exact_phone"
    EXACT_EMAIL = "exact_email"
    EXACT_TELEGRAM = "exact_telegram"
    EXACT_CADASTRAL = "exact_cadastral"
    EXACT_OGRN = "exact_ogrn"
    EXACT_DOCUMENT_ID = "exact_document_id"

    # Fuzzy matching
    FUZZY_NAME = "fuzzy_name"
    FUZZY_ADDRESS = "fuzzy_address"
    FUZZY_ORG_NAME = "fuzzy_org_name"

    # Semantic
    EMBEDDING_SEMANTIC = "embedding_semantic"

    # Composite
    COMPOSITE_PROPERTY_CLIENTS = "composite_property_clients"
    COMPOSITE_AREA_ROOMS = "composite_area_rooms"
    COMPOSITE_DATE_RANGE = "composite_date_range"

    # Derived
    BIRTH_DATE = "birth_date"
    NAME_INITIALS = "name_initials"  # Иванов И.И. vs Иванов Иван
```

### 2.4 MatchResult

Итог поиска: набор кандидатов и общая ситуация.

```
MatchResult
├── request_id: UUID
├── candidates: list[MatchCandidate]   — отсортированы по confidence (desc)
├── total_candidates: int
├── top_confidence: float              — confidence лучшего кандидата
├── top_level: Level                   — EXACT | HIGH | MEDIUM | LOW | NONE
├── has_conflict: bool                 — сигналы указывают на разных кандидатов
├── conflict_detail: JSONB | None
│   ├── conflicting_signals: list      — какие сигналы конфликтуют
│   └── conflicting_candidates: list   — какие кандидаты конфликтуют
├── search_duration_ms: int            — время поиска
├── stages_executed: list[str]         — какие stages отработали (exact, fuzzy, embedding)
└── timestamp: datetime
```

---

## 3. Decision Layer

### 3.1 ResolutionDecision

Финальное решение о тождественности extracted-сущности.

```
ResolutionDecision
├── resolution_id: UUID               — уникальный ID решения
├── request_id: UUID                  — ссылка на MatchRequest
├── entity_type: EntityType
├── status: ResolutionStatus          — текущий статус
├── decision_type: DecisionType       — auto_merge | auto_merge_notify | new_entity
│                                       | needs_review | needs_review_conflict
├── confidence: float                 — финальная уверенность (0.0–1.0)
├── confidence_level: Level           — EXACT | HIGH | MEDIUM | LOW | NONE
│
├── matched_entity_id: UUID | None    — ID сущности в БД (None = new entity)
├── matched_entity_type: str | None   — тип сущности
├── matched_entity_label: str | None  — человекочитаемое представление
│
├── signals: list[MatchSignal]        — сигналы, использованные для решения
├── candidates_considered: int        — сколько кандидатов рассмотрено
├── candidates_top3: list[UUID]       — топ-3 кандидата (для аудита)
│
├── merge_plan: MergePlan | None      — план слияния (если decision = merge)
├── review_task_id: UUID | None       — ссылка на resolution_reviews (если needs_review)
│
├── created_at: datetime
├── decided_at: datetime | None       — когда решение принято
├── applied_at: datetime | None       — когда решение применено (merge выполнен)
├── retired_at: datetime | None       — когда решение отозвано
│
├── created_by: str                   — system | user_id
├── decided_by: str | None            — кто принял решение (system | user_id)
└── retired_by: str | None            — кто отозвал решение
```

### 3.2 ResolutionStatus

Жизненный цикл resolution-решения (state machine):

```
                    ┌──────────┐
                    │ PENDING   │
                    └─────┬─────┘
                          │
                    ┌─────▼─────┐
                    │ SEARCHING │
                    └─────┬─────┘
                          │
                    ┌─────▼─────┐
                    │ SCORING   │
                    └──┬────┬───┘
                       │    │
              ┌────────▼┐   └────────┐
              │ DECIDED │            │
              └────┬────┘     ┌──────▼────────┐
                   │           │ NEEDS_REVIEW  │
                   │           └──────┬────────┘
                   │                  │
                   │           ┌──────▼────────┐
                   │           │ IN_REVIEW     │
                   │           └──────┬────────┘
                   │                  │
                   └────────┬─────────┘
                            │
                     ┌──────▼──────┐
                     │  APPLIED    │
                     └──────┬──────┘
                            │
                     ┌──────▼──────┐
                     │  RETIRED    │ (из любого кроме APPLIED — отзыв)
                     └─────────────┘
```

| Status | Описание | Допустимые переходы |
|--------|----------|---------------------|
| **PENDING** | Запрос создан, ожидает обработки | → SEARCHING |
| **SEARCHING** | Поиск кандидатов (Stages 1-3) | → SCORING |
| **SCORING** | Вычисление confidence, агрегация сигналов | → DECIDED, → NEEDS_REVIEW |
| **DECIDED** | Решение принято (auto_merge/new_entity) | → APPLIED, → RETIRED |
| **NEEDS_REVIEW** | Требуется human review | → IN_REVIEW |
| **IN_REVIEW** | Оператор изучает candidates | → DECIDED (подтверждено), → APPLIED (применено сразу) |
| **APPLIED** | Решение применено — merge выполнен или entity создан | → RETIRED |
| **RETIRED** | Решение отозвано (конечное состояние) | — |

**Правила перехода:**

1. PENDING → SEARCHING: автоматически при старте pipeline
2. SEARCHING → SCORING: автоматически после сбора всех сигналов
3. SCORING → DECIDED: confidence ≥ HIGH, без конфликтов
4. SCORING → NEEDS_REVIEW: confidence MEDIUM/LOW, или конфликт сигналов
5. NEEDS_REVIEW → IN_REVIEW: оператор взял в работу
6. IN_REVIEW → DECIDED: оператор подтвердил match/new_entity
7. DECIDED → APPLIED: merge выполнен (автоматически при auto_merge, или по команде оператора)
8. * → RETIRED: только оператором (ошибка, пересмотр)

### 3.3 DecisionType

```python
class DecisionType(str, Enum):
    AUTO_MERGE = "auto_merge"              # EXACT confidence, автоматически
    AUTO_MERGE_NOTIFY = "auto_merge_notify" # HIGH confidence, автослияние + нотификация
    NEW_ENTITY = "new_entity"              # NONE/LOW confidence, создаём новый
    NEEDS_REVIEW = "needs_review"          # MEDIUM confidence, human review
    NEEDS_REVIEW_CONFLICT = "needs_review_conflict"  # конфликт сигналов
```

### 3.4 ResolutionAudit

Audit trail для каждого изменения статуса resolution.

```
ResolutionAudit
├── audit_id: UUID
├── resolution_id: UUID → entity_resolutions.id
├── from_status: ResolutionStatus | None   — null при создании
├── to_status: ResolutionStatus
├── actor_type: str                        — system | user | automated
├── actor_id: str                          — system_name | user_id | service_name
├── reason: str                            — текстовое обоснование
├── details: JSONB
│   ├── trigger: str                       — что вызвало переход (pipeline_step, user_action, retry)
│   ├── confidence_snapshot: float         — confidence на момент перехода
│   ├── candidates_snapshot: list[UUID]    — кандидаты на момент перехода
│   ├── comments: str | None               — комментарий оператора
│   └── merge_summary: JSONB | None        — сводка применённых изменений полей
├── created_at: datetime
└── correlation_id: UUID                   — для связывания с Event Backbone событиями
```

---

## 4. Application Layer

### 4.1 MergePlan

План слияния — что и как применять к существующей сущности.

```
MergePlan
├── plan_id: UUID
├── resolution_id: UUID
├── target_entity_id: UUID                — куда сливаем
├── source_entity: ExtractedEntity        — откуда данные
├── strategy: MergeStrategy               — enrich | enrich_verify | union | append | no_automerge
├── field_changes: list[FieldChange]
│   ├── field_path: str                   — путь к полю (full_name, passport.series, address)
│   ├── action: FieldAction               — fill_if_missing | overwrite | append | union | verify | keep_existing
│   ├── existing_value: Any | None
│   ├── new_value: Any | None
│   ├── conflict: bool                    — оба непустые и различаются
│   ├── conflict_resolution: str          — как разрешён конфликт (db_wins, keep_both, higher_confidence, manual)
│   └── reason: str                       — почему выбрано это действие
├── relationship_updates: list[RelationshipUpdate]
│   ├── relationship_type: str            — owns, participates_in, refers_to
│   ├── source_entity_id: UUID
│   ├── target_entity_id: UUID
│   └── action: str                       — create | move (при merge) | delete
├── warnings: list[str]                   — предупреждения (field discrepancies, low confidence)
└── created_at: datetime
```

**FieldAction enum:**

```python
class FieldAction(str, Enum):
    FILL_IF_MISSING = "fill_if_missing"     # заполнить, если в target пусто
    OVERWRITE = "overwrite"                 # перезаписать (higher confidence)
    APPEND = "append"                       # дописать (notes)
    UNION = "union"                         # объединить списки (tags)
    VERIFY = "verify"                       # проверить консистентность, но не менять
    KEEP_EXISTING = "keep_existing"         # оставить существующее (db_wins)
    KEEP_BOTH = "keep_both"                # сохранить оба (secondary phone)
```

### 4.2 MergeResult

Результат применения слияния.

```
MergeResult
├── resolution_id: UUID
├── target_entity_id: UUID
├── success: bool
├── fields_changed: int                    — сколько полей изменено
├── fields_skipped: int                    — сколько полей пропущено (конфликт, verify)
├── relationships_updated: int
├── warnings_generated: int
├── new_secondary_contacts: list[str]      — добавленные вторичные контакты
├── audit_entries_created: int
├── applied_at: datetime
└── error: str | None                      — ошибка при применении
```

### 4.3 EntityLink

Связь между resolution-решением и entities в системе.

```
EntityLink
├── link_id: UUID
├── resolution_id: UUID
├── entity_type: EntityType
├── source_entity_id: UUID                 — extracted_entity_id (или source_id)
├── target_entity_id: UUID                 — существующая сущность в БД
├── link_type: LinkType                    — matched | merged_into | created_from | retired
├── is_primary: bool                       — основная связь (при multiple links)
├── created_at: datetime
└── retired_at: datetime | None
```

**LinkType enum:**

```python
class LinkType(str, Enum):
    MATCHED = "matched"             # extracted matched to existing entity
    MERGED_INTO = "merged_into"     # source merged into target
    CREATED_FROM = "created_from"   # new entity created from extracted
    RETIRED = "retired"             # link retired (resolution отозвано)
```

---

## 5. Database Schema

### 5.1 entity_resolutions

```sql
CREATE TABLE entity_resolutions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    request_id UUID NOT NULL,
    entity_type VARCHAR(20) NOT NULL,
    organization_id UUID NOT NULL,

    -- Status
    status VARCHAR(20) NOT NULL DEFAULT 'pending',
    decision_type VARCHAR(30),

    -- Match result
    confidence FLOAT NOT NULL DEFAULT 0.0,
    confidence_level VARCHAR(10),
    matched_entity_id UUID,
    matched_entity_type VARCHAR(20),
    matched_entity_label VARCHAR(500),

    -- Signals
    signals JSONB NOT NULL DEFAULT '[]',
    candidates_considered INT DEFAULT 0,
    candidates_top3 UUID[] DEFAULT '{}',

    -- Merge
    merge_plan JSONB,
    merge_result JSONB,

    -- Review
    review_task_id UUID,
    review_decision VARCHAR(20),

    -- Timestamps
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    decided_at TIMESTAMPTZ,
    applied_at TIMESTAMPTZ,
    retired_at TIMESTAMPTZ,

    -- Actors
    created_by VARCHAR(100) NOT NULL DEFAULT 'system',
    decided_by VARCHAR(100),
    applied_by VARCHAR(100),
    retired_by VARCHAR(100),

    -- Constraints
    CONSTRAINT valid_entity_type CHECK (
        entity_type IN ('client', 'property', 'organization', 'deal')
    ),
    CONSTRAINT valid_status CHECK (
        status IN (
            'pending', 'searching', 'scoring', 'decided',
            'needs_review', 'in_review', 'applied', 'retired'
        )
    ),
    CONSTRAINT valid_decision CHECK (
        decision_type IN (
            'auto_merge', 'auto_merge_notify', 'new_entity',
            'needs_review', 'needs_review_conflict'
        )
    ),
    CONSTRAINT valid_confidence_level CHECK (
        confidence_level IN ('EXACT', 'HIGH', 'MEDIUM', 'LOW', 'NONE')
    ),
    CONSTRAINT valid_review CHECK (
        review_decision IN ('confirm_match', 'new_entity', 'modify', 'reject')
    )
);

-- Indexes
CREATE INDEX idx_entity_resolutions_status ON entity_resolutions(status);
CREATE INDEX idx_entity_resolutions_entity ON entity_resolutions(entity_type, matched_entity_id);
CREATE INDEX idx_entity_resolutions_org ON entity_resolutions(organization_id);
CREATE INDEX idx_entity_resolutions_created ON entity_resolutions(created_at);
CREATE UNIQUE INDEX idx_entity_resolutions_request ON entity_resolutions(request_id);
```

### 5.2 resolution_reviews

```sql
CREATE TABLE resolution_reviews (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    resolution_id UUID NOT NULL REFERENCES entity_resolutions(id) ON DELETE CASCADE,

    -- Data for operator
    extracted_data JSONB NOT NULL,
    candidates JSONB NOT NULL DEFAULT '[]',
    conflict_detail JSONB,

    -- Status
    status VARCHAR(20) NOT NULL DEFAULT 'pending',
    assigned_to UUID,
    priority VARCHAR(10) DEFAULT 'medium',

    -- Review result
    decision VARCHAR(20),
    chosen_candidate_id UUID,
    modifications JSONB,
    operator_notes TEXT,

    -- Notifications
    notified_at TIMESTAMPTZ,
    responded_at TIMESTAMPTZ,

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    CONSTRAINT valid_review_status CHECK (
        status IN ('pending', 'assigned', 'in_progress', 'resolved', 'expired', 'cancelled')
    ),
    CONSTRAINT valid_priority CHECK (
        priority IN ('low', 'medium', 'high', 'critical')
    )
);

CREATE INDEX idx_resolution_reviews_status ON resolution_reviews(status);
CREATE INDEX idx_resolution_reviews_assigned ON resolution_reviews(assigned_to);
CREATE INDEX idx_resolution_reviews_resolution ON resolution_reviews(resolution_id);
```

### 5.3 resolution_audit_log

```sql
CREATE TABLE resolution_audit_log (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    resolution_id UUID NOT NULL REFERENCES entity_resolutions(id) ON DELETE CASCADE,

    -- Transition
    from_status VARCHAR(20),
    to_status VARCHAR(20) NOT NULL,

    -- Actor
    actor_type VARCHAR(20) NOT NULL DEFAULT 'system',
    actor_id VARCHAR(100) NOT NULL,

    -- Context
    reason TEXT,
    details JSONB,
    correlation_id UUID,

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    CONSTRAINT valid_actor_type CHECK (
        actor_type IN ('system', 'user', 'automated')
    )
);

CREATE INDEX idx_resolution_audit_resolution ON resolution_audit_log(resolution_id);
CREATE INDEX idx_resolution_audit_created ON resolution_audit_log(created_at);
CREATE INDEX idx_resolution_audit_correlation ON resolution_audit_log(correlation_id);
```

### 5.4 entity_links

```sql
CREATE TABLE entity_links (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    resolution_id UUID NOT NULL REFERENCES entity_resolutions(id) ON DELETE CASCADE,

    entity_type VARCHAR(20) NOT NULL,
    source_entity_id UUID NOT NULL,
    target_entity_id UUID NOT NULL,

    link_type VARCHAR(20) NOT NULL DEFAULT 'matched',
    is_primary BOOLEAN DEFAULT true,

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    retired_at TIMESTAMPTZ,

    CONSTRAINT valid_link_type CHECK (
        link_type IN ('matched', 'merged_into', 'created_from', 'retired')
    ),
    CONSTRAINT valid_entity_type_link CHECK (
        entity_type IN ('client', 'property', 'organization', 'deal')
    )
);

CREATE INDEX idx_entity_links_target ON entity_links(entity_type, target_entity_id);
CREATE INDEX idx_entity_links_source ON entity_links(source_entity_id);
CREATE UNIQUE INDEX idx_entity_links_unique ON entity_links(resolution_id, entity_type, source_entity_id, target_entity_id);
```

---

## 6. API Contracts

### 6.1 POST /api/v1/entity-resolution/resolve

Запустить resolution для extracted entity.

**Request:**
```json
{
  "entity_type": "client",
  "source": "document_extraction",
  "source_id": "uuid-of-document",
  "organization_id": "uuid-of-org",
  "extracted": {
    "canonical_fields": {
      "full_name": "Иванов Иван Иванович",
      "phone": "+79161234567"
    },
    "identifiers": {
      "inn": "123456789012",
      "passport_series": "4516",
      "passport_number": "123456"
    },
    "attributes": {
      "birth_date": "1985-03-15",
      "email": "ivanov@example.com"
    },
    "extraction_confidence": 0.92
  },
  "options": {
    "auto_apply": true,
    "max_candidates": 10
  }
}
```

**Response (EXACT — auto_merge):**
```json
{
  "resolution_id": "uuid",
  "status": "applied",
  "decision_type": "auto_merge",
  "confidence": 0.99,
  "confidence_level": "EXACT",
  "matched_entity_id": "uuid-of-existing-client",
  "matched_entity_label": "Иванов Иван Иванович",
  "signals": [
    {
      "signal_type": "exact_inn",
      "confidence": 1.0,
      "confidence_level": "EXACT",
      "method": "exact",
      "field_path": "inn",
      "extracted_value": "123456789012",
      "matched_value": "123456789012",
      "weight": 0.40
    }
  ],
  "merge_result": {
    "fields_changed": 2,
    "fields_skipped": 0
  }
}
```

**Response (MEDIUM — needs_review):**
```json
{
  "resolution_id": "uuid",
  "status": "needs_review",
  "decision_type": "needs_review",
  "confidence": 0.58,
  "confidence_level": "MEDIUM",
  "matched_entity_id": null,
  "candidates_top3": ["uuid-1", "uuid-2"],
  "review_task_id": "uuid",
  "signals": [
    {
      "signal_type": "fuzzy_name",
      "confidence": 0.72,
      "confidence_level": "MEDIUM",
      "method": "fuzzy_trigram",
      "field_path": "full_name",
      "weight": 0.25
    }
  ]
}
```

### 6.2 POST /api/v1/entity-resolution/reviews/{review_id}/decide

Принять решение по human review.

**Request:**
```json
{
  "decision": "confirm_match",
  "chosen_candidate_id": "uuid-of-candidate",
  "modifications": {
    "full_name": "Иванов Иван Иванович"
  },
  "operator_notes": "Телефон совпадает, паспорт совпадает. В базе ФИО без отчества."
}
```

### 6.3 POST /api/v1/entity-resolution/{resolution_id}/retire

Отозвать resolution-решение.

**Request:**
```json
{
  "reason": "Ошибка оператора — перепутаны организации с одинаковым ИНН разных КПП",
  "rollback_merge": false
}
```

### 6.4 GET /api/v1/entity-resolution/audit/{entity_type}/{entity_id}

Получить историю resolution для сущности.

**Response:**
```json
{
  "entity_type": "client",
  "entity_id": "uuid",
  "resolutions": [
    {
      "resolution_id": "uuid",
      "created_at": "2026-07-31T10:00:00Z",
      "status": "applied",
      "decision_type": "auto_merge",
      "confidence": "EXACT",
      "audit_trail": [
        {
          "from_status": "pending",
          "to_status": "searching",
          "actor": "system",
          "timestamp": "2026-07-31T10:00:00Z"
        }
      ]
    }
  ]
}
```

---

## 7. Event Contracts

### 7.1 entity.resolved

Эмитится, когда resolution-решение достигло статуса DECIDED или APPLIED.

```json
{
  "event_id": "uuid",
  "event_type": "entity.resolved",
  "timestamp": "2026-07-31T10:00:05Z",
  "payload": {
    "resolution_id": "uuid",
    "entity_type": "client",
    "decision_type": "auto_merge",
    "confidence_level": "EXACT",
    "matched_entity_id": "uuid",
    "source_entity_id": "uuid",
    "source": "document_extraction",
    "organization_id": "uuid"
  }
}
```

### 7.2 entity.merged

Эмитится после успешного merge.

```json
{
  "event_id": "uuid",
  "event_type": "entity.merged",
  "timestamp": "2026-07-31T10:00:06Z",
  "payload": {
    "resolution_id": "uuid",
    "entity_type": "client",
    "target_entity_id": "uuid",
    "source_entity_id": "uuid",
    "fields_changed": 3,
    "changed_fields": ["phone", "email", "tags"],
    "organization_id": "uuid"
  }
}
```

### 7.3 entity.review_needed

Эмитится, когда resolution требует human review.

```json
{
  "event_id": "uuid",
  "event_type": "entity.review_needed",
  "timestamp": "2026-07-31T10:00:03Z",
  "payload": {
    "resolution_id": "uuid",
    "review_task_id": "uuid",
    "entity_type": "client",
    "confidence_level": "MEDIUM",
    "extracted_label": "Иванов Иван Иванович",
    "candidates_count": 2,
    "conflict": false,
    "organization_id": "uuid"
  }
}
```

---

## Appendix A: Relationship to ADR-0007 Schema

ADR-0007 определил таблицы `entity_resolutions` и `resolution_reviews`. ADR-051 уточняет и расширяет:

| Аспект | ADR-0007 | ADR-051 |
|--------|----------|---------|
| `entity_resolutions.status` | pending, applied, skipped, rejected | pending, searching, scoring, decided, needs_review, in_review, applied, retired |
| `entity_resolutions.decision` | auto_merge, auto_merge_warn, human_review, new_entity | auto_merge, auto_merge_notify, needs_review, needs_review_conflict, new_entity |
| Confidence | float only | float + discrete level (EXACT/HIGH/MEDIUM/LOW/NONE) |
| Audit | merge_log JSONB | resolution_audit_log (separate table) |
| Reviews | resolution_reviews (simpler) | resolution_reviews (расширенная: priority, operator_notes, modifications) |
| Links | Нет | entity_links (отслеживание связей resolution ↔ entities) |
| Merge plan | merge_log inline | MergePlan (структурированный JSONB) |

**Migration path:** Существующие `entity_resolutions` записи (если есть) могут быть дополнены новыми колонками через ALTER TABLE. Старые статусы мапятся:
- `pending` → `pending`
- `applied` → `applied`
- `skipped` → `retired`
- `rejected` → `retired`
