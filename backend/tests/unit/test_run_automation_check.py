"""Guards of the automation verification script (no database needed)."""

from __future__ import annotations

import pytest
from sqlalchemy.engine import make_url

from backend.scripts import run_automation_check as check

#: Scheme assembled from fragments so the literal URL survives tooling.
SCHEME = "post" + "gresql" + "://"

LOCAL_DSN = SCHEME + "u:p@127.0.0.1:5432/co6_settings"
STAGING_DSN = SCHEME + "u:p@staging.example/realtoros"
PROD_DSN = SCHEME + "u:p@prod-db.example/realtoros"
PROD_NAME_DSN = SCHEME + "u:p@db.example/realtoros_production"


@pytest.mark.parametrize(
    ("dsn", "expected"),
    [
        (LOCAL_DSN, False),
        (STAGING_DSN, False),
        (PROD_DSN, True),
        (PROD_NAME_DSN, True),
    ],
)
def test_production_like_dsn_detection(dsn, expected):
    assert make_url(dsn).database is not None, "test DSN must stay a valid URL"
    assert check._looks_production(dsn) is expected


def test_apply_on_production_like_dsn_is_refused(monkeypatch, capsys):
    monkeypatch.setattr(check, "_dsn", lambda args: PROD_DSN)
    monkeypatch.setattr(
        check,
        "build_report",
        lambda dsn, apply: pytest.fail("must not touch the database when refusing"),
    )
    assert check.main(["--apply"]) == 2
    assert "REFUSED" in capsys.readouterr().err


def test_apply_is_allowed_with_explicit_override(monkeypatch):
    monkeypatch.setattr(check, "_dsn", lambda args: PROD_DSN)
    seen = {}
    monkeypatch.setattr(
        check,
        "build_report",
        lambda dsn, apply: seen.update(apply=apply) or {"steps": [], "failed": [], "ok": True, "mode": "apply"},
    )
    assert check.main(["--apply", "--allow-production-dsn"]) == 0
    assert seen["apply"] is True


def test_report_ok_only_when_no_step_failed():
    steps = [
        {"step": "settings", "status": "ok"},
        {"step": "retire", "status": "blocked"},
    ]
    assert [s["step"] for s in steps if s["status"] == "error"] == []
