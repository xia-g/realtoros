"""Reproducible creation of ``compliance.company_organization_mapping`` (Phase 0.3).

Creates an explicit mapping between SaaS tenant identity
(``compliance.organization_profiles.organization_id``) and accounting/legal
company identity (``public.companies.id``).

The table is created EMPTY. No existing company/organization pair is inserted
automatically. Mapping provisioning is performed exclusively by the Platform
Operator CLI (``backend/scripts/manage_tenant_mappings.py``).

Revision ID: 065_create_company_organization_mapping
Revises: 064_bootstrap_knowledge_revisions
Create Date: 2026-11-11
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

# revision identifiers, used by Alembic.
revision: str = "065_create_company_organization_mapping"
down_revision: Union[str, Sequence[str], None] = "064_bootstrap_knowledge_revisions"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

#: Columns the application depends on (tenant → company mapping + audit).
_REQUIRED_COLUMNS = frozenset(
    {
        "id",
        "organization_id",
        "company_id",
        "status",
        "is_default",
        "created_at",
        "updated_at",
        "created_by",
    }
)

_DDL = """
CREATE TABLE compliance.company_organization_mapping (
    id                  UUID        NOT NULL DEFAULT gen_random_uuid(),
    organization_id     UUID        NOT NULL,
    company_id          UUID        NOT NULL,
    is_default          BOOLEAN     NOT NULL DEFAULT false,
    status              VARCHAR(20) NOT NULL DEFAULT 'active',
    revocation_reason   VARCHAR(500),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_by          VARCHAR(100),
    revoked_by          VARCHAR(100),
    revoked_at          TIMESTAMPTZ,
    CONSTRAINT pk_company_organization_mapping PRIMARY KEY (id),
    CONSTRAINT fk_mapping_organization
        FOREIGN KEY (organization_id)
        REFERENCES compliance.organization_profiles(organization_id)
        ON DELETE RESTRICT,
    CONSTRAINT fk_mapping_company
        FOREIGN KEY (company_id)
        REFERENCES public.companies(id)
        ON DELETE RESTRICT,
    CONSTRAINT ck_mapping_status
        CHECK (status IN ('active', 'revoked')),
    CONSTRAINT ck_mapping_revoked_consistency
        CHECK (
            (status = 'active' AND revoked_at IS NULL AND revoked_by IS NULL)
            OR (status = 'revoked' AND revoked_at IS NOT NULL)
        )
)
"""

_INDEXES = (
    #: One company → at most one active tenant mapping (uq_comm_active_company).
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_comm_active_company "
    "ON compliance.company_organization_mapping (company_id) "
    "WHERE status = 'active'",
    #: One tenant → at most one active default company (uq_comm_active_default_org).
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_comm_active_default_org "
    "ON compliance.company_organization_mapping (organization_id) "
    "WHERE status = 'active' AND is_default = true",
    #: Active tenant/company pair must be unique (uq_comm_active_org_company).
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_comm_active_org_company "
    "ON compliance.company_organization_mapping (organization_id, company_id) "
    "WHERE status = 'active'",
    #: Query support for tenant resolution.
    "CREATE INDEX IF NOT EXISTS idx_mapping_org_active "
    "ON compliance.company_organization_mapping (organization_id, status) "
    "WHERE status = 'active'",
    #: Query support for company resolution.
    "CREATE INDEX IF NOT EXISTS idx_mapping_company_active "
    "ON compliance.company_organization_mapping (company_id, status) "
    "WHERE status = 'active'",
)


def upgrade() -> None:
    inspector = inspect(op.get_bind())
    schema = "compliance"
    table = "company_organization_mapping"

    # Ensure the compliance schema exists (idempotent).
    op.execute(sa.text(f"CREATE SCHEMA IF NOT EXISTS {schema}"))

    if inspector.has_table(table, schema=schema):
        existing = {c["name"] for c in inspector.get_columns(table, schema=schema)}
        missing = sorted(_REQUIRED_COLUMNS - existing)
        if missing:
            raise RuntimeError(
                f"{schema}.{table} exists but is missing required columns: "
                f"{missing}. Refusing to continue; reconcile schema manually."
            )
        return

    op.execute(sa.text(_DDL))

    for statement in _INDEXES:
        op.execute(sa.text(statement))


def downgrade() -> None:
    # No-op by design: the mapping table is provisioned by the Platform
    # Operator and may contain audit-relevant records. Dropping it would
    # destroy mapping history. The table can be dropped manually after
    # owner review and data preservation.
    pass
