-- 108_posting_idempotency.sql
--
-- WO_POSTING_API_PRODUCTION.md §5: idempotency store for the production posting
-- endpoint (POST /api/v1/accounting/postings).
--
-- A key belongs to (tenant, operation). Reusing it with another payload must
-- answer 409, and the stored response of the first request is what a repeat
-- receives — no second ledger entry is written.
--
-- The key, the posting and the saved response are committed in one transaction:
-- ck_posting_idempotency_completed forbids a COMPLETED row without a ledger
-- entry and a saved response, and any rollback takes the key row with it.
--
-- Privileges are not granted here: `backend/scripts/init_runtime_privileges.py`
-- owns the matrix (SELECT, INSERT, UPDATE; DELETE only for retention under the
-- admin role).
--
--   psql "$DATABASE_ADMIN_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f backend/migrations/ddl/108_posting_idempotency.sql
--
-- Idempotent: IF NOT EXISTS everywhere, safe to re-run.

CREATE TABLE IF NOT EXISTS app.posting_idempotency_keys (
    tenant_id           UUID        NOT NULL REFERENCES public.tenants(tenant_id) ON DELETE CASCADE,
    operation           TEXT        NOT NULL,
    idempotency_key     TEXT        NOT NULL CHECK (length(idempotency_key) BETWEEN 8 AND 128),
    request_fingerprint TEXT        NOT NULL,
    state               TEXT        NOT NULL CHECK (state IN ('IN_PROGRESS', 'COMPLETED')),
    ledger_entry_id     UUID        NULL,
    response_status     SMALLINT    NULL,
    response_body       JSONB       NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    completed_at        TIMESTAMPTZ NULL,
    CONSTRAINT uq_posting_idempotency_tenant_op_key
        UNIQUE (tenant_id, operation, idempotency_key),
    CONSTRAINT ck_posting_idempotency_operation
        CHECK (operation IN ('record_posting')),
    CONSTRAINT ck_posting_idempotency_completed
        CHECK (
            state = 'IN_PROGRESS'
            OR (
                state = 'COMPLETED'
                AND ledger_entry_id IS NOT NULL
                AND response_status IS NOT NULL
                AND response_body IS NOT NULL
            )
        ),
    CONSTRAINT fk_posting_idempotency_entry
        FOREIGN KEY (ledger_entry_id, tenant_id)
        REFERENCES app.ledger_entries (ledger_entry_id, tenant_id) ON DELETE RESTRICT
);

ALTER TABLE app.posting_idempotency_keys ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.posting_idempotency_keys FORCE  ROW LEVEL SECURITY;

DO $rls_policy$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_policies
        WHERE schemaname = 'app'
          AND tablename = 'posting_idempotency_keys'
          AND policyname = 'posting_idempotency_isolation'
    ) THEN
        CREATE POLICY posting_idempotency_isolation ON app.posting_idempotency_keys
            USING (tenant_id = app.require_tenant_id())
            WITH CHECK (tenant_id = app.require_tenant_id());
    END IF;
END
$rls_policy$;

CREATE INDEX IF NOT EXISTS ix_posting_idempotency_created_at
    ON app.posting_idempotency_keys (created_at);
