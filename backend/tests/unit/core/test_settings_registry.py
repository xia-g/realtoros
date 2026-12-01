"""Registry contract for platform settings and its sync with migration 093.

The settings table is the operator-facing contract: every key must be declared
once, typed, bounded, and mirrored by the seed migration. These tests fail when
the registry and the SQL drift apart.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from backend.core.settings.registry import (
    CATEGORIES,
    REGISTRY,
    SettingValueError,
    UnknownSettingError,
    coerce_mapping,
    coerce_value,
    get_spec,
)

MIGRATION = (
    Path(__file__).resolve().parents[3] / "migrations" / "ddl" / "093_settings_registry.sql"
)

_SEED_ROW = re.compile(r"\('([a-z0-9_.]+)',\s*'(.+)'::jsonb,")


def _seed_rows() -> dict[str, object]:
    content = MIGRATION.read_text(encoding="utf-8")
    rows = {}
    for key, raw in _SEED_ROW.findall(content):
        rows[key] = json.loads(raw)
    return rows


def test_registry_keys_are_unique_and_namespaced():
    assert len(REGISTRY) == len(set(REGISTRY))
    for key in REGISTRY:
        assert "." in key, f"{key} must be namespaced, e.g. retention.*"
        assert key == key.strip().lower()


def test_every_default_passes_its_own_validation():
    for spec in REGISTRY.values():
        assert spec.value_type in {"string", "int", "bool", "json"}
        assert spec.coerce(spec.default) == spec.default


def test_categories_cover_the_whole_registry_exactly_once():
    grouped = [key for keys in CATEGORIES.values() for key in keys]
    assert sorted(grouped) == sorted(REGISTRY)


def test_migration_seeds_every_registry_key_with_the_registry_default():
    seeded = _seed_rows()
    assert set(seeded) == set(REGISTRY), "093 settings seed is out of sync with the registry"
    for key, spec in REGISTRY.items():
        assert seeded[key] == spec.default, f"default for {key} differs from the registry"


def test_int_settings_are_bounded_and_enforced():
    spec = get_spec("retention.outbox_dedup_days")
    assert spec.minimum is not None and spec.maximum is not None
    assert coerce_value(spec.key, 1) == 1
    assert coerce_value(spec.key, 3650) == 3650
    assert coerce_value(spec.key, "45") == 45
    with pytest.raises(SettingValueError):
        coerce_value(spec.key, 0)
    with pytest.raises(SettingValueError):
        coerce_value(spec.key, 3651)
    with pytest.raises(SettingValueError):
        coerce_value(spec.key, 4.5)


def test_bool_settings_accept_stored_json_forms():
    assert coerce_value("domain.ssl_enabled", "false") is False
    assert coerce_value("domain.ssl_enabled", 1) is True
    assert coerce_value("domain.ssl_enabled", True) is True
    with pytest.raises(SettingValueError):
        coerce_value("domain.ssl_enabled", "maybe")


def test_unknown_keys_are_rejected_before_writing():
    with pytest.raises(UnknownSettingError):
        get_spec("retention.does_not_exist")
    with pytest.raises(UnknownSettingError):
        coerce_mapping({"retention.does_not_exist": 1})


def test_invalid_value_in_a_batch_rejects_the_whole_batch():
    with pytest.raises(SettingValueError):
        coerce_mapping(
            {"retention.outbox_dedup_days": 30, "limits.page_size_default": -1}
        )


def test_global_only_settings_are_marked_not_tenant_overridable():
    for key in (
        "retention.outbox_partition_months",
        "retention.outbox_dedup_days",
        "security.session_ttl_hours",
        "domain.primary",
    ):
        assert get_spec(key).tenant_overridable is False
    for key in ("retention.document_years", "sla.default_stage_days", "limits.max_upload_size_mb"):
        assert get_spec(key).tenant_overridable is True


def test_retention_defaults_match_the_approved_decision():
    # Owner decision 2026-12-01: old outbox partitions are dropped (no archive).
    assert get_spec("retention.outbox_partition_months").default == 12
    assert get_spec("retention.outbox_dedup_days").default == 90
    assert get_spec("retention.orphan_storage_days").default == 7
