-- 124_payment_domain.sql — платёжный домен: четыре слоя учёта денег.
--
-- По рецензии Owner (см. docs/adr/ADR-060-two-accounting-contours.md ред. 2 и
-- docs/architecture/payments/PAYMENT_*):
--   1. app.deal_payments            — факт движения денег;
--   2. app.payment_allocations      — распределение по сделкам/назначениям;
--   3. app.payment_tax_assessments  — налоговая квалификация (утверждается
--                                     бухгалтером, история не переписывается);
--   4. app.payment_reclassification_events — аудит переклассификации.
--
-- `contour` не является столбцом платежа: налоговый контур — производное
-- представление активной квалификации (payment_tax_assessments).

BEGIN;

CREATE TABLE IF NOT EXISTS app.deal_payments (
    payment_id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id            UUID NOT NULL REFERENCES public.tenants(tenant_id),
    organization_id      UUID NULL,
    amount               NUMERIC(15, 2) NOT NULL CHECK (amount > 0),
    currency             VARCHAR(3) NOT NULL DEFAULT 'RUB',
    paid_at              DATE NOT NULL,
    direction            VARCHAR(4) NOT NULL CHECK (direction IN ('in', 'out')),
    method               VARCHAR(16) NOT NULL CHECK (
                             method IN ('bank_transfer', 'cash', 'card', 'offset', 'other')),
    payment_type         VARCHAR(32) NOT NULL CHECK (payment_type IN (
                             'commission_income', 'principal_transit', 'client_deposit',
                             'deposit_offset', 'refund', 'expense', 'supplier_payment', 'other')),
    source_type          VARCHAR(16) NOT NULL CHECK (source_type IN ('bank_statement', 'manual')),
    source_line_id       TEXT NULL,
    source_document_id   TEXT NULL,
    contract_id          TEXT NULL,
    counterparty_id      UUID NULL,
    related_payment_id   UUID NULL REFERENCES app.deal_payments(payment_id),
    description          TEXT NOT NULL DEFAULT '',
    recording_state      VARCHAR(16) NOT NULL DEFAULT 'classified' CHECK (
                             recording_state IN ('imported', 'classified', 'posted')),
    created_by           UUID NOT NULL REFERENCES public.users(user_id),
    created_at           TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

COMMENT ON TABLE app.deal_payments IS
    'Слой 1: факт движения денег. Налоговая квалификация — в payment_tax_assessments';

-- INV-3: повторный импорт выписки не создаёт дублей.
CREATE UNIQUE INDEX IF NOT EXISTS uq_deal_payments_source_line
    ON app.deal_payments (tenant_id, source_document_id, source_line_id)
    WHERE source_line_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_deal_payments_tenant_date
    ON app.deal_payments (tenant_id, paid_at);
CREATE INDEX IF NOT EXISTS ix_deal_payments_related
    ON app.deal_payments (related_payment_id) WHERE related_payment_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS app.payment_allocations (
    allocation_id   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       UUID NOT NULL REFERENCES public.tenants(tenant_id),
    payment_id      UUID NOT NULL REFERENCES app.deal_payments(payment_id) ON DELETE RESTRICT,
    deal_id         UUID NULL REFERENCES app.deals(deal_id),
    allocation_type VARCHAR(32) NOT NULL CHECK (allocation_type IN (
                        'commission_income', 'principal_transit', 'client_deposit',
                        'deposit_offset', 'refund', 'expense', 'supplier_payment', 'other')),
    amount          NUMERIC(15, 2) NOT NULL CHECK (amount > 0),
    contract_ref    TEXT NULL,
    note            TEXT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

CREATE INDEX IF NOT EXISTS ix_payment_allocations_payment
    ON app.payment_allocations (payment_id);
CREATE INDEX IF NOT EXISTS ix_payment_allocations_deal
    ON app.payment_allocations (deal_id) WHERE deal_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS app.payment_tax_assessments (
    assessment_id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id              UUID NOT NULL REFERENCES public.tenants(tenant_id),
    payment_id             UUID NOT NULL REFERENCES app.deal_payments(payment_id) ON DELETE RESTRICT,
    allocation_id          UUID NULL REFERENCES app.payment_allocations(allocation_id),
    tax_treatment          VARCHAR(32) NOT NULL CHECK (tax_treatment IN (
                               'taxable_income', 'taxable_expense', 'non_taxable',
                               'transit', 'agent_vat_161', 'pending_confirmation')),
    tax_recognition_date   DATE NULL,
    tax_basis              TEXT NOT NULL DEFAULT '',
    kkt_document_ref       TEXT NULL,
    status                 VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (
                               status IN ('active', 'superseded', 'canceled')),
    assessed_by            UUID NOT NULL REFERENCES public.users(user_id),
    assessed_at            TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    replaces_assessment_id UUID NULL REFERENCES app.payment_tax_assessments(assessment_id),
    CONSTRAINT ck_tax_assessment_complete CHECK (
        tax_treatment = 'pending_confirmation'
        OR (tax_recognition_date IS NOT NULL AND length(tax_basis) > 0)
    )
);

CREATE INDEX IF NOT EXISTS ix_tax_assessments_payment
    ON app.payment_tax_assessments (payment_id);

-- INV-9: не более одной активной квалификации на платёж.
CREATE UNIQUE INDEX IF NOT EXISTS uq_tax_assessments_active_payment
    ON app.payment_tax_assessments (payment_id)
    WHERE status = 'active' AND allocation_id IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_tax_assessments_active_allocation
    ON app.payment_tax_assessments (allocation_id)
    WHERE status = 'active' AND allocation_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS app.payment_reclassification_events (
    event_id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id          UUID NOT NULL REFERENCES public.tenants(tenant_id),
    payment_id         UUID NOT NULL REFERENCES app.deal_payments(payment_id) ON DELETE RESTRICT,
    old_assessment_id  UUID NULL REFERENCES app.payment_tax_assessments(assessment_id),
    new_assessment_id  UUID NOT NULL REFERENCES app.payment_tax_assessments(assessment_id),
    reason             TEXT NOT NULL,
    decided_by         UUID NOT NULL REFERENCES public.users(user_id),
    decided_at         TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    corrected_entry_ids UUID[] NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS ix_reclass_events_payment
    ON app.payment_reclassification_events (payment_id);

-- INV-5: проводка, влияющая на налоговую базу, ссылается на платёж и активную квалификацию.
ALTER TABLE app.ledger_entries
    ADD COLUMN IF NOT EXISTS payment_id UUID NULL REFERENCES app.deal_payments(payment_id);
ALTER TABLE app.ledger_entries
    ADD COLUMN IF NOT EXISTS tax_assessment_id UUID NULL REFERENCES app.payment_tax_assessments(assessment_id);

COMMIT;
