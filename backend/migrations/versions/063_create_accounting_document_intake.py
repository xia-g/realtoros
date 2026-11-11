"""Reproducible creation of ``accounting.document_intake`` (Stage 1, Gate A/C).

Context
-------
``accounting.document_intake`` is the accounting-side intake record written by
the document dual-write path and read by promote/resolve/projection services.
It was historically created out-of-band on production: no migration, bootstrap
script or ORM metadata ever created it (documented in migration 044).

Gate A approved model **C (adapter-bridge)**: both intake tables remain, each
with an explicit owner for its status vocabulary. This migration only makes the
accounting table reproducible; it does not move data, does not drop the legacy
table and does not unify status vocabularies.

DDL mirrors production, captured from ``information_schema`` / ``pg_indexes`` /
``pg_constraint`` as metadata only (2026-10-21): 18 columns, ``pk_document_intake(id)``,
indexes ``idx_di_company``, ``idx_di_created``, ``idx_di_hash``.

Revision ID: 063_create_accounting_document_intake
Revises: 062_create_public_companies
Create Date: 2026-10-21
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision: str = "063_create_accounting_document_intake"
down_revision: Union[str, Sequence[str], None] = "062_create_public_companies"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


#: Columns the application reads/writes (P0 job ownership, promote, projection).
_REQUIRED_COLUMNS = frozenset(
    {
        "id",
        "company_id",
        "file_name",
        "file_hash",
        "file_size",
        "classification",
        "confidence",
        "status",
        "extracted_fields",
        "final_type",
        "created_at",
    }
)

_DDL = """
CREATE TABLE accounting.document_intake (
    id                      UUID            NOT NULL DEFAULT gen_random_uuid(),
    company_id              UUID            NOT NULL,
    file_name               VARCHAR(255)    NOT NULL,
    file_hash               VARCHAR(64)     NOT NULL,
    file_size               BIGINT          NOT NULL DEFAULT 0,
    mime_type               VARCHAR(100)    NOT NULL DEFAULT '',
    classification          VARCHAR(50)     NOT NULL DEFAULT 'other',
    confidence              REAL            NOT NULL DEFAULT 0,
    extracted_text          TEXT            NOT NULL DEFAULT '',
    extracted_fields        JSONB           NOT NULL DEFAULT '{}'::jsonb,
    events_created          INTEGER         NOT NULL DEFAULT 0,
    obligations_created     INTEGER         NOT NULL DEFAULT 0,
    warnings                TEXT[]          NOT NULL DEFAULT '{}'::text[],
    status                  VARCHAR(20)     NOT NULL DEFAULT 'processed',
    created_at              TIMESTAMPTZ     NOT NULL DEFAULT now(),
    final_type              VARCHAR(50)     NULL DEFAULT '',
    promoted_deal_id        UUID            NULL,
    confidence_auto_promoted BOOLEAN        NULL DEFAULT false,
    CONSTRAINT pk_document_intake PRIMARY KEY (id)
)
"""

_INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_di_company ON accounting.document_intake (company_id)",
    "CREATE INDEX IF NOT EXISTS idx_di_created ON accounting.document_intake (created_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_di_hash ON accounting.document_intake (file_hash)",
)


def upgrade() -> None:
    inspector = inspect(op.get_bind())
    exists = inspector.has_table("document_intake", schema="accounting")
    if exists:
        current = {c["name"] for c in inspector.get_columns("document_intake", schema="accounting")}
        missing = sorted(_REQUIRED_COLUMNS - current)
        if missing:
            raise RuntimeError(
                "accounting.document_intake exists but is missing required columns: "
                f"{missing}. Refusing to continue; reconcile schema manually."
            )
    else:
        op.execute(sa.text(_DDL))
    for statement in _INDEXES:
        op.execute(sa.text(statement))


def downgrade() -> None:
    # No-op by design: out-of-band production data predates alembic; dropping the
    # table (or its indexes) would risk data loss on existing installations.
    pass
