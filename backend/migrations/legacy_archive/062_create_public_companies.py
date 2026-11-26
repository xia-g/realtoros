"""Reproducible creation of ``public.companies`` (Stage 1, Gate B).

Context
-------
``public.companies`` was never created by a migration. The only definition lived
inside an HTTP handler: ``CREATE TABLE IF NOT EXISTS public.companies`` executed
on every ``GET /companies`` (``backend/api/routes/companies.py``). That made a
clean install depend on calling an endpoint and let the endpoint mutate schema.

This migration makes the table reproducible from version-controlled artifacts.
The DDL mirrors the production table, captured from ``information_schema`` as
metadata only (2026-10-21): 19 columns, ``pk_companies(id)``. No business rows
were read.

Existing installations already have the table, so ``upgrade`` verifies the
required columns instead of blindly skipping, and ``downgrade`` is a no-op —
the table predates alembic history and holds business data.

Revision ID: 062_create_public_companies
Revises: 061_unique_knowledge_revision_number
Create Date: 2026-10-21
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision: str = "062_create_public_companies"
down_revision: Union[str, Sequence[str], None] = "061_unique_knowledge_revision_number"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


#: Columns the application depends on (tenant mapping + company settings).
_REQUIRED_COLUMNS = frozenset(
    {
        "id",
        "name",
        "inn",
        "kpp",
        "ogrn",
        "tax_regime",
        "is_active",
        "created_at",
        "updated_at",
    }
)

_DDL = """
CREATE TABLE public.companies (
    id              UUID            NOT NULL DEFAULT gen_random_uuid(),
    name            VARCHAR(200)    NOT NULL DEFAULT '',
    inn             VARCHAR(12)     NOT NULL DEFAULT '',
    kpp             VARCHAR(9)      NOT NULL DEFAULT '',
    ogrn            VARCHAR(15)     NOT NULL DEFAULT '',
    legal_address   TEXT            NOT NULL DEFAULT '',
    actual_address  TEXT            NOT NULL DEFAULT '',
    okved           VARCHAR(20)     NOT NULL DEFAULT '',
    bank_name       VARCHAR(200)    NOT NULL DEFAULT '',
    bank_bik        VARCHAR(9)      NOT NULL DEFAULT '',
    bank_account    VARCHAR(20)     NOT NULL DEFAULT '',
    phone           VARCHAR(20)     NOT NULL DEFAULT '',
    email           VARCHAR(100)    NOT NULL DEFAULT '',
    ceo_name        VARCHAR(200)    NOT NULL DEFAULT '',
    ceo_position    VARCHAR(200)    NOT NULL DEFAULT '',
    tax_regime      VARCHAR(100)    NOT NULL DEFAULT 'usn_income',
    is_active       BOOLEAN         NOT NULL DEFAULT true,
    created_at      TIMESTAMPTZ     NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ     NOT NULL DEFAULT now(),
    CONSTRAINT pk_companies PRIMARY KEY (id)
)
"""


def upgrade() -> None:
    inspector = inspect(op.get_bind())
    if inspector.has_table("companies", schema="public"):
        existing = {c["name"] for c in inspector.get_columns("companies", schema="public")}
        missing = sorted(_REQUIRED_COLUMNS - existing)
        if missing:
            raise RuntimeError(
                "public.companies exists but is missing required columns: "
                f"{missing}. Refusing to continue; reconcile schema manually."
            )
        return
    op.execute(sa.text(_DDL))


def downgrade() -> None:
    # No-op by design: the table predates alembic-managed history on every
    # existing environment and holds business data. Dropping it here would be
    # destructive (same policy as migration 048 for public.document_intake).
    pass
