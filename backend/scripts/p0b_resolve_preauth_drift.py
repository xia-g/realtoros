"""Resolve *known* drift of the two 099 pre-auth functions before 099 runs.

099 block 3 never replaces an existing function on its own: a body that differs
from the contract is a STOP. This script is the deliberate, reviewable step the
Owner asked for (2026-12-07 decision): the approved contract stays exactly as
it is, and only a definition whose token fingerprint is in the known-legacy
allowlist below is replaced — verbatim — with the body taken from
``099_p0b_definer_ownership.sql``. Any other drift stops without DDL.

Why a token fingerprint and not a text diff: §15.6.3.1a of the P0B work order.
The allowed legacy shapes are recorded by fingerprint, so a different body that
merely "looks close" is refused.

Usage:
    python3 backend/scripts/p0b_resolve_preauth_drift.py --dsn <dsn|dbname>          # dry run
    python3 backend/scripts/p0b_resolve_preauth_drift.py --dsn <dsn|dbname> --apply  # replace

Exit codes: 0 = nothing to do or replaced; 2 = unknown drift, nothing changed.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fn_body_fingerprint import fingerprint  # noqa: E402

DDL_099 = ROOT / "backend" / "migrations" / "ddl" / "099_p0b_definer_ownership.sql"

# Token fingerprints of the bodies as they stand in 099. Guards against reading
# a body out of a file that was edited in place: a changed artifact is a STOP.
APPROVED = {
    "login_tenant_status": "6e9bf6cf505050aabf1f39f2b1601f07883c0f21c4ff24b259ad539f26b0b957",
    "login_membership": "1462b0a988a18b22371e49ea9f003ff3cf700162c723b757729f2fc6098c573c",
}

# Definitions found on databases built from the older bootstrap. Each entry is
# a *known* shape that the contract-correct body replaces; nothing else is.
KNOWN_LEGACY = {
    # `FROM public.tenants AS t` — syntactically different, same semantics.
    "login_tenant_status": {
        "ef5fb51ef03ce5e45a56969423e779750bf98919de502640de1f196494618f64":
            "syntactic: AS alias before the relation alias",
    },
    # Two-column shape (role_code, tenant_id), no organization_id.
    "login_membership": {
        "6f112193e0a7ca829014c83d8365bdfa6ae586e15651ca4574ab718db8a04d44":
            "legacy two-column result (role_code, tenant_id)",
    },
}

SIGNATURES = {
    "login_tenant_status": "app.login_tenant_status(uuid)",
    "login_membership": "app.login_membership(uuid)",
}

DEFINER_ROLE_SUFFIX = {
    "login_tenant_status": "_tenant_status_definer",
    "login_membership": "_login_membership_definer",
}


def approved_body(name: str) -> str:
    text = DDL_099.read_text()
    match = re.search(
        r"CREATE FUNCTION app\." + name + r"\([^)]*\)(.*?)\bAS \$q\$(.*?)\$q\$\$ddl\$",
        text,
        re.S,
    )
    if not match:
        raise SystemExit(f"STOP: cannot read the approved body of {name} from {DDL_099}")
    body = match.group(2)
    got, _ = fingerprint(body)
    if got != APPROVED[name]:
        raise SystemExit(
            f"STOP: approved body of {name} in 099 no longer matches the reviewed "
            f"artifact (fingerprint {got}); review the change before replacing anything"
        )
    return body


def psql(dsn: str, sql: str) -> str:
    res = subprocess.run(
        ["psql", "-X", "-q", "-At", "-v", "ON_ERROR_STOP=1", "-d", dsn, "-c", sql],
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        raise SystemExit(f"STOP: psql failed: {res.stderr.strip()}")
    return res.stdout.strip()


STATE_SQL = """
SELECT json_build_object(
  'prosrc', p.prosrc,
  'prosecdef', p.prosecdef,
  'proconfig', p.proconfig,
  'result', pg_get_function_result(p.oid),
  'owner', pg_get_userbyid(p.proowner),
  'dependent_objects', (SELECT count(*) FROM pg_depend d
                         WHERE d.refobjid = p.oid AND d.deptype IN ('n', 'a')))
FROM pg_proc p
WHERE p.oid = '{sig}'::regprocedure
"""


def current_state(dsn: str, sig: str) -> dict | None:
    out = psql(dsn, STATE_SQL.format(sig=sig))
    return json.loads(out) if out else None


def definer_role(dsn: str, name: str) -> str:
    suffix = DEFINER_ROLE_SUFFIX[name]
    escaped = suffix.replace("_", r"\_")
    roles = psql(
        dsn,
        "SELECT r.rolname FROM pg_roles r "
        f"WHERE r.rolname LIKE '%{escaped}' "
        "AND substr(r.rolname, 1, length(r.rolname) - "
        f"{len(suffix)}) IN (SELECT b.rolname FROM pg_roles b "
        "WHERE b.rolname LIKE '%\\_rls') "
        "ORDER BY 1",
    )
    found = [line for line in roles.splitlines() if line]
    if len(found) != 1:
        raise SystemExit(
            f"STOP: expected exactly one definer role ending in {suffix} over a '<runtime>_rls' "
            f"owner, found {len(found)}; 099 block 1 must run first"
        )
    return found[0]


def replacement_sql(name: str, body: str, role: str, drop: bool) -> str:
    quoted = '"' + role.replace('"', '""') + '"'
    if name == "login_tenant_status":
        create = (
            "CREATE OR REPLACE FUNCTION app.login_tenant_status(p_tenant_id uuid)\n"
            "RETURNS text LANGUAGE sql STABLE SECURITY DEFINER\n"
            "SET search_path TO 'pg_catalog', 'pg_temp'\n"
            "AS $p0b$" + body + "$p0b$;\n"
            "ALTER FUNCTION app.login_tenant_status(uuid) OWNER TO " + quoted + ";\n"
        )
    else:
        create = (
            "CREATE FUNCTION app.login_membership(p_user_id uuid)\n"
            "RETURNS TABLE (tenant_id uuid, organization_id uuid, role_code text)\n"
            "LANGUAGE sql STABLE SECURITY DEFINER\n"
            "SET search_path TO 'pg_catalog', 'pg_temp'\n"
            "AS $p0b$" + body + "$p0b$;\n"
            "ALTER FUNCTION app.login_membership(uuid) OWNER TO " + quoted + ";\n"
        )
        if drop:
            create = "DROP FUNCTION app.login_membership(uuid);\n" + create
    return create


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dsn", required=True, help="psql DSN or database name")
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    plan: list[str] = []
    stop: list[str] = []
    statements: list[str] = []

    for name, sig in SIGNATURES.items():
        state = current_state(args.dsn, sig)
        if state is None:
            print(f"{name}: absent — 099 creates it")
            continue
        fp, tokens = fingerprint(state["prosrc"])
        if fp == APPROVED[name]:
            print(f"{name}: SKIP: identical to the contract ({fp[:12]}, {tokens} tokens)")
            continue
        reason = KNOWN_LEGACY[name].get(fp)
        if reason is None:
            stop.append(
                f"{name}: UNKNOWN DRIFT {fp} ({tokens} tokens, result {state['result']}, "
                f"owner {state['owner']}); no DDL issued"
            )
            continue
        drop = state["result"] != (
            "text" if name == "login_tenant_status"
            else "TABLE(tenant_id uuid, organization_id uuid, role_code text)"
        )
        if drop and state["dependent_objects"]:
            stop.append(
                f"{name}: known drift {fp} needs DROP+CREATE but "
                f"{state['dependent_objects']} dependent object(s) reference it"
            )
            continue
        role = definer_role(args.dsn, name)
        plan.append(
            f"{name}: known drift {fp[:12]} ({reason}) -> replace with contract body "
            f"({'DROP+CREATE' if drop else 'CREATE OR REPLACE'}), owner {role}"
        )
        statements.append(replacement_sql(name, approved_body(name), role, drop))

    for line in plan:
        print(line)
    for line in stop:
        print(line)

    if stop:
        print("RESULT: STOP — nothing applied")
        return 2
    if not statements:
        print("RESULT: OK — nothing to do")
        return 0
    if not args.apply:
        print("RESULT: DRY RUN — rerun with --apply to replace")
        return 0

    script = "BEGIN;\n" + "\n".join(statements) + "\nCOMMIT;\n"
    res = subprocess.run(
        ["psql", "-X", "-q", "-v", "ON_ERROR_STOP=1", "-d", args.dsn],
        input=script,
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        raise SystemExit(f"STOP: replacement transaction failed, rolled back: {res.stderr.strip()}")

    for name, sig in SIGNATURES.items():
        state = current_state(args.dsn, sig)
        fp, _ = fingerprint(state["prosrc"])
        if fp != APPROVED[name]:
            raise SystemExit(f"STOP: {name} postcondition failed ({fp})")
        print(f"{name}: verified after replacement ({fp[:12]})")
    print("RESULT: OK — replaced known drift with the contract body")
    return 0


if __name__ == "__main__":
    sys.exit(main())
