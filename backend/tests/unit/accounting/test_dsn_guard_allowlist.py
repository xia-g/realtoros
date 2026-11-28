"""DSN guard: operator allowlist extension stays fail-closed."""

from __future__ import annotations

import pytest

from backend.accounting.orchestrator.dsn_guard import (
    ALLOWED_TARGETS_ENV,
    DSNGuardError,
    validate_dsn_target,
)

FRESH_DSN = "postgresql+asyncpg://u:p@127.0.0.1:5432/realtoros_e2e"


def test_unlisted_target_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(ALLOWED_TARGETS_ENV, raising=False)
    with pytest.raises(DSNGuardError):
        validate_dsn_target(FRESH_DSN)


def test_env_target_is_allowed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ALLOWED_TARGETS_ENV, "127.0.0.1:5432/realtoros_e2e")
    target = validate_dsn_target(FRESH_DSN)
    assert target.database == "realtoros_e2e"


def test_malformed_env_entries_authorise_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        ALLOWED_TARGETS_ENV,
        "127.0.0.1/realtoros_e2e,127.0.0.1:port/realtoros_e2e,:5432/realtoros_e2e",
    )
    with pytest.raises(DSNGuardError):
        validate_dsn_target(FRESH_DSN)


def test_builtin_target_survives_env_extension(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(ALLOWED_TARGETS_ENV, "10.0.0.5:5433/staging")
    target = validate_dsn_target("postgresql://u:p@127.0.0.1:5432/realtoros")
    assert target.database == "realtoros"
