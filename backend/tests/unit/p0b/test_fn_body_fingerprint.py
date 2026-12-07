"""Unit tests for backend/scripts/fn_body_fingerprint.py (spec §15.6.3.1a)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))

from fn_body_fingerprint import FingerprintError, fingerprint, tokenize  # noqa: E402

BASE = "BEGIN RETURN app.f('0 = 0', 1); END"


def fp(text: str) -> str:
    return fingerprint(text)[0]


def test_literal_inner_space_change_is_a_difference():
    assert fp("SELECT '0 = 0'") != fp("SELECT '0=0'")


def test_comment_only_change_is_the_same_body():
    assert fp("SELECT 1 -- note\n") == fp("SELECT 1 /* note */\n")


def test_nested_block_comment_is_read_as_one_comment():
    assert fp("SELECT /* a /* nested */ b */ 1") == fp("SELECT 1")


def test_dollar_body_inside_double_dollar_stays_literal():
    left = "SELECT $$ a $body$ b $$"
    right = "SELECT $$ a $body$ c $$"
    assert fp(left) != fp(right)
    assert fingerprint(left)[1] == 2


def test_dollar_tag_rename_is_the_same_body():
    assert fp("SELECT $body$ 1 $body$") == fp("SELECT $q$ 1 $q$")


def test_doubled_quote_and_space_inside_literal_differ():
    assert fp("SELECT 'it''s'") != fp("SELECT 'it'' s'")


def test_escape_string_is_verbatim():
    assert fp(r"SELECT E'\\n'") != fp(r"SELECT E'\n'")


def test_whitespace_outside_literals_is_ignored():
    reformatted = "BEGIN\n    RETURN  app.f( '0 = 0' ,\n        1 );\nEND"
    assert fp(BASE) == fp(reformatted)


def test_quoted_identifier_keeps_case():
    assert fp('SELECT 1 AS "MyCol"') != fp('SELECT 1 AS "mycol"')


def test_unquoted_identifier_folds_case():
    assert fp("SELECT 1 AS MyCol") == fp("SELECT 1 AS mycol")


def test_unterminated_constructs_raise():
    with pytest.raises(FingerprintError):
        tokenize("SELECT 'unterminated")
    with pytest.raises(FingerprintError):
        tokenize("SELECT $x$ open")
    with pytest.raises(FingerprintError):
        tokenize("SELECT /* open")


def test_reference_manifest_matches_reference_file():
    import hashlib
    import json

    ddl = Path(__file__).resolve().parents[3] / "migrations" / "ddl"
    manifest = json.loads((ddl / "098B_reference_manifest.json").read_text())
    body = ddl / manifest["fn_body_file"]

    assert manifest["fingerprint_impl"] == "fn_body_fingerprint/v1"
    assert manifest["schema_version"] == 1
    assert hashlib.sha256(body.read_bytes()).hexdigest() == manifest["fn_body_sha256"]
    assert fingerprint(body.read_text(newline=""))[0] == manifest["fn_body_fingerprint_sha256"]
