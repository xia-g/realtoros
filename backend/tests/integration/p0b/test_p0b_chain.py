"""P0B chain acceptance on a disposable database (§15.1-§15.6).

Builds a fresh database from canonical bootstrap + 091..097, applies the chain
098 -> 098B -> 099 -> 100 -> 101, re-applies it (idempotency), checks the four
definer roles, proves accounting is untouched, and exercises the 098B rollback
on a fully and a partially applied state.

Run with a superuser psql available:
    python3 -m pytest backend/tests/integration/p0b/test_p0b_chain.py -q
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import urllib.parse
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
DDL = ROOT / "backend" / "migrations" / "ddl"
DB = os.environ.get("P0B_TEST_DB", "p0b_chain_test")

BASELINE_DEF = (
    "FOREIGN KEY (ledger_entry_id) REFERENCES app.ledger_entries(ledger_entry_id) "
    "ON DELETE RESTRICT"
)


def pg_flags() -> list[str]:
    """Connection flags from DATABASE_URL — a bare psql would use the unix socket
    and land on whichever cluster happens to listen there (2026-12-08 incident)."""
    raw = os.environ.get("DATABASE_URL")
    if not raw:
        return []
    parsed = urllib.parse.urlparse(raw.replace("+asyncpg", "", 1))
    flags: list[str] = []
    if parsed.hostname:
        flags += ["-h", parsed.hostname]
    if parsed.port:
        flags += ["-p", str(parsed.port)]
    if parsed.username:
        flags += ["-U", parsed.username]
    return flags


def psql(db: str, *args: str, sql: str | None = None, check: bool = True):
    cmd = ["psql", "-X", "-q", "-At", "-v", "ON_ERROR_STOP=1", *pg_flags(), "-d", db, *args]
    if sql is not None:
        cmd += ["-c", sql]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if check and res.returncode != 0:
        raise AssertionError(f"psql failed: {' '.join(cmd)}\n{res.stderr}\n{res.stdout}")
    return res


def q(db: str, sql: str) -> str:
    return psql(db, sql=sql).stdout.strip()


def apply(db: str, name: str, *vars_: str) -> str:
    cmd = ["psql", "-X", "-q", "-v", "ON_ERROR_STOP=1", "--single-transaction", *pg_flags(), "-d", db]
    for v in vars_:
        cmd += ["-v", v]
    cmd += ["-f", str(DDL / name)]
    res = subprocess.run(cmd, capture_output=True, text=True)
    assert res.returncode == 0, f"{name} failed:\n{res.stderr[-3000:]}"
    assert "RESULT: OK" in res.stdout, f"{name} printed no RESULT: OK:\n{res.stdout[-1000:]}"
    return res.stdout + res.stderr


def runtime_role() -> str:
    return q(DB, "select rolname from pg_roles where rolname like '%\\_rls' "
                 "and rolname not like 'p0c2%' and rolname not like '%definer%' limit 1")


@pytest.fixture(scope="module")
def chain_db():
    subprocess.run(["dropdb", "--if-exists", *pg_flags(), DB], check=True)
    subprocess.run(["createdb", *pg_flags(), DB], check=True)
    psql(DB, *["-f", str(DDL / "canonical_schema_bootstrap.sql")])
    rt = runtime_role()
    assert rt, "runtime role is not provisioned on this cluster"
    for name in ["090_outbox_definer_role.sql",
                 *sorted(p.name for p in DDL.glob("09[1-7]_*.sql"))]:
        psql(DB, "-v", f"runtime_role={rt}", "-f", str(DDL / name))

    # WI-2 sits between 097 and 098 in the approved sequence (§5). It derives the
    # runtime matrix from the catalog, so it must run on the live schema.
    import urllib.parse as _u
    _a = _u.urlparse(os.environ["DATABASE_URL"])
    admin_dsn = _a._replace(
        scheme=_a.scheme.replace("+asyncpg", "").replace("+psycopg2", "").replace("+psycopg", ""),
        path=f"/{DB}").geturl()
    wi2 = subprocess.run(
        [sys.executable, "-m", "backend.scripts.init_runtime_privileges",
         "--admin-dsn", admin_dsn, "--runtime-role", rt, "--json"],
        capture_output=True, text=True, cwd=str(ROOT))
    assert wi2.returncode == 0, f"WI-2 failed:\n{wi2.stderr[-2000:]}"

    def accounting_snapshot() -> str:
        return q(DB, """
            select coalesce(string_agg(relname || ':' || relacl::text, ',' order by relname), '')
              from pg_class c join pg_namespace n on n.oid = c.relnamespace
             where n.nspname = 'accounting' and c.relkind in ('r','p','S')
        """)

    before = accounting_snapshot()
    apply(DB, "098_p0b_ledger_integrity_and_preauth_ddl.sql", f"runtime_role={rt}")
    apply(DB, "098B_p0b_ledger_structural_integrity.sql", f"runtime_role={rt}",
          "artifact_verified=1", f"artifact_database={DB}")
    apply(DB, "099_p0b_definer_ownership.sql", f"runtime_role={rt}")
    apply(DB, "100_p0b_identity_rls.sql", f"runtime_role={rt}")
    apply(DB, "101_p0b_runtime_acl.sql", f"runtime_role={rt}")

    yield {"rt": rt, "accounting_before": before, "accounting_after": accounting_snapshot()}
    subprocess.run(["dropdb", "--if-exists", *pg_flags(), DB], check=False)


def test_chain_objects_exist(chain_db):
    assert q(DB, "select conname from pg_constraint where conrelid='app.posting_legs'::regclass "
                 "and conname='fk_posting_legs_entry_tenant'") == "fk_posting_legs_entry_tenant"
    assert q(DB, "select confdeltype from pg_constraint where conname='fk_posting_legs_entry_tenant'") == "r"
    assert q(DB, "select array_length(confkey,1) from pg_constraint "
                 "where conname='fk_posting_legs_entry_tenant'") == "2"
    assert q(DB, "select convalidated from pg_constraint "
                 "where conname='fk_posting_legs_entry_tenant'") == "t"
    assert q(DB, "select count(*) from pg_constraint where conrelid='app.posting_legs'::regclass "
                 "and conname='posting_legs_ledger_entry_id_fkey'") == "0"
    assert q(DB, "select count(*) from pg_trigger where tgname like 'trg_verify_ledger_complete%'") == "2"
    assert q(DB, "select prosrc is not null from pg_proc "
                 "where oid='app.fn_verify_ledger_complete()'::regprocedure") == "t"


def test_function_body_matches_reference(chain_db):
    sys.path.insert(0, str(ROOT / "backend" / "scripts"))
    from fn_body_fingerprint import fingerprint

    manifest = json.loads((DDL / "098B_reference_manifest.json").read_text())
    body = (DDL / manifest["fn_body_file"]).read_text(newline="")
    prosrc = psql(DB, sql="select prosrc from pg_proc "
                          "where oid='app.fn_verify_ledger_complete()'::regprocedure").stdout
    assert fingerprint(body)[0] == fingerprint(prosrc)[0] == manifest["fn_body_fingerprint_sha256"]


def test_reapply_is_idempotent(chain_db):
    rt = chain_db["rt"]
    out = apply(DB, "098_p0b_ledger_integrity_and_preauth_ddl.sql", f"runtime_role={rt}")
    out = apply(DB, "098B_p0b_ledger_structural_integrity.sql", f"runtime_role={rt}",
                "artifact_verified=1", f"artifact_database={DB}")
    assert "SKIP: uq_ledger_entries_id_tenant exists" in out
    assert "SKIP: identical" in out
    apply(DB, "099_p0b_definer_ownership.sql", f"runtime_role={rt}")
    apply(DB, "100_p0b_identity_rls.sql", f"runtime_role={rt}")
    apply(DB, "101_p0b_runtime_acl.sql", f"runtime_role={rt}")


def test_four_definer_roles(chain_db):
    rt = chain_db["rt"]
    rows = q(DB, f"""
        select rolname || ':' || rolbypassrls || ':' || rolcanlogin || ':' || rolinherit
          from pg_roles
         where rolname in ('{rt}_tenant_status_definer', '{rt}_login_membership_definer',
                           '{rt}_session_context_definer', '{rt}_trigger_guard_definer')
         order by 1
    """).splitlines()
    assert len(rows) == 4, rows
    attrs = dict((r.split(":")[0], r.split(":")[1:]) for r in rows)
    assert attrs[f"{rt}_tenant_status_definer"] == ["true", "false", "false"]
    for role in (f"{rt}_login_membership_definer", f"{rt}_session_context_definer",
                 f"{rt}_trigger_guard_definer"):
        assert attrs[role] == ["false", "false", "false"], role

    # No membership in either direction.
    assert q(DB, f"select count(*) from pg_auth_members m where "
                 f"pg_get_userbyid(m.member) like '{rt}%definer' or "
                 f"pg_get_userbyid(m.roleid) like '{rt}%definer'") == "0"

    # Table rights: tenants SELECT only; membership role two tables; nothing else.
    # information_schema.role_table_grants hides grants of foreign roles; assert
    # through aclexplode instead.
    assert q(DB, f"""
        select count(*) from pg_class c, aclexplode(c.relacl) a
         where c.oid = 'public.tenants'::regclass
           and a.grantee = '{rt}_tenant_status_definer'::regrole
    """) == "1"
    assert q(DB, f"""
        select count(*) from pg_class c, aclexplode(c.relacl) a
         where c.oid = 'public.organization_members'::regclass
           and a.grantee = '{rt}_login_membership_definer'::regrole
    """) == "1"
    assert q(DB, f"select has_table_privilege('{rt}_login_membership_definer', "
                 f"'public.organization_members','SELECT')") == "t"
    assert q(DB, f"select has_table_privilege('{rt}_login_membership_definer', "
                 f"'app.organizations','SELECT')") == "t"
    assert q(DB, f"select has_table_privilege('{rt}_login_membership_definer', "
                 f"'public.tenants','SELECT')") == "f"

    # Per-role policies: exactly one role each, SELECT, permissive, USING (true).
    pols = q(DB, "select policyname || ':' || cmd || ':' || array_to_string(roles,',') || ':' || qual "
                 "from pg_policies where policyname in "
                 "('login_membership_read','login_membership_orgs') order by 1").splitlines()
    assert len(pols) == 2, pols
    for line in pols:
        name, cmd, roles, qual = line.split(":", 3)
        assert cmd == "SELECT", line
        assert roles == f"{rt}_login_membership_definer", line
        assert qual == "true", line


def test_preauth_functions_and_execute(chain_db):
    rt = chain_db["rt"]
    assert q(DB, "select has_function_privilege('public', "
                 "'app.login_tenant_status(uuid)','EXECUTE')") == "f"
    assert q(DB, "select has_function_privilege('public', "
                 "'app.login_membership(uuid)','EXECUTE')") == "f"
    assert q(DB, f"select has_function_privilege('{rt}', "
                 "'app.login_tenant_status(uuid)','EXECUTE')") == "t"
    assert q(DB, "select prosecdef from pg_proc "
                 "where oid='app.login_membership(uuid)'::regprocedure") == "t"


def test_runtime_matrix_narrow_tables(chain_db):
    """101 block 2: append-only revisions and admin-only roots stay narrow."""
    rt = chain_db["rt"]
    for table, allowed in [
        ("public.knowledge_revisions", {"SELECT", "INSERT"}),
        ("app.knowledge_revisions", {"SELECT", "INSERT"}),
        ("public.tenants", {"SELECT"}),
        ("public.system_settings", {"SELECT", "INSERT", "UPDATE"}),
        ("public.tenant_configurations", {"SELECT", "INSERT", "UPDATE"}),
    ]:
        got = set(q(DB, f"""
            select coalesce(string_agg(a.privilege_type, ','), '')
              from pg_class c, aclexplode(c.relacl) a
             where c.oid = '{table}'::regclass and a.grantee = '{rt}'::regrole
        """).split(",")) - {""}
        assert got == allowed, (table, got, allowed)


def test_accounting_untouched(chain_db):
    assert chain_db["accounting_before"] == chain_db["accounting_after"]
    assert q(DB, "select count(*) from pg_policies where schemaname='accounting'") == "0"
    if q(DB, "select count(*) from pg_namespace where nspname='accounting'") == "1":
        assert q(DB, f"select has_schema_privilege('{chain_db['rt']}', 'accounting', 'USAGE')") == "f"


def _seed_identity(rt: str):
    psql(DB, sql="""
        INSERT INTO public.users (user_id, email, first_name, last_name, is_active)
        VALUES ('cccccccc-0000-0000-0000-000000000001', 'a@example.test', 'A', 'A', true),
               ('dddddddd-0000-0000-0000-000000000002', 'b@example.test', 'B', 'B', true)
        ON CONFLICT DO NOTHING;

        SELECT set_config('app.current_actor_type', 'USER', false);
        SELECT set_config('app.current_user_id', 'cccccccc-0000-0000-0000-000000000001', false);

        INSERT INTO public.tenants (tenant_id, name, tenant_type, status)
        VALUES ('11111111-1111-1111-1111-111111111111', 't-a', 'AGENCY', 'ACTIVE'),
               ('22222222-2222-2222-2222-222222222222', 't-b', 'AGENCY', 'ACTIVE')
        ON CONFLICT DO NOTHING;
        INSERT INTO app.organizations (organization_id, tenant_id, name, legal_name, inn,
                                       legal_form, legal_address)
        VALUES ('aaaaaaaa-0000-0000-0000-000000000001', '11111111-1111-1111-1111-111111111111',
                'o-a', 'o-a', '0000000001', 'ooo', '{"city": "a"}'),
               ('bbbbbbbb-0000-0000-0000-000000000002', '22222222-2222-2222-2222-222222222222',
                'o-b', 'o-b', '0000000002', 'ooo', '{"city": "b"}')
        ON CONFLICT DO NOTHING;
        INSERT INTO public.organization_members (organization_id, user_id, role_code, status)
        VALUES ('aaaaaaaa-0000-0000-0000-000000000001',
                'cccccccc-0000-0000-0000-000000000001', 'agent', 'active'),
               ('bbbbbbbb-0000-0000-0000-000000000002',
                'dddddddd-0000-0000-0000-000000000002', 'manager', 'active')
        ON CONFLICT DO NOTHING;
    """)


def _call_membership(rt: str, user_id: str, guc: str | None) -> str:
    setup = f"SET ROLE {rt}_login_membership_definer;"
    if guc:
        # SET, not SELECT set_config(): the latter echoes a row into the result.
        setup += f" SET app.current_user_id = '{guc}';"
    sql = (f"{setup} SELECT tenant_id::text || ':' || role_code "
           f"FROM app.login_membership('{user_id}'::uuid);")
    return q(DB, sql)


def test_login_membership_preauth_returns_own_rows(chain_db):
    rt = chain_db["rt"]
    _seed_identity(rt)
    # No session user at all: the pre-auth login path.
    assert _call_membership(rt, "cccccccc-0000-0000-0000-000000000001", None) == \
        "11111111-1111-1111-1111-111111111111:agent"
    assert _call_membership(rt, "dddddddd-0000-0000-0000-000000000002", None) == \
        "22222222-2222-2222-2222-222222222222:manager"


def test_login_membership_rejects_id_substitution_after_auth(chain_db):
    rt = chain_db["rt"]
    # Session user is A: asking for B's id yields nothing, not B's rows.
    assert _call_membership(rt, "dddddddd-0000-0000-0000-000000000002",
                            "cccccccc-0000-0000-0000-000000000001") == ""
    # ... and A still sees A.
    assert _call_membership(rt, "cccccccc-0000-0000-0000-000000000001",
                            "cccccccc-0000-0000-0000-000000000001") == \
        "11111111-1111-1111-1111-111111111111:agent"


def test_login_tenant_status_contract_is_scalar_text(chain_db):
    """D-2: ``app.login_tenant_status(uuid) -> text`` (NULL when absent).

    ``backend/core/tenant_status.py`` reads the value with
    ``result.scalar_one_or_none()``; a set-returning version would hand back the
    tenant id and turn every request into TENANT_INACTIVE.
    """
    rt = chain_db["rt"]
    _seed_identity(rt)
    assert q(DB, "select pg_get_function_result("
                 "'app.login_tenant_status(uuid)'::regprocedure)") == "text"
    assert q(DB, f"SET ROLE {rt}_tenant_status_definer; "
                 "SELECT app.login_tenant_status('11111111-1111-1111-1111-111111111111'::uuid);") \
        == "ACTIVE"
    assert q(DB, f"SET ROLE {rt}_tenant_status_definer; "
                 "SELECT coalesce(app.login_tenant_status("
                 "'99999999-0000-0000-0000-000000000009'::uuid), 'NULL');") == "NULL"


def test_login_membership_not_executable_by_other_roles(chain_db):
    rt = chain_db["rt"]
    res = psql(DB, sql=f"SET ROLE {rt}_session_context_definer; "
                       f"SELECT count(*) FROM app.login_membership('cccccccc-0000-0000-0000-000000000001'::uuid);",
               check=False)
    assert res.returncode != 0 and "permission denied" in res.stderr
    # runtime has no table rights on organization_members; only the function.
    # runtime has the table right per the matrix, but no tenant context: RLS
    # filters every row, so a direct read cannot widen the definer's result.
    assert q(DB, f"SET ROLE {rt}; SELECT count(*) FROM public.organization_members;") == "0"


def test_membership_exception_is_scoped_to_two_tables(chain_db):
    """Owner condition 1: the carve-out is exactly two tables, role equality only."""
    rt = chain_db["rt"]
    definer = f"{rt}_login_membership_definer"
    names = q(DB, f"""
        select string_agg(schemaname || '.' || tablename || '.' || policyname, ',')
          from pg_policies where '{definer}'::name = any (roles)
    """).split(",")
    assert sorted(names) == ["app.organizations.login_membership_orgs",
                             "public.organization_members.login_membership_read"]
    qual = q(DB, "select pg_get_expr(polqual, polrelid) from pg_policy "
                 "where polrelid = 'app.organizations'::regclass "
                 "and polname = 'tenant_isolation_hard'")
    assert f"CURRENT_USER = '{definer}'::name" in qual
    assert "pg_has_role" not in qual
    # organization_members carries no restrictive policy at all.
    assert q(DB, "select count(*) from pg_policies where schemaname = 'public' "
                 "and tablename = 'organization_members' and permissive = 'RESTRICTIVE'") == "0"
    # ... and no other table's policy names the definer role.
    assert q(DB, f"""
        select count(*) from pg_policies
         where '{definer}'::name = any (roles)
           and not (schemaname = 'app' and tablename = 'organizations'
                    and policyname = 'login_membership_orgs')
           and not (schemaname = 'public' and tablename = 'organization_members'
                    and policyname = 'login_membership_read')
    """) == "0"


def test_runtime_cannot_act_as_membership_definer(chain_db):
    """Owner condition 4: no membership, so no SET ROLE — proven in a real session."""
    rt = chain_db["rt"]
    definer = f"{rt}_login_membership_definer"
    assert q(DB, f"select pg_has_role('{rt}', '{definer}', 'MEMBER')") == "f"
    assert q(DB, f"""
        select count(*) from pg_auth_members m
         where pg_get_userbyid(m.member) = '{definer}'
            or pg_get_userbyid(m.roleid) = '{definer}'
    """) == "0"
    res = subprocess.run(
        ["psql", "-X", "-q", "-v", "ON_ERROR_STOP=1", "-h", "127.0.0.1", "-U", rt, "-d", DB,
         "-c", f"SET ROLE {definer};"],
        capture_output=True, text=True)
    assert res.returncode != 0
    assert "permission denied" in res.stderr


def test_runtime_direct_identity_read_returns_no_rows(chain_db):
    """Owner condition 7: the runtime role cannot read identity rows directly."""
    rt = chain_db["rt"]
    assert q(DB, f"SET ROLE {rt}; SELECT count(*) FROM app.organizations;") == "0"
    assert q(DB, f"SET ROLE {rt}; SELECT count(*) FROM public.organization_members;") == "0"
    # Even with a tenant context the runtime sees one tenant, never the other's rows.
    assert q(DB, f"""
        SET ROLE {rt}; SET app.tenant_id = '11111111-1111-1111-1111-111111111111';
        SELECT count(*) FROM app.organizations
         WHERE tenant_id = '22222222-2222-2222-2222-222222222222';
    """) == "0"
    # Only the two approved pre-auth policies name the role; no permissive row for
    # any other role was added to the identity tables.
    assert q(DB, "select count(*) from pg_policies where schemaname = 'public' "
                 "and tablename = 'organization_members' and permissive = 'PERMISSIVE' "
                 "and 'public' = any (roles)") == "1"


def test_membership_definer_cannot_read_other_tables(chain_db):
    """Owner conditions 2/3/5: SELECT-only, two tables, one function."""
    rt = chain_db["rt"]
    definer = f"{rt}_login_membership_definer"
    for table in ("public.users", "public.tenants", "public.tenant_configurations"):
        res = psql(DB, sql=f"SET ROLE {definer}; SELECT count(*) FROM {table};", check=False)
        assert res.returncode != 0 and "permission denied" in res.stderr, table
    res = psql(DB, sql=f"SET ROLE {definer}; INSERT INTO public.organization_members "
                       f"(organization_id, user_id, role_code, status) "
                       f"VALUES ('aaaaaaaa-0000-0000-0000-000000000001', "
                       f"'cccccccc-0000-0000-0000-000000000001', 'admin', 'active');",
               check=False)
    assert res.returncode != 0
    # Exactly one explicit function grant: app.login_membership(uuid).
    assert q(DB, f"""
        select count(*) from pg_proc p, aclexplode(p.proacl) a
         where a.grantee = '{definer}'::regrole
    """) == "1"
    assert q(DB, f"""
        select count(*) from pg_proc p, aclexplode(p.proacl) a
         where a.grantee = '{definer}'::regrole
           and p.oid = 'app.login_membership(uuid)'::regprocedure
    """) == "1"
    assert q(DB, f"select rolbypassrls from pg_roles where rolname = '{definer}'") == "f"
    assert q(DB, f"select rolcanlogin from pg_roles where rolname = '{definer}'") == "f"


def test_rollback_full(chain_db):
    rt = chain_db["rt"]
    apply(DB, "098B_p0b_ledger_structural_integrity_rollback.sql",
          f"baseline_constraintdef={BASELINE_DEF}")
    assert q(DB, "select conname from pg_constraint where conrelid='app.posting_legs'::regclass "
                 "and conname='posting_legs_ledger_entry_id_fkey'") == "posting_legs_ledger_entry_id_fkey"
    assert q(DB, "select count(*) from pg_constraint where conname in "
                 "('fk_posting_legs_entry_tenant','uq_ledger_entries_id_tenant')") == "0"
    assert q(DB, "select count(*) from pg_trigger where tgname like 'trg_verify_ledger_complete%'") == "0"
    assert q(DB, "select count(*) from pg_proc where proname='fn_verify_ledger_complete'") == "0"
    # The 098 body survives the 098B rollback.
    assert q(DB, "select prosecdef from pg_proc "
                 "where oid='app.fn_verify_ledger_balance()'::regprocedure") == "f"


def test_rollback_partial(chain_db):
    """Rollback must be correct when only part of 098B is in place."""
    rt = chain_db["rt"]
    apply(DB, "098B_p0b_ledger_structural_integrity.sql", f"runtime_role={rt}",
          "artifact_verified=1", f"artifact_database={DB}")
    # Simulate an interrupted run: triggers and function are gone, uq and FK stay.
    psql(DB, sql="drop trigger trg_verify_ledger_complete_on_entry on app.ledger_entries; "
                 "drop trigger trg_verify_ledger_complete_on_leg on app.posting_legs; "
                 "drop function app.fn_verify_ledger_complete();")
    apply(DB, "098B_p0b_ledger_structural_integrity_rollback.sql",
          f"baseline_constraintdef={BASELINE_DEF}")
    assert q(DB, "select count(*) from pg_constraint where conname in "
                 "('fk_posting_legs_entry_tenant','uq_ledger_entries_id_tenant')") == "0"
    assert q(DB, "select count(*) from pg_constraint where conrelid='app.posting_legs'::regclass "
                 "and conname='posting_legs_ledger_entry_id_fkey'") == "1"


def test_rollback_refuses_without_baseline(chain_db):
    res = subprocess.run(
        ["psql", "-X", "-q", "-v", "ON_ERROR_STOP=1", "--single-transaction", *pg_flags(), "-d", DB,
         "-f", str(DDL / "098B_p0b_ledger_structural_integrity_rollback.sql")],
        capture_output=True, text=True)
    assert res.returncode != 0
    assert "artifact integrity" in res.stderr


def test_artifact_identity_refuses_foreign_database(chain_db):
    res = subprocess.run(
        ["psql", "-X", "-q", "-v", "ON_ERROR_STOP=1", "--single-transaction", *pg_flags(), "-d", DB,
         "-v", "artifact_verified=1", "-v", "artifact_database=some_other_db",
         "-f", str(DDL / "098B_p0b_ledger_structural_integrity.sql")],
        capture_output=True, text=True)
    assert res.returncode != 0
    assert "artifact belongs to database" in res.stderr
