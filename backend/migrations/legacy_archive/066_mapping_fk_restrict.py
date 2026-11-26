"""Corrective: mapping audit FKs become ON DELETE RESTRICT (Phase 0.3 remediation).

``065_create_company_organization_mapping`` originally declared both foreign
keys with ``ON DELETE CASCADE``. That silently erased tenant→company audit
history whenever a parent company or organization profile was deleted, which
contradicts the append-only audit contract of the mapping table.

This revision converts both constraints to ``ON DELETE RESTRICT``. It is
idempotent: constraints are dropped with ``IF EXISTS`` and re-added only when
the existing definition does not already use RESTRICT.

Fresh installs that already run 065 with the corrected DDL reach this revision
as a no-op; databases that applied the original 065 are repaired here. No data
is touched and no unrelated constraint or index is altered.

Revision ID: 066_mapping_fk_restrict
Revises: 065_create_company_organization_mapping
Create Date: 2026-11-11
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "066_mapping_fk_restrict"
down_revision: Union[str, Sequence[str], None] = "065_create_company_organization_mapping"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "compliance.company_organization_mapping"

#: (constraint name, column, referenced table/column)
_FKS = (
    ("fk_mapping_organization", "organization_id",
     "compliance.organization_profiles(organization_id)"),
    ("fk_mapping_company", "company_id",
     "public.companies(id)"),
)


def _current_delete_action(bind, name: str) -> str | None:
    """Return the ON DELETE action of a constraint ('a','r','c','n') or None."""
    row = bind.execute(
        sa.text(
            """
            SELECT con.confdeltype
              FROM pg_constraint con
             WHERE con.conname = :name
               AND con.conrelid = 'compliance.company_organization_mapping'::regclass
               AND con.contype = 'f'
            """
        ),
        {"name": name},
    ).scalar()
    return row


def upgrade() -> None:
    bind = op.get_bind()

    for name, column, target in _FKS:
        # 'r' = RESTRICT. Anything else (notably 'c' = CASCADE) is corrected.
        if _current_delete_action(bind, name) == "r":
            continue
        op.execute(sa.text(f"ALTER TABLE {TABLE} DROP CONSTRAINT IF EXISTS {name}"))
        op.execute(
            sa.text(
                f"ALTER TABLE {TABLE} "
                f"ADD CONSTRAINT {name} FOREIGN KEY ({column}) "
                f"REFERENCES {target} ON DELETE RESTRICT"
            )
        )


def downgrade() -> None:
    # Intentionally a no-op: restoring CASCADE would re-introduce silent audit
    # history loss. Reverting requires an explicit owner decision.
    pass
