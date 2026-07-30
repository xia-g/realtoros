-- Migration: Создание schema compliance и таблицы organization_profiles
--
-- Stream 1 — Organization Profile (Epic 3 Compliance)
-- Дата: 2026-07-23
--
-- Создаёт:
--   1. schema compliance
--   2. таблицу compliance.organization_profiles
--   3. индексы
--
-- Принципы:
--   - Platform frozen: 0 изменений в public.companies или accounting schema
--   - organization_id — единый идентификатор (не id, не company_id)
--   - archived_at — soft-delete (никакого физического удаления)
--   - INN — unique (бизнес-требование)
--   - Version — оптимистичная блокировка

-- ── Schema ──────────────────────────────────────────────────────

CREATE SCHEMA IF NOT EXISTS compliance;

-- ── Table ───────────────────────────────────────────────────────

CREATE TABLE IF NOT EXISTS compliance.organization_profiles (
    organization_id     UUID            NOT NULL DEFAULT gen_random_uuid(),
    name                VARCHAR(500)    NOT NULL,
    entity_type         VARCHAR(20)     NOT NULL CHECK (entity_type IN (
                            'individual', 'legal'
                        )),
    inn                 VARCHAR(12)     NOT NULL,
    tax_regime          VARCHAR(30)     NOT NULL CHECK (tax_regime IN (
                            'osn', 'usn_income', 'usn_income_minus_expenses',
                            'eshn', 'patent', 'self_employed', 'npd'
                        )),
    has_employees       BOOLEAN         NOT NULL DEFAULT false,
    has_vat             BOOLEAN         NOT NULL DEFAULT false,
    region_code         VARCHAR(20)     NOT NULL DEFAULT '',
    region_system       VARCHAR(20)     NOT NULL DEFAULT 'okato',
    reporting_period    VARCHAR(20)     NOT NULL DEFAULT 'yearly' CHECK (reporting_period IN (
                            'monthly', 'quarterly', 'yearly'
                        )),
    settings            JSONB           NOT NULL DEFAULT '{}',
    version             INTEGER         NOT NULL DEFAULT 1,
    status              VARCHAR(20)     NOT NULL DEFAULT 'active' CHECK (status IN (
                            'active', 'archived'
                        )),
    created_at          TIMESTAMPTZ     NOT NULL DEFAULT now(),
    updated_at          TIMESTAMPTZ     NOT NULL DEFAULT now(),
    created_by          VARCHAR(100),
    updated_by          VARCHAR(100),
    source              VARCHAR(50),
    archived_at         TIMESTAMPTZ,               -- soft-delete marker

    CONSTRAINT pk_organization_profiles PRIMARY KEY (organization_id),
    CONSTRAINT uq_organization_profiles_inn UNIQUE (inn)
);

-- ── Indexes ─────────────────────────────────────────────────────

-- Index for listing/sorting
CREATE INDEX IF NOT EXISTS idx_organization_profiles_name
    ON compliance.organization_profiles (name);

-- Index for region-based queries (Eligibility Engine)
CREATE INDEX IF NOT EXISTS idx_organization_profiles_region
    ON compliance.organization_profiles (region_code);

-- Index for status-based filtering
CREATE INDEX IF NOT EXISTS idx_organization_profiles_status
    ON compliance.organization_profiles (status);

-- Index for archived lookups (soft-delete)
CREATE INDEX IF NOT EXISTS idx_organization_profiles_archived
    ON compliance.organization_profiles (archived_at)
    WHERE archived_at IS NOT NULL;

-- ── Comment on table ───────────────────────────────────────────

COMMENT ON TABLE compliance.organization_profiles IS
    'Единая карточка организации для Compliance Layer. '
    'Содержит Compliance-значимые поля (tax_regime, entity_type, has_vat). '
    'Не содержит юридические реквизиты (KPP, OGRN, bank) — они в public.companies. '
    'Platform frozen: 0 изменений в public.companies или accounting schema.';

COMMENT ON COLUMN compliance.organization_profiles.organization_id IS
    'Единый идентификатор организации во всех Compliance сущностях (ADR-005). '
    'При импорте: organization_id = public.companies.id.';

COMMENT ON COLUMN compliance.organization_profiles.archived_at IS
    'Soft-delete маркер. Если установлен — профиль считается неактивным. '
    'Никакого физического удаления.';

COMMENT ON COLUMN compliance.organization_profiles.version IS
    'Оптимистичная блокировка. Инкрементируется при каждом update.';

COMMENT ON COLUMN compliance.organization_profiles.source IS
    'Источник данных: default, manual, import, api, law.';

-- ── Rollback ────────────────────────────────────────────────────
-- DROP TABLE IF EXISTS compliance.organization_profiles;
-- DROP SCHEMA IF EXISTS compliance;
