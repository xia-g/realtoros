"""S3-04 — additive canonical storage columns on ``document_intake``.

Revision ID: 058_document_storage_columns
Revises: 057_notification_delivery
Create Date: 2026-08-15

Why this migration exists (S3-04 + Freeze FD-01): the canonical binary
storage identity moves from the legacy ``storage_uri`` local-path column to a
split-column model:

    storage_provider      -- 'local' | 's3'  (None = pre-S3 legacy row)
    storage_bucket        -- NULL for local, bucket name for s3
    storage_key           -- NULL for local, object key for s3
    storage_version_id    -- nullable S3 versioning handle
    checksum_sha256       -- SHA-256 of the object bytes (FD-01)

``storage_uri`` is retained UNCHANGED (legacy-only, FD-01). This migration is
strictly ADDITIVE and NON-DESTRUCTIVE:

- All new columns are NULLABLE. Existing local rows keep ``storage_uri`` set
  and the new columns NULL (legacy reads unaffected).
- No existing column is dropped, renamed, or type-changed.
- No index/constraint is added that would block writes on legacy rows.

Idempotent (remediation pattern from 044/052/057): each ``add_column`` is
guarded by an inspector check, so re-running on a partially-applied database is
safe. The downgrade drops the added columns (guarded — only if present).

NOTE: this migration is prepared and committed but the operator MUST apply it
explicitly (``alembic upgrade head``) against the target database. It is NOT
auto-applied by the application. Rolling it back (downgrade) only removes the
new nullable columns and leaves ``storage_uri`` intact.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect

# revision identifiers, used by Alembic.
revision: str = "058_document_storage_columns"
down_revision: Union[str, Sequence[str], None] = "057_notification_delivery"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "document_intake"

#: New additive canonical storage columns (FD-01). All NULLABLE.
STORAGE_COLUMNS: dict[str, sa.types.TypeEngine] = {
    "storage_provider": sa.String(16),
    "storage_bucket": sa.String(255),
    "storage_key": sa.Text(),
    "storage_version_id": sa.String(255),
    "checksum_sha256": sa.String(64),
}


def _existing_columns(bind) -> set[str]:
    return {c["name"] for c in inspect(bind).get_columns(TABLE)}


def upgrade() -> None:
    bind = op.get_bind()
    existing = _existing_columns(bind)
    for name, col_type in STORAGE_COLUMNS.items():
        if name not in existing:
            op.add_column(TABLE, sa.Column(name, col_type, nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    existing = _existing_columns(bind)
    for name in reversed(list(STORAGE_COLUMNS.keys())):
        if name in existing:
            op.drop_column(TABLE, name)
