"""WI-2: the runtime role appends revisions but never edits or deletes them.

Runs against a live database chosen by ``DATABASE_URL`` (admin) and
``REALTOROS_RLS_DSN`` (runtime, NOBYPASSRLS). The matrix used to name only
``app.knowledge_revisions``, so ``public.knowledge_revisions`` fell through to
the default CRUD set and the apply restored the UPDATE/DELETE that 096 revoked.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import uuid
from pathlib import Path
from urllib.parse import urlparse

import psycopg2
import pytest
from psycopg2 import errors

from backend.scripts.init_runtime_privileges import (
    apply_privileges,
    verify_privileges,
)

TABLE = "public.knowledge_revisions"
ADMIN_ENV_VAR = "DATABASE_URL"
RLS_ENV_VAR = "REALTOROS_RLS_DSN"
PROJECT_ROOT = Path(__file__).resolve().parents[3]


def _dsn(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        pytest.fail(f"{name} is not set; the privilege contract needs a live database", pytrace=False)
    # The application DSN carries a SQLAlchemy driver suffix (…+asyncpg://); libpq
    # and psycopg2 only understand the plain scheme.
    return re.sub(r"^([a-z0-9]+)\+[a-z0-9]+://", r"\1://", value)


@pytest.fixture()
def admin():
    conn = psycopg2.connect(_dsn(ADMIN_ENV_VAR))
    conn.autocommit = True
    try:
        yield conn
    finally:
        conn.close()


@pytest.fixture()
def runtime():
    conn = psycopg2.connect(_dsn(RLS_ENV_VAR))
    conn.autocommit = False
    try:
        yield conn
    finally:
        conn.rollback()
        conn.close()


@pytest.fixture()
def role():
    """The runtime role name comes from the runtime DSN, never from the admin one."""
    return urlparse(_dsn(RLS_ENV_VAR)).username


def _has(admin, role: str, privilege: str) -> bool:
    with admin.cursor() as cur:
        cur.execute("SELECT has_table_privilege(%s, %s, %s)", (role, TABLE, privilege))
        return cur.fetchone()[0]


def _grant(admin, role: str, privilege: str) -> None:
    with admin.cursor() as cur:
        cur.execute(f'GRANT {privilege} ON {TABLE} TO "{role}"')


def _revoke(admin, role: str, privilege: str) -> None:
    with admin.cursor() as cur:
        cur.execute(f'REVOKE {privilege} ON {TABLE} FROM "{role}"')


def test_apply_revokes_previously_granted_update_and_delete(admin, role) -> None:
    _grant(admin, role, "UPDATE")
    _grant(admin, role, "DELETE")
    try:
        assert _has(admin, role, "UPDATE") and _has(admin, role, "DELETE")

        counts = apply_privileges(admin, role)

        assert counts["revoked"] >= 2, "apply did not revoke the extra privileges"
        assert not _has(admin, role, "UPDATE"), "apply left UPDATE on public.knowledge_revisions"
        assert not _has(admin, role, "DELETE"), "apply left DELETE on public.knowledge_revisions"
        assert _has(admin, role, "SELECT") and _has(admin, role, "INSERT")
        assert verify_privileges(admin, role) == []
    finally:
        _revoke(admin, role, "UPDATE")
        _revoke(admin, role, "DELETE")


def test_second_apply_changes_nothing(admin, role) -> None:
    apply_privileges(admin, role)
    second = apply_privileges(admin, role)
    assert second["missing_before"] == 0
    assert second["revoked"] == 0


@pytest.mark.parametrize("privilege", ["UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER"])
def test_verify_reports_each_forbidden_privilege(admin, role, privilege) -> None:
    _grant(admin, role, privilege)
    try:
        violations = verify_privileges(admin, role)
        assert f"{TABLE}:{privilege} (must be revoked)" in violations
    finally:
        _revoke(admin, role, privilege)
    assert verify_privileges(admin, role) == []


def test_automation_check_fails_when_update_is_granted(admin, role) -> None:
    _grant(admin, role, "UPDATE")
    try:
        result = subprocess.run(
            [sys.executable, "-m", "backend.scripts.run_automation_check", "--dsn", _dsn(RLS_ENV_VAR)],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            env={**os.environ, "PYTHONPATH": f"{PROJECT_ROOT / 'backend'}{os.pathsep}{PROJECT_ROOT}"},
        )
    finally:
        _revoke(admin, role, "UPDATE")
    combined = result.stdout + result.stderr
    assert "RESULT: FAILED ['privileges']" in combined, combined[-800:]
    assert f"{TABLE}:UPDATE" in combined


def test_runtime_appends_but_cannot_edit_or_delete(admin, runtime, role) -> None:
    tenant_id = uuid.uuid4()
    revision_id = f"wi2-{uuid.uuid4()}"
    with admin.cursor() as cur:
        cur.execute(
            "INSERT INTO public.tenants (tenant_id, name, tenant_type, status, version, created_at, updated_at)"
            " VALUES (%s::uuid, %s, 'AGENCY', 'ACTIVE', 1, now(), now())",
            (str(tenant_id), f"wi2-{tenant_id}"),
        )
    try:
        with runtime.cursor() as cur:
            cur.execute("SELECT set_config('app.current_tenant_id', %s, true)", (str(tenant_id),))
            cur.execute(
                "INSERT INTO public.knowledge_revisions"
                " (revision_id, revision_number, tenant_id, source_document_id)"
                " VALUES (%s, 1, %s::uuid, %s)",
                (revision_id, str(tenant_id), f"doc-{tenant_id}"),
            )
        runtime.commit()

        with runtime.cursor() as cur:
            cur.execute("SELECT set_config('app.current_tenant_id', %s, true)", (str(tenant_id),))
            with pytest.raises(errors.InsufficientPrivilege):
                cur.execute(
                    "UPDATE public.knowledge_revisions SET metadata = '{}' WHERE revision_id = %s",
                    (revision_id,),
                )
        runtime.rollback()

        with runtime.cursor() as cur:
            cur.execute("SELECT set_config('app.current_tenant_id', %s, true)", (str(tenant_id),))
            with pytest.raises(errors.InsufficientPrivilege):
                cur.execute("DELETE FROM public.knowledge_revisions WHERE revision_id = %s", (revision_id,))
        runtime.rollback()
    finally:
        with admin.cursor() as cur:
            cur.execute("DELETE FROM public.knowledge_revisions WHERE tenant_id = %s::uuid", (str(tenant_id),))
            cur.execute("DELETE FROM public.tenants WHERE tenant_id = %s::uuid", (str(tenant_id),))
