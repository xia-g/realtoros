"""Stage 1 + Stage 3 regression tests (DB-free).

Covers:
  * intake adapter-bridge contract (Gate A = C): status ownership, strict maps;
  * schema reproducibility: migration chain 061 → 062 → 063, endpoint DDL gone;
  * D1 tenant isolation: unauthenticated promote/resolve rejected before any DB
    call, and every document_intake read carries a tenant predicate.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.services.document_intake import (
    ACCOUNTING_STATUS_COMPLETED,
    ACCOUNTING_STATUS_PENDING,
    ACCOUNTING_STATUS_PROCESSED,
    FIELD_OWNER,
    PUBLIC_STATUS_ACCEPTED,
    PUBLIC_STATUS_UPLOADED,
    PUBLIC_STATUS_VALIDATED,
    UnmappedStatusError,
    accounting_status_for,
    public_status_for,
)

REPO = Path(__file__).resolve().parents[4]


# ── adapter-bridge contract ──────────────────────────────────────────────


class TestAdapterBridge:
    def test_status_axes_stay_separate(self):
        assert ACCOUNTING_STATUS_PENDING == "pending"
        assert ACCOUNTING_STATUS_COMPLETED == "completed"
        assert ACCOUNTING_STATUS_PROCESSED == "processed"
        assert (PUBLIC_STATUS_UPLOADED, PUBLIC_STATUS_VALIDATED, PUBLIC_STATUS_ACCEPTED) == (
            "UPLOADED",
            "VALIDATED",
            "ACCEPTED",
        )

    def test_explicit_mapping_both_directions(self):
        assert public_status_for(ACCOUNTING_STATUS_PENDING) == PUBLIC_STATUS_UPLOADED
        assert public_status_for(ACCOUNTING_STATUS_COMPLETED) == PUBLIC_STATUS_VALIDATED
        assert accounting_status_for(PUBLIC_STATUS_UPLOADED) == ACCOUNTING_STATUS_PENDING
        assert accounting_status_for(PUBLIC_STATUS_VALIDATED) == ACCOUNTING_STATUS_PENDING
        assert accounting_status_for(PUBLIC_STATUS_ACCEPTED) == ACCOUNTING_STATUS_COMPLETED

    def test_unmapped_status_raises_instead_of_guessing(self):
        with pytest.raises(UnmappedStatusError):
            public_status_for("processed")
        with pytest.raises(UnmappedStatusError):
            accounting_status_for("REJECTED")

    def test_field_ownership_is_declared(self):
        from backend.services.document_intake.adapter import ACCOUNTING, PUBLIC, SHARED

        assert FIELD_OWNER["pipeline_stage"] == PUBLIC
        assert FIELD_OWNER["extracted_fields"] == ACCOUNTING
        assert FIELD_OWNER["company_id"] == SHARED


# ── schema reproducibility (Stage 1) ─────────────────────────────────────


class TestSchemaReproducibility:
    def _migration(self, name: str) -> str:
        return (REPO / "backend/migrations/versions" / name).read_text(encoding="utf-8")

    def test_chain_is_linear_after_061(self):
        m062 = self._migration("062_create_public_companies.py")
        m063 = self._migration("063_create_accounting_document_intake.py")
        assert 'revision: str = "062_create_public_companies"' in m062
        assert 'down_revision: Union[str, Sequence[str], None] = "061_unique_knowledge_revision_number"' in m062
        assert 'revision: str = "063_create_accounting_document_intake"' in m063
        assert 'down_revision: Union[str, Sequence[str], None] = "062_create_public_companies"' in m063

    def test_downgrades_never_drop_data(self):
        for name in ("062_create_public_companies.py", "063_create_accounting_document_intake.py"):
            body = self._migration(name).split("def downgrade()", 1)[1]
            assert "drop_table" not in body and "DROP TABLE" not in body
            assert "DROP INDEX" not in body

    def test_upgrade_verifies_existing_table_instead_of_blind_skip(self):
        m062 = self._migration("062_create_public_companies.py")
        assert "has_table" in m062 and "_REQUIRED_COLUMNS" in m062
        assert "Refusing to continue" in m062

    def test_endpoint_no_longer_creates_schema(self):
        src = (REPO / "backend/api/routes/companies.py").read_text(encoding="utf-8")
        assert "CREATE TABLE" not in src

    def test_authoritative_intake_schema_in_migration(self):
        m063 = self._migration("063_create_accounting_document_intake.py")
        for column in (
            "company_id",
            "file_hash",
            "extracted_text",
            "extracted_fields",
            "events_created",
            "obligations_created",
            "warnings",
            "confidence_auto_promoted",
            "promoted_deal_id",
        ):
            assert column in m063, column
        assert "idx_di_company" in m063


# ── D1 tenant isolation ──────────────────────────────────────────────────


class TestD1TenantIsolation:
    def test_promote_route_requires_authentication(self):
        from backend.api.routes.promote_to_deal import router

        app = FastAPI()
        app.include_router(router)
        client = TestClient(app)
        resp = client.post("/documents/00000000-0000-0000-0000-000000000001/promote-to-deal")
        assert resp.status_code == 403, resp.text

    def test_bind_route_requires_authentication(self):
        from backend.api.routes.promote_to_deal import router

        app = FastAPI()
        app.include_router(router)
        client = TestClient(app)
        resp = client.post(
            "/documents/00000000-0000-0000-0000-000000000001/bind-to-deal/"
            "00000000-0000-0000-0000-000000000002"
        )
        assert resp.status_code == 403, resp.text

    def test_resolve_route_requires_authentication(self):
        from backend.api.routes.deal_resolution import router

        app = FastAPI()
        app.include_router(router)
        client = TestClient(app)
        resp = client.post("/documents/00000000-0000-0000-0000-000000000001/resolve")
        assert resp.status_code == 403, resp.text

    def test_reads_carry_tenant_predicate(self):
        expectations = {
            "backend/api/routes/promote_to_deal.py": "AND company_id = $2",
            "backend/api/routes/deal_resolution.py": "AND company_id = $2",
            "backend/application/deal_application_service.py": "CAST(:company_id AS uuid) IS NULL OR",
            "backend/services/knowledge_runtime/document_projection_layer.py": "p.organization_id = CAST(:organization_id AS text)",
        }
        for rel, marker in expectations.items():
            src = (REPO / rel).read_text(encoding="utf-8")
            assert marker in src, rel

    def test_promote_passes_tenant_company_into_service(self):
        src = (REPO / "backend/api/routes/promote_to_deal.py").read_text(encoding="utf-8")
        assert "promote_to_deal(document_id, company_id=tenant.company_id)" in src

    def test_writes_are_tenant_scoped(self):
        src = (REPO / "backend/api/routes/promote_to_deal.py").read_text(encoding="utf-8")
        assert "UPDATE accounting.document_intake SET promoted_deal_id=$1 WHERE id=$2 AND company_id=$3" in src

    def test_no_hardcoded_credentials_remains(self):
        for rel in ("backend/api/routes/deal_resolution.py", "backend/api/routes/promote_to_deal.py"):
            src = (REPO / rel).read_text(encoding="utf-8")
            assert "realtoros15" not in src, rel


# ── Phase 0.3: tenant→company mapping (independently reviewable) ─────────


class TestPhase03TenantCompanyMapping:
    """Phase 0.3 checkpoint tests: migration 065/066 and single-head invariant."""

    def _read(self, name: str) -> str:
        return (REPO / "backend/migrations/versions" / name).read_text(encoding="utf-8")

    def test_mapping_migrations_present(self):
        """Both Phase 0.3 migrations exist as files."""
        for name in (
            "065_create_company_organization_mapping.py",
            "066_mapping_fk_restrict.py",
        ):
            assert (REPO / "backend/migrations/versions" / name).is_file(), name

    def test_single_head_is_066(self):
        """Alembic reports exactly one head: 066_mapping_fk_restrict."""
        import subprocess, sys
        result = subprocess.run(
            [sys.executable, "-m", "alembic", "heads"],
            cwd=REPO,
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0
        assert "066_mapping_fk_restrict" in result.stdout
        # Single head — no '(head)' markers on other lines
        head_lines = [l for l in result.stdout.splitlines() if "(head)" in l]
        assert len(head_lines) == 1, f"multiple heads: {head_lines}"

    def test_mapping_audit_fks_use_restrict_never_cascade(self):
        """065 must not cascade-delete tenant→company audit history; 066 corrects it."""
        m065 = self._read("065_create_company_organization_mapping.py")
        # The mapping table DDL itself must declare RESTRICT on both FKs.
        assert m065.count("ON DELETE RESTRICT") == 2, m065.count("ON DELETE RESTRICT")
        assert "ON DELETE CASCADE" not in m065.split("_DDL", 1)[-1].split('"""', 2)[1]

        m066 = self._read("066_mapping_fk_restrict.py")
        assert 'revision: str = "066_mapping_fk_restrict"' in m066
        assert 'down_revision: Union[str, Sequence[str], None] = "065_create_company_organization_mapping"' in m066
        assert "ON DELETE RESTRICT" in m066
        assert "fk_mapping_company" in m066 and "fk_mapping_organization" in m066
        # Corrective migration must be idempotent and never rewrite data.
        assert "IF EXISTS" in m066
        assert "UPDATE " not in m066 and "DELETE FROM" not in m066
