-- 114_draft_deals.sql
--
-- A bank statement can produce a deal that does not exist yet. Such a deal is
-- a draft: it has a business number and the paid amount, but no property and
-- no negotiated price. Without this migration app.deals rejects both (stage
-- CHECK has no DRAFT, property_id is NOT NULL), so the payment cannot be
-- recorded against anything.
--
-- Scope: widen the stage CHECK, relax property_id to NULL for drafts only.
-- Existing rows keep the old invariant through ck_deals_property_required.

ALTER TABLE app.deals
    DROP CONSTRAINT IF EXISTS ck_deals_stage;

ALTER TABLE app.deals
    ADD CONSTRAINT ck_deals_stage CHECK (
        deal_stage IN (
            'DRAFT', 'INITIATION', 'VERIFICATION', 'MORTGAGE',
            'REGISTRATION', 'CLOSING', 'COMPLETED', 'CANCELLED', 'ARCHIVED'
        )
    );

ALTER TABLE app.deals
    ALTER COLUMN property_id DROP NOT NULL;

ALTER TABLE app.deals
    DROP CONSTRAINT IF EXISTS ck_deals_property_required;

ALTER TABLE app.deals
    ADD CONSTRAINT ck_deals_property_required CHECK (
        property_id IS NOT NULL OR deal_stage = 'DRAFT'
    );
