"""Add unique (source_document_id, revision_number) to knowledge_revisions.

Revision ID: 061_unique_knowledge_revision_number
Revises: 060_normalize_deal_workflow_playbook_fk

Concurrent pipeline runs could allocate the same revision number for one
document because numbering was ``max(number) + 1`` without a database
constraint.  This revision enforces the invariant in PostgreSQL.

The migration is fail-closed: if duplicate pairs already exist the DO block
raises with a count and a sample instead of deleting or renumbering history.
The check lives in SQL so offline ``--sql`` generation remains possible.
"""

from collections.abc import Sequence
from typing import Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "061_unique_knowledge_revision_number"
down_revision: Union[str, Sequence[str], None] = "060_normalize_deal_workflow_playbook_fk"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CONSTRAINT = "uq_knowledge_revisions_source_document_revision_number"


def upgrade() -> None:
    op.execute(
        f"""
        DO $$
        DECLARE
            duplicate_count integer;
            duplicate_sample text;
        BEGIN
            -- Bootstrap guard: on a fresh database the table does not exist yet
            -- (it is created by 064). Skipping keeps a clean install possible while
            -- leaving the checks below untouched for existing databases.
            IF to_regclass('public.knowledge_revisions') IS NULL THEN
                RAISE NOTICE 'knowledge_revisions absent: 061 skips its constraint (064 bootstraps it)';
                RETURN;
            END IF;

            SELECT count(*) INTO duplicate_count
            FROM (
                SELECT 1
                FROM knowledge_revisions
                GROUP BY source_document_id, revision_number
                HAVING count(*) > 1
            ) duplicates;

            IF duplicate_count > 0 THEN
                SELECT string_agg(pair, ', ') INTO duplicate_sample
                FROM (
                    SELECT source_document_id || '#' || revision_number AS pair
                    FROM knowledge_revisions
                    GROUP BY source_document_id, revision_number
                    HAVING count(*) > 1
                    ORDER BY count(*) DESC, source_document_id
                    LIMIT 5
                ) sample;

                RAISE EXCEPTION
                    'Cannot add {CONSTRAINT}: % duplicate (source_document_id, revision_number) pairs exist. Resolve them explicitly first. Sample: %',
                    duplicate_count, duplicate_sample;
            END IF;

            IF NOT EXISTS (
                SELECT 1
                FROM pg_constraint
                WHERE conname = '{CONSTRAINT}'
                  AND conrelid = 'knowledge_revisions'::regclass
            ) THEN
                ALTER TABLE knowledge_revisions
                ADD CONSTRAINT {CONSTRAINT}
                UNIQUE (source_document_id, revision_number);
            END IF;
        END $$;
        """
    )


def downgrade() -> None:
    op.execute(
        f"""
        DO $$
        BEGIN
            IF to_regclass('public.knowledge_revisions') IS NULL THEN
                RETURN;
            END IF;
            ALTER TABLE knowledge_revisions DROP CONSTRAINT IF EXISTS {CONSTRAINT};
        END $$;
        """
    )
