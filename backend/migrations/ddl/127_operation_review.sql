-- 127_operation_review.sql — минизадачи разбора банковских операций и контур учёта.
--
-- Каждая ранее не проведённая операция выписки/платёжного поручения/чека
-- получает строку-обзор: что это за операция, относится ли к сделке, какой
-- контур учёта (белая или серая бухгалтерия). Банк организации — белый контур
-- по правилу; платёж или чек от физлица — вопрос пользователю.

CREATE TABLE IF NOT EXISTS app.operation_review_tasks (
    task_id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id           UUID NOT NULL REFERENCES public.tenants(tenant_id),
    source_type         VARCHAR(32) NOT NULL CHECK (
                            source_type IN ('bank_statement', 'payment_order', 'receipt', 'manual')
                        ),
    source_document_id  TEXT NOT NULL,
    line_number         INTEGER NOT NULL DEFAULT 1,
    operation_date      DATE NULL,
    direction           VARCHAR(4) NULL CHECK (direction IN ('in', 'out')),
    amount              NUMERIC(18, 2) NULL,
    counterparty        TEXT NULL,
    purpose             TEXT NULL,
    contract_number     TEXT NULL,
    payment_type        VARCHAR(32) NULL,
    deal_id             UUID NULL REFERENCES app.deals(deal_id) ON DELETE SET NULL,
    contour             VARCHAR(16) NULL CHECK (contour IN ('white', 'grey')),
    contour_source      VARCHAR(16) NULL CHECK (contour_source IN ('rule', 'user')),
    question_code       VARCHAR(40) NULL,
    question_text       TEXT NULL,
    status              VARCHAR(24) NOT NULL DEFAULT 'needs_review' CHECK (
                            status IN ('needs_review', 'pending_question', 'resolved', 'dismissed')
                        ),
    analysis            JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_by          UUID NULL,
    updated_by          UUID NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT uq_operation_review_source
        UNIQUE (tenant_id, source_type, source_document_id, line_number)
);

CREATE INDEX IF NOT EXISTS ix_operation_review_tenant_status
    ON app.operation_review_tasks (tenant_id, status);
CREATE INDEX IF NOT EXISTS ix_operation_review_tenant_deal
    ON app.operation_review_tasks (tenant_id, deal_id) WHERE deal_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_operation_review_uncreated
    ON app.operation_review_tasks (tenant_id, direction)
    WHERE direction = 'in' AND deal_id IS NULL;
