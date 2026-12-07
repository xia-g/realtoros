"""Apply 098B with a sealed baseline artifact (spec §15.6.5.1).

Steps:
  1. read the single-column FK baseline from the catalog;
  2. seal it into ops/p0b/098B_fk_baseline.<system_identifier>.<database_oid>.txt
     with a body_sha256 line (never overwritten; a different existing artifact
     is a STOP);
  3. verify identity and attributes against the canonical baseline;
  4. apply 098B with artifact_verified=1.

Usage:
    python3 backend/scripts/p0b_apply_098b.py --db <database> [--artifact-dir ops/p0b]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DDL = ROOT / "backend" / "migrations" / "ddl"

EXPECTED = {
    "confupdtype": "a",
    "confdeltype": "r",
    "confmatchtype": "s",
    "condeferrable": "false",
    "condeferred": "false",
    "convalidated": "true",
    "conislocal": "true",
    "connoinherit": "true",
}


def psql(db: str, sql: str) -> str:
    res = subprocess.run(
        ["psql", "-X", "-q", "-At", "-v", "ON_ERROR_STOP=1", "-d", db, "-c", sql],
        capture_output=True, text=True,
    )
    if res.returncode != 0:
        raise SystemExit(f"psql failed: {res.stderr.strip()}")
    return res.stdout.strip()


IDENTITY_SQL = """
SELECT json_build_object(
  'system_identifier', (SELECT system_identifier::text FROM pg_control_system()),
  'database', current_database(),
  'database_oid', (SELECT oid::text FROM pg_database WHERE datname = current_database()),
  'schema_oid', (SELECT oid::text FROM pg_namespace WHERE nspname = 'app'),
  'table_oid', 'app.posting_legs'::regclass::oid::text,
  'parent_table_oid', 'app.ledger_entries'::regclass::oid::text,
  'server_version', current_setting('server_version'),
  'captured_by_role', current_user,
  'constraint', (SELECT conname FROM pg_constraint
                  WHERE conrelid = 'app.posting_legs'::regclass
                    AND conname = 'posting_legs_ledger_entry_id_fkey'),
  'constraint_oid', (SELECT oid::text FROM pg_constraint
                      WHERE conrelid = 'app.posting_legs'::regclass
                        AND conname = 'posting_legs_ledger_entry_id_fkey'),
  'constraintdef_normalized', regexp_replace(
      (SELECT pg_get_constraintdef(oid, true) FROM pg_constraint
        WHERE conrelid = 'app.posting_legs'::regclass
          AND conname = 'posting_legs_ledger_entry_id_fkey'), '\\s+', ' ', 'g'),
  'attrs', (SELECT json_build_object(
      'confupdtype', confupdtype, 'confdeltype', confdeltype,
      'confmatchtype', confmatchtype, 'condeferrable', condeferrable::text,
      'condeferred', condeferred::text, 'convalidated', convalidated::text,
      'conislocal', conislocal::text, 'connoinherit', connoinherit::text,
      'conkey_columns', (SELECT string_agg(attname, ',' ORDER BY ordinality)
                           FROM unnest(conkey) WITH ORDINALITY k(attnum, ordinality)
                           JOIN pg_attribute a ON a.attrelid = conrelid AND a.attnum = k.attnum))
    FROM pg_constraint
   WHERE conrelid = 'app.posting_legs'::regclass
     AND conname = 'posting_legs_ledger_entry_id_fkey')
)
"""


def build_artifact(identity: dict) -> str:
    attrs = identity["attrs"]
    lines = [
        "# 098B-fk-baseline v1",
        "artifact_version: 1",
        f"captured_by_role: {identity['captured_by_role']}",
        f"server_version: {identity['server_version']}",
        f"system_identifier: {identity['system_identifier']}",
        f"database: {identity['database']}",
        f"database_oid: {identity['database_oid']}",
        "schema: app",
        f"schema_oid: {identity['schema_oid']}",
        "table: app.posting_legs",
        f"table_oid: {identity['table_oid']}",
        "parent_table: app.ledger_entries",
        f"parent_table_oid: {identity['parent_table_oid']}",
        f"constraint: {identity['constraint']}",
        f"constraint_oid_at_capture: {identity['constraint_oid']}",
        f"conkey_columns: {attrs['conkey_columns']}",
        "confkey_columns: ledger_entry_id",
        "confrelid: app.ledger_entries",
        f"confupdtype: {attrs['confupdtype']}",
        f"confdeltype: {attrs['confdeltype']}",
        f"confmatchtype: {attrs['confmatchtype']}",
        f"condeferrable: {attrs['condeferrable']}",
        f"condeferred: {attrs['condeferred']}",
        f"convalidated: {attrs['convalidated']}",
        f"conislocal: {attrs['conislocal']}",
        f"connoinherit: {attrs['connoinherit']}",
        f"constraintdef_normalized: {identity['constraintdef_normalized']}",
    ]
    body = "\n".join(lines) + "\n"
    digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
    return body + f"body_sha256: {digest}\n"


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--artifact-dir", default=str(ROOT / "ops" / "p0b"))
    ap.add_argument("--runtime-role", default="")
    args = ap.parse_args(argv)

    identity = json.loads(psql(args.db, IDENTITY_SQL))
    if not identity["constraint"]:
        raise SystemExit("STOP: posting_legs_ledger_entry_id_fkey is missing")

    for key, want in EXPECTED.items():
        if identity["attrs"][key] != want:
            raise SystemExit(f"STOP: baseline drift: {key}={identity['attrs'][key]} expected {want}")

    artifact_dir = Path(args.artifact_dir)
    artifact_dir.mkdir(parents=True, exist_ok=True)
    path = artifact_dir / (
        f"098B_fk_baseline.{identity['system_identifier']}.{identity['database_oid']}.txt"
    )
    text = build_artifact(identity)

    if path.exists():
        existing = path.read_text()
        if existing != text:
            raise SystemExit(f"STOP: artifact {path} exists with different content")
        print(f"SKIP: baseline artifact present at {path}")
    else:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(text)
        tmp.replace(path)
        print(f"sealed {path} sha256={hashlib.sha256(text.encode()).hexdigest()}")

    cmd = [
        "psql", "-X", "-q", "-v", "ON_ERROR_STOP=1", "--single-transaction", "-d", args.db,
        "-v", "artifact_verified=1", "-v", f"artifact_database={identity['database']}",
        "-f", str(DDL / "098B_p0b_ledger_structural_integrity.sql"),
    ]
    if args.runtime_role:
        cmd += ["-v", f"runtime_role={args.runtime_role}"]
    res = subprocess.run(cmd, capture_output=True, text=True)
    sys.stdout.write(res.stdout)
    sys.stderr.write(res.stderr)
    return res.returncode


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
