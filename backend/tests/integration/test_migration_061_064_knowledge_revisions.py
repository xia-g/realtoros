"""Migration 061/064 contract on a disposable PostgreSQL cluster.

Requires ``REALTOROS_DISPOSABLE_DSN`` (unix socket under /tmp) and the matching
``REALTOROS_DISPOSABLE_DATA_DIR``; the module builds the Alembic guard env from
those values. Tests are synchronous: ``env.py`` runs ``asyncio.run`` internally.
"""

from __future__ import annotations

import os
from urllib.parse import parse_qs, urlparse

import pytest

DSN = os.environ.get("REALTOROS_DISPOSABLE_DSN", "").strip()
pytestmark = pytest.mark.skipif(not DSN, reason="REALTOROS_DISPOSABLE_DSN is not set")

EXPECTED_COLUMNS = {
    "revision_id",
    "revision_number",
    "source_document_id",
    "processing_job_id",
    "created_at",
    "snapshot_graph",
    "snapshot_provenance",
    "snapshot_explanation",
    "explanation",
    "metadata",
}

COMPATIBLE_TABLE = """
CREATE TABLE public.knowledge_revisions (
    revision_id text NOT NULL,
    revision_number integer NOT NULL,
    source_document_id text NOT NULL,
    processing_job_id text,
    created_at timestamp without time zone,
    snapshot_graph jsonb NOT NULL DEFAULT '{}'::jsonb,
    snapshot_provenance jsonb,
    snapshot_explanation jsonb,
    explanation jsonb,
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
    CONSTRAINT knowledge_revisions_pkey PRIMARY KEY (revision_id)
)
"""


def _parts():
    parsed = urlparse(DSN)
    host = (parse_qs(parsed.query).get("host") or [""])[0]
    port = (parse_qs(parsed.query).get("port") or [""])[0]
    db = parsed.path.lstrip("/")
    return parsed, host, port, db


@pytest.fixture(scope="module", autouse=True)
def alembic_env():
    parsed, host, port, db = _parts()
    assert host.startswith("/tmp/hermes-pg-"), f"not a temp socket: {host!r}"
    assert os.environ.get("REALTOROS_DISPOSABLE_DATA_DIR", "").startswith("/tmp/hermes-pg-")
    saved = {
        k: os.environ.get(k)
        for k in (
            "ALEMBIC_DATABASE_URL",
            "ALEMBIC_ALLOW_DB",
            "ALEMBIC_ALLOW_PORT",
            "ALEMBIC_ALLOW_SOCKET_DIR",
            "ALEMBIC_EXPECT_DATA_DIR",
        )
    }
    root = os.environ["REALTOROS_DISPOSABLE_DATA_DIR"]
    os.environ.update(
        ALEMBIC_DATABASE_URL=DSN,
        ALEMBIC_ALLOW_DB=db,
        ALEMBIC_ALLOW_PORT=port,
        ALEMBIC_ALLOW_SOCKET_DIR=os.path.dirname(host),
        ALEMBIC_EXPECT_DATA_DIR=root,
    )
    yield
    for key, value in saved.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value


def _config():
    from alembic.config import Config

    repo = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    cfg = Config(os.path.join(repo, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(repo, "backend", "migrations"))
    return cfg


def _upgrade(target: str = "head"):
    from alembic import command

    command.upgrade(_config(), target)


def _downgrade(target: str):
    from alembic import command

    command.downgrade(_config(), target)


def _sql(sql: str):
    """Run DDL/DML on the disposable DB (sync psycopg2 via SQLAlchemy)."""
    import sqlalchemy as sa

    parsed, host, port, db = _parts()
    url = f"postgresql+psycopg2://postgres@/{db}?host={host}&port={port}"
    engine = sa.create_engine(url)
    try:
        with engine.begin() as conn:
            result = conn.execute(sa.text(sql))
            return result.fetchall() if result.returns_rows else []
    finally:
        engine.dispose()


def _reset_schema():
    """Wipe every non-system schema so each case starts from base."""
    _sql(
        """
        DO $$
        DECLARE s text;
        BEGIN
            FOR s IN
                SELECT nspname FROM pg_namespace
                WHERE nspname NOT IN ('pg_catalog', 'information_schema', 'public')
                  AND nspname NOT LIKE 'pg\_%'
            LOOP
                EXECUTE 'DROP SCHEMA ' || quote_ident(s) || ' CASCADE';
            END LOOP;
            DROP SCHEMA IF EXISTS public CASCADE;
        END $$;
        """
    )
    _sql("CREATE SCHEMA public")


def _version():
    rows = _sql("SELECT version_num FROM alembic_version")
    return rows[0][0] if rows else None


def _columns():
    rows = _sql(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema='public' AND table_name='knowledge_revisions'"
    )
    return {r[0] for r in rows}


def _constraints():
    return {
        r[0]
        for r in _sql(
            "SELECT conname FROM pg_constraint "
            "WHERE conrelid='public.knowledge_revisions'::regclass"
        )
    }


def _indexes():
    return {
        r[0]
        for r in _sql(
            "SELECT indexname FROM pg_indexes "
            "WHERE schemaname='public' AND tablename='knowledge_revisions'"
        )
    }


class TestCleanInstall:
    def test_empty_database_reaches_head_with_table(self):
        _reset_schema()
        _upgrade("head")

        assert _version() == "064_bootstrap_knowledge_revisions"
        assert _columns() == EXPECTED_COLUMNS
        assert "knowledge_revisions_pkey" in _constraints()
        assert "uq_knowledge_revisions_source_document_revision_number" in _constraints()
        assert {"idx_kr_source_doc", "idx_kr_created_at"} <= _indexes()

    def test_single_head(self):
        from alembic import command
        from alembic.script import ScriptDirectory

        script = ScriptDirectory.from_config(_config())
        assert script.get_heads() == ["064_bootstrap_knowledge_revisions"]


class TestExistingTable:
    def test_compatible_table_is_verified_not_altered(self):
        _reset_schema()
        _upgrade("060_normalize_deal_workflow_playbook_fk")
        _sql(COMPATIBLE_TABLE)
        _upgrade("head")

        assert _version() == "064_bootstrap_knowledge_revisions"
        assert _columns() == EXPECTED_COLUMNS
        assert "uq_knowledge_revisions_source_document_revision_number" in _constraints()

    def test_duplicates_block_the_constraint(self):
        from alembic.util import CommandError

        _reset_schema()
        _upgrade("060_normalize_deal_workflow_playbook_fk")
        _sql(COMPATIBLE_TABLE)
        _sql(
            "INSERT INTO public.knowledge_revisions (revision_id, revision_number, source_document_id) "
            "VALUES ('r1', 1, 'doc-1'), ('r2', 1, 'doc-1')"
        )
        with pytest.raises((CommandError, Exception)) as exc:
            _upgrade("head")
        assert "duplicate" in str(exc.value).lower()

    def test_incompatible_table_fails_loudly(self):
        _reset_schema()
        _upgrade("060_normalize_deal_workflow_playbook_fk")
        _sql(
            "CREATE TABLE public.knowledge_revisions ("
            " revision_id text NOT NULL PRIMARY KEY,"
            " revision_number text NOT NULL,"  # wrong type on purpose
            " source_document_id text NOT NULL)"
        )
        with pytest.raises(Exception) as exc:
            _upgrade("head")
        message = str(exc.value).lower()
        assert "knowledge_revisions" in message
        assert "incompatible" in message or "missing columns" in message, message


class TestDowngrade:
    def test_downgrade_keeps_data(self):
        _reset_schema()
        _upgrade("head")
        _sql(
            "INSERT INTO public.knowledge_revisions (revision_id, revision_number, source_document_id) "
            "VALUES ('keep-me', 1, 'doc-1')"
        )
        _downgrade("063_create_accounting_document_intake")

        assert _version() == "063_create_accounting_document_intake"
        assert _columns() == EXPECTED_COLUMNS, "downgrade must not drop the table"
        rows = _sql("SELECT count(*) FROM public.knowledge_revisions")
        assert rows[0][0] == 1, "downgrade must not delete knowledge revisions"
