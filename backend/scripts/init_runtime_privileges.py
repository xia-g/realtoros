#!/usr/bin/env python3
"""Initialise the privileges of the NOBYPASSRLS runtime role (WI-2).

Owner decision ``DEC-BLK-SETTINGS-GRANTS`` (Option 2, approved 2026-12-02):
privileges are initialised by this script, never by a migration, so that a
database built from ``canonical_schema_bootstrap.sql`` + ``090``..``097`` ends up
with a runtime role that can actually read and write what the API uses.

The script is idempotent: it derives the desired state from the catalog, grants
only what is missing, revokes what must never be held, and a second run reports
``changed: false``. A DSN or password is never printed.

Grant matrix — every line has a runtime justification:

  schema USAGE                public, app, audit, outbox, analytics, accounting,
                              compliance.
                              Every runtime query resolves tables and functions
                              in these schemas; without USAGE the API fails with
                              ``permission denied for schema``. ``accounting`` and
                              ``compliance`` (since 110) are read-only for the
                              runtime except ``accounting.document_intake`` — the
                              upload path.
  schema USAGE automation     read path only (Owner decision 2026-12-07): the
                              startup lifespan reads the ONE canonical
                              ``automation_schedules`` row. ``automation`` is a
                              system schema — no table CRUD, sequence, function
                              or default-privilege entries are derived for it.
  table SELECT/INSERT/UPDATE/DELETE
                              every table and partition in those schemas, except:
    public.tenants            SELECT only. Tenant lifecycle is admin-only (P0B);
                              INSERT/UPDATE/DELETE/TRUNCATE stay revoked.
    public.system_settings    SELECT, INSERT, UPDATE. Reads feed
                              ``get_effective_settings``; writes come from
                              ``PUT /platform/settings``, which runs on the runtime
                              role and is admin-gated in the API. DELETE stays
                              admin-only (the 093 seed is INSERT-only).
    public.tenant_configurations
                              SELECT, INSERT, UPDATE. Per-tenant overrides
                              (``set_settings(scope="tenant")``); DELETE and
                              TRUNCATE stay revoked (P0B).
    app.knowledge_revisions   SELECT, INSERT. Append-only revisions: no runtime
                              path updates or deletes a revision (096 contract).
    public.knowledge_revisions
                              SELECT, INSERT, and the same for the table 096
                              actually creates. UPDATE/DELETE/TRUNCATE stay
                              revoked; a second apply must not restore them
                              (``096_knowledge_revisions_runtime_grants.sql``).
  TRUNCATE/REFERENCES/TRIGGER always revoked — not part of the runtime surface.
  table SELECT automation.automation_schedules
                              the ONLY relation the runtime reads in the system
                              schema. INSERT/UPDATE/DELETE/TRUNCATE stay revoked:
                              the canonical row is created and flipped by
                              ``python -m backend.scripts.apply_sla_scan_schedule``
                              (admin-executor), never by the runtime.
  sequence USAGE, SELECT      serial and uuid defaults used by INSERT.
  function EXECUTE            every function in the five schemas, including the
                              pre-auth ``app.login_tenant_status`` /
                              ``app.login_membership`` path.
  default privileges          the same set for objects the initialising role
                              creates later (``ALTER DEFAULT PRIVILEGES``).

Note: default privileges grant CRUD on future tables. A future narrow table
(such as a new append-only table) must revoke the extra privileges in its own
migration, exactly like ``096_knowledge_revisions_runtime_grants.sql``.

Usage:
    python -m backend.scripts.init_runtime_privileges --admin-dsn "$ADMIN" \
        --runtime-role <role> [--json]
    python -m backend.scripts.init_runtime_privileges --verify-only --dsn "$RUNTIME"

``--verify-only`` needs no admin rights when the DSN is the runtime role itself.
Exit codes: 0 — the contract holds; 1 — something is missing or an unexpected
privilege is held; 2 — usage error.
"""

from __future__ import annotations

import argparse
import json
import sys
from urllib.parse import urlparse

import psycopg2
from psycopg2 import sql

SCHEMAS: tuple[str, ...] = (
    "public",
    "app",
    "audit",
    "outbox",
    "analytics",
    # 110_document_intake_chain.sql created the schema for the upload path; the
    # runtime reads/writes exactly one relation in it (see NARROW_TABLE_PRIVS).
    "accounting",
    # Upload resolves organization → legal entity through the mapping table.
    "compliance",
)

TABLE_PRIVS: tuple[str, ...] = ("SELECT", "INSERT", "UPDATE", "DELETE")

#: Tables where the default CRUD set is narrowed (see the module docstring).
NARROW_TABLE_PRIVS: dict[tuple[str, str], tuple[str, ...]] = {
    ("public", "tenants"): ("SELECT",),
    ("public", "system_settings"): ("SELECT", "INSERT", "UPDATE"),
    ("public", "tenant_configurations"): ("SELECT", "INSERT", "UPDATE"),
    ("app", "knowledge_revisions"): ("SELECT", "INSERT"),
    # ``096_knowledge_revisions.sql`` creates the revision table in ``public``;
    # the earlier key named only the ``app`` table, so this one fell through to
    # the default CRUD set and the apply re-granted what 096 revoked.
    ("public", "knowledge_revisions"): ("SELECT", "INSERT"),
    # Key + posting + saved response are written once and completed in place;
    # DELETE belongs to the retention job under the admin role (108).
    ("app", "posting_idempotency_keys"): ("SELECT", "INSERT", "UPDATE"),
    # Intake rows are written by the upload worker and updated by resolve; the
    # retention job owns DELETE. Never DELETE from the runtime.
    ("accounting", "document_intake"): ("SELECT", "INSERT", "UPDATE"),
    # Agent API keys (117): the runtime reads/creates/revokes through the
    # tenant-bound session; pre-auth resolution goes through the definer
    # function. Revocation is an UPDATE, so DELETE is never granted.
    ("public", "api_keys"): ("SELECT", "INSERT", "UPDATE"),
}

#: Never granted to the runtime role, on any table.
ALWAYS_REVOKED: tuple[str, ...] = ("TRUNCATE", "REFERENCES", "TRIGGER")

#: Schemas outside the tenant matrix from which the runtime reads exactly one
#: relation. ``automation`` is a system schema (not tenant-scoped), so it never
#: joins ``SCHEMAS``: no CRUD derivation, no sequences, no function EXECUTE and
#: no default privileges — only the USAGE plus the explicit table grant below.
EXTRA_SCHEMA_USAGE: tuple[str, ...] = ("automation",)

#: The explicit relations the runtime reads in those schemas (Owner decision
#: 2026-12-07: the startup lifespan only *reads* the canonical SLA scan row;
#: writes belong to the admin-executor).
EXTRA_TABLE_PRIVS: dict[tuple[str, str], tuple[str, ...]] = {
    ("automation", "automation_schedules"): ("SELECT",),
}

#: Schema-wide narrowing, applied to every table of the schema (parent and
#: partitions alike). ``audit`` is append-only by contract (P0B §3.4);
#: ``analytics`` is read-only (P0B §3.1).
SCHEMA_TABLE_PRIVS: dict[str, tuple[str, ...]] = {
    "audit": ("SELECT", "INSERT"),
    "analytics": ("SELECT",),
    # Money tables: the runtime reads them; writes are narrowed per table above.
    "accounting": ("SELECT",),
    # Legal-entity mapping is written by the admin CLI (manage_tenant_mappings);
    # the runtime only resolves organization → company, so read-only.
    "compliance": ("SELECT",),
}

#: ``ALTER DEFAULT PRIVILEGES`` per schema: future tables start from this set.
#: One CRUD rule for all five schemas would re-open ``audit``/``analytics``.
DEFAULT_SCHEMA_PRIVS: dict[str, tuple[str, ...]] = {
    "audit": ("SELECT", "INSERT"),
    "analytics": ("SELECT",),
    "accounting": ("SELECT",),
}


def table_privileges(schema: str, name: str) -> tuple[str, ...]:
    """The exact table privilege set for ``schema.name``."""
    narrowed = NARROW_TABLE_PRIVS.get((schema, name))
    if narrowed is not None:
        return narrowed
    return SCHEMA_TABLE_PRIVS.get(schema, TABLE_PRIVS)


#: Privileges forbidden on every table of a schema, partitions included.
#: Checking the parent alone is not enough: a partition carries its own ACL.
FORBIDDEN_SCHEMA_PRIVS: dict[str, tuple[str, ...]] = {
    "audit": ALWAYS_REVOKED + ("UPDATE", "DELETE"),
}

#: Privileges that must be absent even though a table grants the default CRUD set.
#: Revisions are append-only: an inserted row is never edited or deleted.
FORBIDDEN_TABLE_PRIVS: dict[tuple[str, str], tuple[str, ...]] = {
    ("public", "knowledge_revisions"): ALWAYS_REVOKED + ("UPDATE", "DELETE"),
    ("app", "knowledge_revisions"): ALWAYS_REVOKED + ("UPDATE", "DELETE"),
    ("audit", "audit_records"): ALWAYS_REVOKED + ("UPDATE", "DELETE"),
    ("app", "posting_idempotency_keys"): ALWAYS_REVOKED + ("DELETE",),
    # System table: the runtime reads the canonical row, the admin-executor
    # creates and flips it (apply_sla_scan_schedule).
    ("automation", "automation_schedules"): ALWAYS_REVOKED
    + ("INSERT", "UPDATE", "DELETE"),
}

SEQUENCE_PRIVS: tuple[str, ...] = ("USAGE", "SELECT")


def _rows(conn, statement, params=()) -> list[tuple]:
    with conn.cursor() as cur:
        cur.execute(statement, params)
        return cur.fetchall()


def _existing_schemas(conn) -> list[str]:
    present = {
        row[0]
        for row in _rows(
            conn,
            "SELECT nspname FROM pg_namespace WHERE nspname = ANY(%s)",
            (list(SCHEMAS),),
        )
    }
    return [schema for schema in SCHEMAS if schema in present]


def _table_names(conn) -> list[tuple[str, str]]:
    return [
        (row[0], row[1])
        for row in _rows(
            conn,
            "SELECT n.nspname, c.relname FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = ANY(%s) AND c.relkind IN ('r', 'p') ORDER BY 1, 2",
            (list(SCHEMAS),),
        )
    ]


def _extra_schemas(conn) -> list[str]:
    """Schemas the runtime reads from but that are not part of the matrix."""
    present = {
        row[0]
        for row in _rows(
            conn,
            "SELECT nspname FROM pg_namespace WHERE nspname = ANY(%s)",
            (list(EXTRA_SCHEMA_USAGE),),
        )
    }
    return [schema for schema in EXTRA_SCHEMA_USAGE if schema in present]


def _extra_tables(conn) -> list[tuple[str, str]]:
    """The explicitly granted relations, when they exist."""
    return [
        (schema, name)
        for schema, name in sorted(EXTRA_TABLE_PRIVS)
        if _rows(
            conn,
            "SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = %s AND c.relname = %s AND c.relkind IN ('r', 'p')",
            (schema, name),
        )
    ]


def _sequence_names(conn) -> list[tuple[str, str]]:
    return [
        (row[0], row[1])
        for row in _rows(
            conn,
            "SELECT n.nspname, c.relname FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = ANY(%s) AND c.relkind = 'S' ORDER BY 1, 2",
            (list(SCHEMAS),),
        )
    ]


def _function_names(conn) -> list[tuple[str, str]]:
    return [
        (row[0], row[1])
        for row in _rows(
            conn,
            "SELECT n.nspname, p.proname FROM pg_proc p "
            "JOIN pg_namespace n ON n.oid = p.pronamespace "
            "WHERE n.nspname = ANY(%s) ORDER BY 1, 2",
            (list(SCHEMAS),),
        )
    ]


def desired_privileges(conn) -> dict[str, set[str]]:
    """The exact privilege set the runtime role must hold, as ``object:privilege``."""
    desired: dict[str, set[str]] = {
        "schema": {f"{schema}:USAGE" for schema in _existing_schemas(conn)},
        "table": set(),
        "sequence": set(),
        "function": set(),
    }
    for schema, name in _table_names(conn):
        for privilege in table_privileges(schema, name):
            desired["table"].add(f"{schema}.{name}:{privilege}")
    for schema in _extra_schemas(conn):
        desired["schema"].add(f"{schema}:USAGE")
    for schema, name in _extra_tables(conn):
        for privilege in EXTRA_TABLE_PRIVS[(schema, name)]:
            desired["table"].add(f"{schema}.{name}:{privilege}")
    for schema, name in _sequence_names(conn):
        for privilege in SEQUENCE_PRIVS:
            desired["sequence"].add(f"{schema}.{name}:{privilege}")
    for schema, name in _function_names(conn):
        desired["function"].add(f"{schema}.{name}:EXECUTE")
    return desired


def current_state(conn, role: str) -> dict[str, set[str]]:
    """Every privilege the role holds on the observed objects, as ``object:privilege``."""
    state: dict[str, set[str]] = {
        "schema": set(),
        "table": set(),
        "sequence": set(),
        "function": set(),
    }
    for row in _rows(
        conn,
        "SELECT nspname FROM pg_namespace "
        "WHERE nspname = ANY(%s) AND has_schema_privilege(%s, oid, 'USAGE')",
        (list(SCHEMAS) + list(EXTRA_SCHEMA_USAGE), role),
    ):
        state["schema"].add(f"{row[0]}:USAGE")
    for kind, relkinds, privileges in (
        ("table", "('r', 'p')", TABLE_PRIVS + ALWAYS_REVOKED),
        ("sequence", "('S')", SEQUENCE_PRIVS),
    ):
        rows = _rows(
            conn,
            "SELECT n.nspname, c.relname, p.privilege, "
            + ("has_table_privilege" if kind == "table" else "has_sequence_privilege")
            + "(%s, c.oid, p.privilege) "
            "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "CROSS JOIN unnest(%s::text[]) AS p(privilege) "
            "WHERE n.nspname = ANY(%s) AND c.relkind IN " + relkinds,
            (role, list(privileges), list(SCHEMAS)),
        )
        for namespace, name, privilege, held in rows:
            if held:
                state[kind].add(f"{namespace}.{name}:{privilege}")
    for schema, name in _extra_tables(conn):
        for privilege in TABLE_PRIVS + ALWAYS_REVOKED:
            rows = _rows(
                conn,
                "SELECT has_table_privilege(%s, %s::regclass, %s)",
                (role, f"{schema}.{name}", privilege),
            )
            if rows and rows[0][0]:
                state["table"].add(f"{schema}.{name}:{privilege}")
    for row in _rows(
        conn,
        "SELECT n.nspname, p.proname FROM pg_proc p "
        "JOIN pg_namespace n ON n.oid = p.pronamespace "
        "WHERE n.nspname = ANY(%s) AND has_function_privilege(%s, p.oid, 'EXECUTE')",
        (list(SCHEMAS), role),
    ):
        state["function"].add(f"{row[0]}.{row[1]}:EXECUTE")
    return state


def _union(state: dict[str, set[str]]) -> set[str]:
    return set().union(*state.values())


def apply_privileges(conn, role: str) -> dict[str, int]:
    """Grant the desired set and revoke the forbidden one; idempotent by design."""
    desired = desired_privileges(conn)
    before = current_state(conn, role)
    extra = _union(before) - _union(desired)

    with conn.cursor() as cur:
        for schema in _existing_schemas(conn):
            cur.execute(
                sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(
                    sql.Identifier(schema), sql.Identifier(role)
                )
            )
        for schema in _extra_schemas(conn):
            cur.execute(
                sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(
                    sql.Identifier(schema), sql.Identifier(role)
                )
            )
        for schema, name in _extra_tables(conn):
            cur.execute(
                sql.SQL("GRANT {} ON TABLE {} TO {}").format(
                    sql.SQL(", ").join(sql.SQL(p) for p in EXTRA_TABLE_PRIVS[(schema, name)]),
                    sql.Identifier(schema, name),
                    sql.Identifier(role),
                )
            )
        for schema, name in _table_names(conn):
            privileges = table_privileges(schema, name)
            cur.execute(
                sql.SQL("GRANT {} ON TABLE {} TO {}").format(
                    sql.SQL(", ").join(sql.SQL(p) for p in privileges),
                    sql.Identifier(schema, name),
                    sql.Identifier(role),
                )
            )
        for schema, name in _sequence_names(conn):
            cur.execute(
                sql.SQL("GRANT {} ON SEQUENCE {} TO {}").format(
                    sql.SQL(", ").join(sql.SQL(p) for p in SEQUENCE_PRIVS),
                    sql.Identifier(schema, name),
                    sql.Identifier(role),
                )
            )
        for schema in _existing_schemas(conn):
            cur.execute(
                sql.SQL("GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA {} TO {}").format(
                    sql.Identifier(schema), sql.Identifier(role)
                )
            )
        for entry in sorted(extra):
            object_name, privilege = entry.rsplit(":", 1)
            cur.execute(
                sql.SQL("REVOKE {} ON TABLE {} FROM {}").format(
                    sql.SQL(privilege), sql.SQL(object_name), sql.Identifier(role)
                )
            )
        # Future objects created by this role start from the same matrix.
        # Default ACLs are per grantor, so every grantor in the schema is set.
        grantors = _rows(
            conn,
            """
            SELECT DISTINCT r.rolname
            FROM pg_default_acl d
            JOIN pg_roles r ON r.oid = d.defaclrole
            WHERE d.defaclobjtype = 'r'
            UNION
            SELECT current_user
            """,
        )
        for schema in _existing_schemas(conn):
            default_privs = DEFAULT_SCHEMA_PRIVS.get(schema, TABLE_PRIVS)
            revoked = [p for p in TABLE_PRIVS if p not in default_privs]
            for (grantor,) in grantors:
                cur.execute(
                    sql.SQL(
                        "ALTER DEFAULT PRIVILEGES FOR ROLE {} IN SCHEMA {} "
                        "GRANT {} ON TABLES TO {}"
                    ).format(
                        sql.Identifier(grantor),
                        sql.Identifier(schema),
                        sql.SQL(", ").join(sql.SQL(p) for p in default_privs),
                        sql.Identifier(role),
                    )
                )
                if revoked:
                    cur.execute(
                        sql.SQL(
                            "ALTER DEFAULT PRIVILEGES FOR ROLE {} IN SCHEMA {} "
                            "REVOKE {} ON TABLES FROM {}"
                        ).format(
                            sql.Identifier(grantor),
                            sql.Identifier(schema),
                            sql.SQL(", ").join(sql.SQL(p) for p in revoked),
                            sql.Identifier(role),
                        )
                    )
            cur.execute(
                sql.SQL(
                    "ALTER DEFAULT PRIVILEGES IN SCHEMA {} "
                    "GRANT USAGE, SELECT ON SEQUENCES TO {}"
                ).format(sql.Identifier(schema), sql.Identifier(role))
            )
            cur.execute(
                sql.SQL(
                    "ALTER DEFAULT PRIVILEGES IN SCHEMA {} "
                    "GRANT EXECUTE ON FUNCTIONS TO {}"
                ).format(sql.Identifier(schema), sql.Identifier(role))
            )
    return {
        "missing_before": len(_union(desired) - _union(before)),
        "revoked": len(extra),
    }


def required_checks() -> list[tuple[str, str, str]]:
    """(kind, object, privilege) the runtime path needs for the automation steps."""
    return [
        ("schema", "public", "USAGE"),
        ("schema", "app", "USAGE"),
        ("schema", "audit", "USAGE"),
        ("schema", "outbox", "USAGE"),
        ("table", "public.system_settings", "SELECT"),
        ("table", "public.system_settings", "INSERT"),
        ("table", "public.system_settings", "UPDATE"),
        ("table", "public.tenant_configurations", "SELECT"),
        ("table", "public.tenant_configurations", "INSERT"),
        ("table", "public.tenant_configurations", "UPDATE"),
        ("table", "public.tenants", "SELECT"),
        ("table", "public.knowledge_revisions", "SELECT"),
        ("table", "public.knowledge_revisions", "INSERT"),
        ("table", "outbox.outbox_events", "SELECT"),
        ("table", "outbox.outbox_events", "INSERT"),
        ("table", "audit.audit_records", "SELECT"),
        ("table", "audit.audit_records", "INSERT"),
        ("table", "app.consumer_dedup_log", "SELECT"),
        ("table", "app.consumer_dedup_log", "DELETE"),
        # SLA scan startup verify (P6b): read-only view of the system row.
        ("schema", "automation", "USAGE"),
        ("table", "automation.automation_schedules", "SELECT"),
    ]


def forbidden_checks() -> list[tuple[str, str, str]]:
    """(kind, object, privilege) the runtime role must never hold."""
    return [
        ("table", f"{schema}.{name}", privilege)
        for (schema, name), privileges in sorted(FORBIDDEN_TABLE_PRIVS.items())
        for privilege in privileges
    ]


def _has_table_privilege(conn, who: str, object_name: str, privilege: str) -> bool:
    """``has_table_privilege`` by OID — resolves without USAGE on the schema.

    The ``regclass`` form raises ``permission denied for schema`` for a relation
    in a schema the role cannot enter, which aborts the whole transaction; the
    OID form answers the question about *any* relation.
    """
    schema, _, name = object_name.partition(".")
    rows = _rows(
        conn,
        "SELECT has_table_privilege(%s, c.oid, %s) FROM pg_class c "
        "JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = %s AND c.relname = %s",
        (who, privilege, schema, name),
    )
    return bool(rows and rows[0][0])


def verify_privileges(conn, role: str | None = None) -> list[str]:
    """Contract violations: missing privileges plus privileges that must be absent.

    ``role=None`` checks ``current_user``, so this runs on a plain runtime
    connection and needs no admin rights.
    """
    who = role or "current_user"
    missing: list[str] = []
    for kind, object_name, privilege in required_checks():
        passed = False
        try:
            if kind == "schema":
                rows = _rows(
                    conn,
                    "SELECT has_schema_privilege(%s, %s, %s)",
                    (who, object_name, privilege),
                )
            else:
                passed = _has_table_privilege(conn, who, object_name, privilege)
                rows = [(passed,)]
        except psycopg2.Error:
            missing.append(f"{object_name}:{privilege}")
            continue
        if rows:
            passed = bool(rows[0][0])
        if not passed:
            missing.append(f"{object_name}:{privilege}")

    for _kind, object_name, privilege in forbidden_checks():
        try:
            passed = _has_table_privilege(conn, who, object_name, privilege)
        except psycopg2.Error:
            # The table is absent, so the privilege cannot be held.
            continue
        if passed:
            missing.append(f"{object_name}:{privilege} (must be revoked)")

    # Schema-wide prohibitions cover partitions, which the static list cannot name.
    for schema, name in _table_names(conn):
        forbidden = FORBIDDEN_SCHEMA_PRIVS.get(schema)
        if not forbidden:
            continue
        for privilege in forbidden:
            rows = _rows(
                conn,
                "SELECT has_table_privilege(%s, %s::regclass, %s)",
                (who, f"{schema}.{name}", privilege),
            )
            if rows and rows[0][0]:
                missing.append(f"{schema}.{name}:{privilege} (must be revoked)")
    return missing


def _role_from_dsn(dsn: str) -> str | None:
    return urlparse(dsn).username


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Initialise or verify the runtime role privileges (WI-2)."
    )
    parser.add_argument("--admin-dsn", default=None, help="admin DSN used to grant (never logged)")
    parser.add_argument("--dsn", default=None, help="DSN to verify against (default: --admin-dsn)")
    parser.add_argument("--runtime-role", default=None, help="runtime role (default: from the DSN)")
    parser.add_argument("--verify-only", action="store_true", help="check, change nothing")
    parser.add_argument("--json", action="store_true", help="machine-readable report")
    args = parser.parse_args(argv)

    verify_dsn = args.dsn or args.admin_dsn
    if not verify_dsn:
        print("REFUSED: pass --dsn or --admin-dsn", file=sys.stderr)
        return 2
    if not args.verify_only and not args.admin_dsn:
        print("REFUSED: granting needs --admin-dsn", file=sys.stderr)
        return 2
    role = args.runtime_role or _role_from_dsn(verify_dsn)
    if not role:
        print("REFUSED: cannot determine the runtime role; pass --runtime-role", file=sys.stderr)
        return 2

    report: dict[str, object] = {
        "role": role,
        "mode": "verify" if args.verify_only else "apply",
    }

    if args.verify_only:
        conn = psycopg2.connect(verify_dsn)
        try:
            missing = verify_privileges(conn, role)
            report["missing"] = missing
            report["ok"] = not missing
        finally:
            conn.close()
    else:
        conn = psycopg2.connect(args.admin_dsn)
        try:
            aggregate_desired = _union(desired_privileges(conn))
            before = _union(current_state(conn, role))
            counts = apply_privileges(conn, role)
            after = _union(current_state(conn, role))
            remaining = sorted(aggregate_desired - after)
            leftovers = sorted(after - aggregate_desired)
            if remaining or leftovers:
                conn.rollback()
            else:
                conn.commit()
        finally:
            conn.close()
        report.update(
            {
                "missing_before": counts["missing_before"],
                "revoked": counts["revoked"],
                "missing_after": remaining,
                "unexpected_after": leftovers,
                "changed": counts["missing_before"] > 0 or counts["revoked"] > 0,
                "ok": not remaining and not leftovers,
            }
        )

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    else:
        print(f"runtime privileges — role={report['role']} mode={report['mode']}")
        if args.verify_only:
            for entry in report["missing"]:
                print(f"  MISSING {entry}")
            print("RESULT:", "OK" if report["ok"] else f"MISSING {len(report['missing'])}")
        else:
            print(f"  missing before: {report['missing_before']}")
            print(f"  revoked: {report['revoked']}")
            print(f"  changed: {report['changed']}")
            for entry in report["missing_after"]:
                print(f"  STILL MISSING {entry}")
            for entry in report["unexpected_after"]:
                print(f"  UNEXPECTED {entry}")
            print("RESULT:", "OK" if report["ok"] else "INCOMPLETE")

    if not report["ok"]:
        print(
            "hint: python -m backend.scripts.init_runtime_privileges "
            f"--admin-dsn <admin dsn> --runtime-role {role}",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
