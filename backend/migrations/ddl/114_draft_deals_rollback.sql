-- 114_draft_deals_rollback.sql
--
-- Restores the pre-114 invariant. Draft deals must be dealt with first:
-- the NOT NULL restore fails while any app.deals row has property_id IS NULL.

ALTER TABLE app.deals
    DROP CONSTRAINT IF EXISTS ck_deals_property_required;

DELETE FROM app.deals WHERE deal_stage = 'DRAFT' AND property_id IS NULL;

ALTER TABLE app.deals
    ALTER COLUMN property_id SET NOT NULL;

ALTER TABLE app.deals
    DROP CONSTRAINT IF EXISTS ck_deals_stage;

ALTER TABLE app.deals
    ADD CONSTRAINT ck_deals_stage CHECK (
        deal_stage IN (
            'INITIATION', 'VERIFICATION', 'MORTGAGE',
            'REGISTRATION', 'CLOSING', 'COMPLETED', 'CANCELLED', 'ARCHIVED'
        )
    );
