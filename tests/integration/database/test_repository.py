"""Integration tests validating AGGREGATE_TABLE_REGISTRY mappings resolve to real PostgreSQL tables + PKs."""

from __future__ import annotations

from typing import Any, Dict

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.platform.database.postgres_repository import AGGREGATE_TABLE_REGISTRY

# Each entry: (aggregate_name, schema, table, pk_column)
REGISTRY_CASES = [
    (aggregate_name, schema, table, pk_column)
    for aggregate_name, (schema, table, pk_column) in AGGREGATE_TABLE_REGISTRY.items()
]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "aggregate_name,schema,table,pk_column",
    REGISTRY_CASES,
    ids=[f"{name}::{schema}.{table}" for name, schema, table, _ in REGISTRY_CASES],
)
async def test_all_aggregate_registry_mappings_resolve_valid_tables(
    session_factory: Any,
    aggregate_name: str,
    schema: str,
    table: str,
    pk_column: str,
) -> None:
    """Every AGGREGATE_TABLE_REGISTRY entry must resolve to an existing table with its PK column in the catalog."""
    async with session_factory() as session:  # type: AsyncSession
        table_exists = await session.execute(
            text(
                """
                SELECT 1
                FROM information_schema.tables
                WHERE table_schema = :schema AND table_name = :table
                LIMIT 1
                """
            ),
            {"schema": schema, "table": table},
        )
        assert table_exists.first() is not None, (
            f"Aggregate {aggregate_name!r}: table {schema}.{table} does not exist in PostgreSQL catalog"
        )

        pk_exists = await session.execute(
            text(
                """
                SELECT 1
                FROM information_schema.columns
                WHERE table_schema = :schema
                  AND table_name = :table
                  AND column_name = :pk
                LIMIT 1
                """
            ),
            {"schema": schema, "table": table, "pk": pk_column},
        )
        assert pk_exists.first() is not None, (
            f"Aggregate {aggregate_name!r}: PK column {schema}.{table}.{pk_column} does not exist"
        )
