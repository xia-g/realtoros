"""001_canonical_schema_baseline

Revision ID: 001_canonical_schema_baseline
Revises: 
Create Date: 2026-11-23 12:28:00.000000

Clean Target-State Canonical Database Bootstrap for REALTOROS.
Derived from approved Package C (C10 + ADR-P0.6-C-001..008).
"""
import os
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = '001_canonical_schema_baseline'
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    ddl_path = os.path.join(os.path.dirname(__file__), '..', 'ddl', 'canonical_schema_bootstrap.sql')
    if not os.path.exists(ddl_path):
        # Fallback relative to repo root
        ddl_path = '/home/xiag/real-estate-os/backend/migrations/ddl/canonical_schema_bootstrap.sql'
    
    with open(ddl_path, 'r', encoding='utf-8') as f:
        ddl_sql = f.read()

    # Execute canonical DDL
    conn = op.get_bind()
    conn.execute(sa.text(ddl_sql))


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(sa.text("DROP SCHEMA IF EXISTS app CASCADE;"))
    conn.execute(sa.text("DROP SCHEMA IF EXISTS audit CASCADE;"))
    conn.execute(sa.text("DROP SCHEMA IF EXISTS outbox CASCADE;"))
    conn.execute(sa.text("DROP SCHEMA IF EXISTS analytics CASCADE;"))
