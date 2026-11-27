"""001_canonical_schema_baseline

Revision ID: 001_canonical_schema_baseline
Revises: 
Create Date: 2026-11-23 12:28:00.000000

Clean Target-State Canonical Database Bootstrap for REALTOROS.
Derived from approved Package C (C10 + ADR-P0.6-C-001..008).
"""
import re
from pathlib import Path
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = '001_canonical_schema_baseline'
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _split_statements(sql: str) -> list[str]:
    """Split a psql-style DDL file into single statements.

    Respects $$/$tag$-dollar-quoted bodies and '...' literals, and strips
    -- comments outside them, so each statement is safe for exec_driver_sql
    under asyncpg (one prepared statement = one command).
    """
    statements: list[str] = []
    current: list[str] = []
    dollar_tag: str | None = None  # e.g. '$$' or '$rls_parity$'
    in_quote = False
    i, n = 0, len(sql)
    while i < n:
        if dollar_tag is None and not in_quote and sql[i:i + 2] == '--':
            j = sql.find('\n', i)
            i = n if j == -1 else j
            continue
        if not in_quote and (sql[i] == '$' or dollar_tag is not None):
            if dollar_tag is None:
                if sql[i:i + 2] == '$$':
                    dollar_tag = '$$'
                else:
                    m = re.match(r'\$[A-Za-z_][A-Za-z_0-9]*\$', sql[i:])
                    dollar_tag = m.group(0) if m else None
                if dollar_tag is None:
                    current.append('$')
                    i += 1
                    continue
                current.append(dollar_tag)
                i += len(dollar_tag)
                continue
            elif sql[i:i + len(dollar_tag)] == dollar_tag:
                current.append(dollar_tag)
                i += len(dollar_tag)
                dollar_tag = None
                continue
        ch = sql[i]
        if ch == "'" and dollar_tag is None:
            in_quote = not in_quote
        if ch == ';' and dollar_tag is None and not in_quote:
            statement = ''.join(current).strip()
            if statement:
                statements.append(statement)
            current = []
            i += 1
            continue
        current.append(ch)
        i += 1
    statement = ''.join(current).strip()
    if statement:
        statements.append(statement)
    return statements


def upgrade() -> None:
    ddl_file = Path(__file__).resolve().parents[1] / 'ddl' / 'canonical_schema_bootstrap.sql'
    if not ddl_file.is_file():
        raise RuntimeError(f'canonical bootstrap DDL not found: {ddl_file}')

    statements = _split_statements(ddl_file.read_text(encoding='utf-8'))
    conn = op.get_bind()
    for statement in statements:
        conn.exec_driver_sql(statement)


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(sa.text("DROP SCHEMA IF EXISTS app CASCADE;"))
    conn.execute(sa.text("DROP SCHEMA IF EXISTS audit CASCADE;"))
    conn.execute(sa.text("DROP SCHEMA IF EXISTS outbox CASCADE;"))
    conn.execute(sa.text("DROP SCHEMA IF EXISTS analytics CASCADE;"))
