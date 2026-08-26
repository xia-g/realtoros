"""Normalize the published ``deal_workflows.playbook_id`` foreign key.

Revision ID: 060_normalize_deal_workflow_playbook_fk
Revises: 059_add_playbook_id_to_deal_workflow

The column is deliberately not created here: it is supplied by revision 059.
This remediation converges only foreign keys whose catalog shape is exactly
``public.deal_workflows(playbook_id) -> public.deal_playbooks(id)``.  A
canonical constraint already present is left untouched.  Downgrade is an
explicit no-op because the historical pre-remediation FK shape is unknown.
"""

from collections.abc import Sequence
from typing import Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "060_normalize_deal_workflow_playbook_fk"
down_revision: Union[str, Sequence[str], None] = "059_add_playbook_id_to_deal_workflow"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Converge matching FK drift to one canonical ``ON DELETE SET NULL`` FK."""
    op.execute(
        """
        DO $$
        DECLARE
            matching_count integer;
            canonical_count integer;
            constraint_name text;
        BEGIN
            -- 059 is the prerequisite; fail explicitly rather than silently
            -- recreating its column in this remediation revision.
            IF NOT EXISTS (
                SELECT 1
                FROM information_schema.columns
                WHERE table_schema = 'public'
                  AND table_name = 'deal_workflows'
                  AND column_name = 'playbook_id'
            ) THEN
                RAISE EXCEPTION
                    '060 prerequisite missing: public.deal_workflows.playbook_id';
            END IF;

            -- Match PostgreSQL catalog semantics, not merely a constraint
            -- name: source column, target schema/table, and target column.
            SELECT count(*)::integer,
                   count(*) FILTER (
                       WHERE c.conname = 'fk_deal_workflows_playbook_id'
                         AND pg_get_constraintdef(c.oid, true) ILIKE
                             '%ON DELETE SET NULL%'
                   )::integer
            INTO matching_count, canonical_count
            FROM pg_constraint AS c
            JOIN pg_class AS source_table
              ON source_table.oid = c.conrelid
            JOIN pg_namespace AS source_schema
              ON source_schema.oid = source_table.relnamespace
            JOIN pg_class AS target_table
              ON target_table.oid = c.confrelid
            JOIN pg_namespace AS target_schema
              ON target_schema.oid = target_table.relnamespace
            JOIN pg_attribute AS source_column
              ON source_column.attrelid = c.conrelid
             AND source_column.attnum = c.conkey[1]
            JOIN pg_attribute AS target_column
              ON target_column.attrelid = c.confrelid
             AND target_column.attnum = c.confkey[1]
            WHERE c.contype = 'f'
              AND source_schema.nspname = 'public'
              AND source_table.relname = 'deal_workflows'
              AND source_column.attname = 'playbook_id'
              AND target_schema.nspname = 'public'
              AND target_table.relname = 'deal_playbooks'
              AND target_column.attname = 'id'
              AND cardinality(c.conkey) = 1
              AND cardinality(c.confkey) = 1;

            -- Idempotent canonical state: do not touch it, including its
            -- referential action, once exactly one canonical FK is present.
            IF matching_count = 1 AND canonical_count = 1 THEN
                RETURN;
            END IF;

            -- Remove only FKs with the exact intended catalog shape.  Other
            -- FKs on playbook_id (with another referent) are never selected.
            FOR constraint_name IN
                SELECT c.conname
                FROM pg_constraint AS c
                JOIN pg_class AS source_table
                  ON source_table.oid = c.conrelid
                JOIN pg_namespace AS source_schema
                  ON source_schema.oid = source_table.relnamespace
                JOIN pg_class AS target_table
                  ON target_table.oid = c.confrelid
                JOIN pg_namespace AS target_schema
                  ON target_schema.oid = target_table.relnamespace
                JOIN pg_attribute AS source_column
                  ON source_column.attrelid = c.conrelid
                 AND source_column.attnum = c.conkey[1]
                JOIN pg_attribute AS target_column
                  ON target_column.attrelid = c.confrelid
                 AND target_column.attnum = c.confkey[1]
                WHERE c.contype = 'f'
                  AND source_schema.nspname = 'public'
                  AND source_table.relname = 'deal_workflows'
                  AND source_column.attname = 'playbook_id'
                  AND target_schema.nspname = 'public'
                  AND target_table.relname = 'deal_playbooks'
                  AND target_column.attname = 'id'
                  AND cardinality(c.conkey) = 1
                  AND cardinality(c.confkey) = 1
            LOOP
                EXECUTE format(
                    'ALTER TABLE public.deal_workflows DROP CONSTRAINT %I',
                    constraint_name
                );
            END LOOP;

            ALTER TABLE public.deal_workflows
                ADD CONSTRAINT fk_deal_workflows_playbook_id
                FOREIGN KEY (playbook_id)
                REFERENCES public.deal_playbooks (id)
                ON DELETE SET NULL;
        END
        $$;
        """
    )


def downgrade() -> None:
    """Preserve the canonical FK; the historical drift is unknowable."""
    pass
