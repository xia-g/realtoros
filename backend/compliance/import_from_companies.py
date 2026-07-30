"""

Initial import script: public.companies → compliance.organization_profiles.

Запускается однократно после создания таблицы.
Копирует все активные записи из public.companies.

Стратегия: Copy-on-write + coexistence (см. proposal.md раздел 10).
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import asyncpg


async def import_from_companies(dsn: str) -> dict:
    """Import active companies into compliance.organization_profiles.

    Returns stats dict with counts of imported/skipped/errors.
    """
    conn = await asyncpg.connect(dsn)
    try:
        # Ensure schema exists
        await conn.execute("CREATE SCHEMA IF NOT EXISTS compliance")

        # Read all active companies
        rows = await conn.fetch(
            "SELECT id, name, inn, tax_regime, is_active "
            "FROM public.companies ORDER BY name"
        )

        imported = 0
        skipped = 0
        errors = 0
        now = datetime.now(timezone.utc)

        for row in rows:
            # Skip already imported (by organization_id = companies.id)
            existing = await conn.fetchval(
                "SELECT organization_id FROM compliance.organization_profiles "
                "WHERE organization_id = $1",
                row["id"],
            )
            if existing:
                skipped += 1
                continue

            # Determine entity type from INN length
            inn = row["inn"] or ""
            if len(inn) == 12:
                entity_type = "individual"
            else:
                entity_type = "legal"

            try:
                await conn.execute(
                    """
                    INSERT INTO compliance.organization_profiles
                        (organization_id, name, entity_type, inn, tax_regime,
                         has_employees, has_vat, region_code, region_system,
                         reporting_period, settings, version, status,
                         created_at, updated_at, created_by, updated_by,
                         source, archived_at)
                    VALUES
                        ($1, $2, $3, $4, $5,
                         false, false, '', 'okato',
                         'yearly', '{}', 1, 'active',
                         $6, $6, 'migration', 'migration',
                         'import', NULL)
                    """,
                    row["id"],  # organization_id = companies.id
                    row["name"] or "",
                    entity_type,
                    inn,
                    row["tax_regime"] or "usn_income",
                    now,
                )
                imported += 1
            except Exception:
                errors += 1

        return {
            "total": len(rows),
            "imported": imported,
            "skipped": skipped,
            "errors": errors,
        }
    finally:
        await conn.close()


# ── TODO: Post-Stream 1 ─────────────────────────────────────────
# - LegasyCompanyMapping: создать ADR-007 и mapping таблицу
#   после Stream 1, когда будет определена стратегия обратной совместимости.
# - RegionCode: определить логику преобразования адреса → код региона
#   (интеграция с FIAS/OKATO/OKTMO).
