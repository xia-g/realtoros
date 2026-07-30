"""API tests for the Organization Profile endpoints.

Uses FastAPI TestClient with in-memory SQLite database.
Creates a minimal FastAPI app with only the compliance router
to avoid importing the entire backend application.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from compliance.api.di import get_organization_service
from compliance.api.routes import router as compliance_router
from compliance.application.services import OrganizationProfileService
from compliance.infrastructure.persistence.repository import (
    SQLAlchemyOrganizationProfileRepository,
)
from compliance.infrastructure.persistence.tables import Base


# ── Fixtures ─────────────────────────────────────────────────────


@pytest.fixture
def app() -> FastAPI:
    """Create a minimal FastAPI app with only the compliance router."""
    application = FastAPI(title="Compliance Test API")
    application.include_router(compliance_router)
    return application


@pytest.fixture
async def setup_db():
    """Create all tables in an in-memory SQLite database.

    Returns an async_sessionmaker bound to the created engine.
    """
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        echo=False,
    )

    # Remove schema for SQLite compatibility
    for table in list(Base.metadata.tables.values()):
        table.schema = None

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    sessionmaker = async_sessionmaker(
        engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )

    yield sessionmaker, engine

    await engine.dispose()


@pytest.fixture
def client(app: FastAPI, setup_db) -> TestClient:
    """Create TestClient with overridden database dependency."""

    sessionmaker, engine = setup_db

    async def override_get_organization_service():
        async with sessionmaker() as session:
            try:
                repo = SQLAlchemyOrganizationProfileRepository(session)
                service = OrganizationProfileService(repo=repo)
                yield service
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    app.dependency_overrides[get_organization_service] = override_get_organization_service

    with TestClient(app) as c:
        yield c

    app.dependency_overrides.clear()


# ── Tests ────────────────────────────────────────────────────────


class TestOrganizationAPI:
    """E2E tests for Organization Profile API."""

    def test_create_organization(self, client: TestClient):
        """POST /api/v1/organizations → 201."""
        resp = client.post(
            "/api/v1/organizations",
            json={
                "name": 'ООО "Риэлторос"',
                "entity_type": "legal",
                "inn": "7812345678",
                "tax_regime": "usn_income",
                "has_employees": True,
                "has_vat": False,
                "region_code": "78",
                "region_system": "okato",
                "reporting_period": "yearly",
                "settings": {"usn_rate": 6.0},
                "created_by": "test@example.com",
                "source": "api",
            },
        )
        assert resp.status_code == 201
        data = resp.json()
        assert data["name"] == 'ООО "Риэлторос"'
        assert data["entity_type"] == "legal"
        assert data["inn"] == "7812345678"
        assert data["tax_regime"] == "usn_income"
        assert data["version"] == 1
        assert data["status"] == "active"
        assert "organization_id" in data
        assert "created_at" in data
        assert "updated_at" in data

    def test_get_organization(self, client: TestClient):
        """GET /api/v1/organizations/{id} → 200."""
        # Create first
        create_resp = client.post(
            "/api/v1/organizations",
            json={
                "name": "ООО Тест",
                "entity_type": "legal",
                "inn": "1234567890",
                "tax_regime": "osn",
                "created_by": "user",
            },
        )
        assert create_resp.status_code == 201
        org_id = create_resp.json()["organization_id"]

        # Get
        resp = client.get(f"/api/v1/organizations/{org_id}")
        assert resp.status_code == 200
        data = resp.json()
        assert data["organization_id"] == org_id
        assert data["name"] == "ООО Тест"

    def test_get_organization_404(self, client: TestClient):
        """GET /api/v1/organizations/{id} → 404."""
        resp = client.get(f"/api/v1/organizations/{uuid.uuid4()}")
        assert resp.status_code == 404

    def test_update_organization(self, client: TestClient):
        """PUT /api/v1/organizations/{id} → 200."""
        # Create
        create_resp = client.post(
            "/api/v1/organizations",
            json={
                "name": "ООО Старое",
                "entity_type": "legal",
                "inn": "1111111111",
                "tax_regime": "osn",
                "created_by": "user",
            },
        )
        org_id = create_resp.json()["organization_id"]

        # Update
        resp = client.put(
            f"/api/v1/organizations/{org_id}",
            json={
                "name": "ООО Новое",
                "updated_by": "admin",
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["name"] == "ООО Новое"
        assert data["version"] == 2

    def test_archive_organization(self, client: TestClient):
        """POST /api/v1/organizations/{id}/archive → 204."""
        # Create
        create_resp = client.post(
            "/api/v1/organizations",
            json={
                "name": "ООО Для Архивации",
                "entity_type": "legal",
                "inn": "2222222222",
                "tax_regime": "osn",
                "created_by": "user",
            },
        )
        org_id = create_resp.json()["organization_id"]

        # Archive
        resp = client.post(f"/api/v1/organizations/{org_id}/archive")
        assert resp.status_code == 204

    def test_list_organizations_pagination(self, client: TestClient):
        """GET /api/v1/organizations → list with pagination."""
        # Create 3 organizations
        for i in range(3):
            client.post(
                "/api/v1/organizations",
                json={
                    "name": f"Company {i}",
                    "entity_type": "legal",
                    "inn": f"{1234567890 + i:010d}",
                    "tax_regime": "osn",
                    "created_by": "user",
                },
            )

        # List all
        resp = client.get("/api/v1/organizations")
        assert resp.status_code == 200
        data = resp.json()
        assert len(data["organizations"]) == 3
        assert data["total"] == 3

        # Pagination
        resp2 = client.get("/api/v1/organizations?limit=2&offset=0")
        assert resp2.status_code == 200
        assert len(resp2.json()["organizations"]) == 2

    def test_create_organization_validation_error(self, client: TestClient):
        """POST /api/v1/organizations with invalid data → 422."""
        resp = client.post(
            "/api/v1/organizations",
            json={
                "name": "",  # empty name
                "entity_type": "legal",
                "inn": "1234",
                "tax_regime": "osn",
                "created_by": "user",
            },
        )
        assert resp.status_code == 422

    def test_create_organization_duplicate_inn(self, client: TestClient):
        """POST /api/v1/organizations with duplicate INN → 409."""
        client.post(
            "/api/v1/organizations",
            json={
                "name": "First",
                "entity_type": "legal",
                "inn": "7812345678",
                "tax_regime": "usn_income",
                "created_by": "user",
            },
        )
        resp = client.post(
            "/api/v1/organizations",
            json={
                "name": "Second",
                "entity_type": "legal",
                "inn": "7812345678",
                "tax_regime": "usn_income",
                "created_by": "user",
            },
        )
        assert resp.status_code == 409

    def test_archive_non_existent_returns_404(self, client: TestClient):
        """POST /api/v1/organizations/{id}/archive → 404."""
        resp = client.post(f"/api/v1/organizations/{uuid.uuid4()}/archive")
        assert resp.status_code == 404
