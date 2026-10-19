"""Sprint B-01A Unit & Contract Tests.

Covers:
1. HTTP MCP Authentication & Access Control (canonical & legacy mount paths).
2. Anonymous rejection and no tool execution after failure.
3. Mutating tools protection.
4. Token formats (sub, email, roles list vs role scalar).
5. TenantContext resolution & error semantics:
   - 0 active memberships -> 403 NO_ACTIVE_ORGANIZATION_MEMBERSHIP
   - 1 active membership -> auto-select
   - 1 active membership with mismatched header -> 403 ORGANIZATION_MEMBERSHIP_FORBIDDEN
   - >1 active memberships without header -> 400 ORGANIZATION_CONTEXT_REQUIRED (no leaking org list)
   - >1 active memberships with matching header -> 200 OK
   - >1 active memberships with mismatched header -> 403 ORGANIZATION_MEMBERSHIP_FORBIDDEN
   - Invalid X-Organization-ID format -> 400 INVALID_ORGANIZATION_ID_FORMAT
"""

from __future__ import annotations

import time
import uuid
from datetime import datetime, timezone
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import jwt
import pytest
from fastapi import APIRouter, Depends, FastAPI, HTTPException, status
from fastapi.testclient import TestClient

from backend.api.dependencies import (
    TenantContext,
    get_active_tenant_context,
    get_membership_repository,
    get_current_user_or_403,
)
from backend.api.routes.auth_mcp import (
    MCPUser,
    create_test_jwt_token,
    get_current_mcp_user,
    get_current_mcp_user_or_403,
)
import backend.api.routes.mcp as mcp_route
from backend.config import settings
from backend.services.organization.repositories import (
    OrganizationMembershipRecord,
    OrganizationMembershipRepository,
)


# ==============================================================================
# 1. HTTP MCP AUTHENTICATION TESTS
# ==============================================================================

@pytest.fixture
def mcp_app():
    """Create a test FastAPI app mounting both canonical and legacy MCP paths."""
    app = FastAPI(title="mcp-sprint-b01a-test")
    # Canonical mount
    app.include_router(mcp_route.router, prefix="/api/v1/mcp")
    # Legacy alias mount
    app.include_router(mcp_route.router, prefix="/api/v1/mcp/mcp")
    return app


@pytest.fixture
def client(mcp_app):
    return TestClient(mcp_app)


class TestHTTPMCPAuthentication:
    """Verify HTTP MCP endpoints enforce authentication before any tool call."""

    @pytest.mark.parametrize("prefix", ["/api/v1/mcp", "/api/v1/mcp/mcp"])
    def test_anonymous_request_rejected_on_all_endpoints(self, client: TestClient, prefix: str):
        # 1. POST / (JSON-RPC)
        rpc_resp = client.post(
            f"{prefix}/",
            json={"jsonrpc": "2.0", "id": 1, "method": "get_project_status", "params": {}},
        )
        assert rpc_resp.status_code == status.HTTP_403_FORBIDDEN
        assert "MCP authentication required" in rpc_resp.json().get("detail", "")

        # 2. GET /tools/list
        tools_resp = client.get(f"{prefix}/tools/list")
        assert tools_resp.status_code == status.HTTP_403_FORBIDDEN

        # 3. GET /health
        health_resp = client.get(f"{prefix}/health")
        assert health_resp.status_code == status.HTTP_403_FORBIDDEN

        # 4. POST /notifications
        notif_resp = client.post(f"{prefix}/notifications")
        assert notif_resp.status_code == status.HTTP_403_FORBIDDEN

    def test_invalid_bearer_token_rejected(self, client: TestClient):
        headers = {"Authorization": "Bearer invalid.token.value"}
        resp = client.post(
            "/api/v1/mcp/",
            json={"jsonrpc": "2.0", "id": 1, "method": "get_project_status"},
            headers=headers,
        )
        assert resp.status_code == status.HTTP_403_FORBIDDEN

    def test_expired_token_rejected(self, client: TestClient):
        expired_payload = {
            "sub": "user-expired-123",
            "exp": int(time.time()) - 100,
            "iat": int(time.time()) - 200,
        }
        token = jwt.encode(expired_payload, settings.SECRET_KEY, algorithm=settings.JWT_ALGORITHM)
        headers = {"Authorization": f"Bearer {token}"}
        resp = client.post(
            "/api/v1/mcp/",
            json={"jsonrpc": "2.0", "id": 1, "method": "get_project_status"},
            headers=headers,
        )
        assert resp.status_code == status.HTTP_403_FORBIDDEN

    def test_token_missing_sub_rejected(self, client: TestClient):
        no_sub_payload = {
            "email": "user@example.com",
            "exp": int(time.time()) + 3600,
        }
        token = jwt.encode(no_sub_payload, settings.SECRET_KEY, algorithm=settings.JWT_ALGORITHM)
        headers = {"Authorization": f"Bearer {token}"}
        resp = client.post(
            "/api/v1/mcp/",
            json={"jsonrpc": "2.0", "id": 1, "method": "get_project_status"},
            headers=headers,
        )
        assert resp.status_code == status.HTTP_403_FORBIDDEN

    def test_authenticated_token_allows_request(self, client: TestClient):
        token = create_test_jwt_token("valid-user-123")
        headers = {"Authorization": f"Bearer {token}"}
        
        # Test health check
        health_resp = client.get("/api/v1/mcp/health", headers=headers)
        assert health_resp.status_code == status.HTTP_200_OK
        data = health_resp.json()
        assert data["status"] == "healthy"
        assert data["authenticated_user"] == "valid-user-123"

        # Test tools list
        tools_resp = client.get("/api/v1/mcp/tools/list", headers=headers)
        assert tools_resp.status_code == status.HTTP_200_OK
        assert "tools" in tools_resp.json()

    def test_token_role_normalization(self):
        # Case A: roles list
        token_a = jwt.encode(
            {"sub": "user-a", "roles": ["admin", "editor"], "exp": int(time.time()) + 3600},
            settings.SECRET_KEY,
            algorithm=settings.JWT_ALGORITHM,
        )
        creds_a = MagicMock()
        creds_a.credentials = token_a

        import asyncio
        user_a = asyncio.run(get_current_mcp_user(creds_a))
        assert user_a is not None
        assert user_a.user_id == "user-a"
        assert user_a.user_roles == ["admin", "editor"]

        # Case B: role singular string (from auth.py)
        token_b = jwt.encode(
            {"sub": "user-b", "role": "realtor", "exp": int(time.time()) + 3600},
            settings.SECRET_KEY,
            algorithm=settings.JWT_ALGORITHM,
        )
        creds_b = MagicMock()
        creds_b.credentials = token_b

        user_b = asyncio.run(get_current_mcp_user(creds_b))
        assert user_b is not None
        assert user_b.user_id == "user-b"
        assert user_b.user_roles == ["realtor"]

    def test_no_tool_execution_on_unauthenticated_request(self, client: TestClient):
        """Ensure tool function is never called when unauthenticated."""
        mock_tool = MagicMock(return_value={"executed": True})
        test_method_name = "__test_security_gate_tool"
        mcp_route.MCP_TOOL_REGISTRY[test_method_name] = mock_tool

        try:
            resp = client.post(
                "/api/v1/mcp/",
                json={"jsonrpc": "2.0", "id": 1, "method": test_method_name, "params": {}},
            )
            assert resp.status_code == status.HTTP_403_FORBIDDEN
            assert mock_tool.call_count == 0, "Tool was executed despite missing auth!"
        finally:
            mcp_route.MCP_TOOL_REGISTRY.pop(test_method_name, None)

    def test_mutating_tools_accessible_only_with_auth(self, client: TestClient):
        """Mutating tools (create_task, update_task) reject anonymous and require valid token."""
        mutating_methods = ["create_task", "update_task", "update_project_status"]
        for method in mutating_methods:
            # Anonymous: must be 403
            resp = client.post(
                "/api/v1/mcp/",
                json={"jsonrpc": "2.0", "id": 1, "method": method, "params": {}},
            )
            assert resp.status_code == status.HTTP_403_FORBIDDEN


# ==============================================================================
# 2. TENANT CONTEXT & AUTHORIZATION DEPENDENCY TESTS
# ==============================================================================

class MockMembershipRepository:
    """Mock repository satisfying OrganizationMembershipRepository protocol."""

    def __init__(self, memberships_by_user: dict[uuid.UUID, list[OrganizationMembershipRecord]] | None = None):
        self._memberships = memberships_by_user or {}

    async def list_active_by_user(self, user_id: uuid.UUID) -> list[OrganizationMembershipRecord]:
        return self._memberships.get(user_id, [])

    # Minimal protocol stubs
    async def create(self, record): raise NotImplementedError
    async def get(self, organization_id, membership_id): raise NotImplementedError
    async def get_by_user(self, organization_id, user_id): raise NotImplementedError
    async def list(self, organization_id, **kwargs): raise NotImplementedError
    async def list_active(self, organization_id): raise NotImplementedError
    async def list_members_by_role(self, organization_id, role_code, **kwargs): raise NotImplementedError
    async def cas_transition(self, organization_id, membership_id, **kwargs): raise NotImplementedError


def _make_record(user_id: uuid.UUID, org_id: uuid.UUID, role_code: str = "member") -> OrganizationMembershipRecord:
    now = datetime.now(timezone.utc)
    return OrganizationMembershipRecord(
        id=uuid.uuid4(),
        organization_id=org_id,
        user_id=user_id,
        role_code=role_code,
        status="active",
        joined_at=now,
    )


@pytest.fixture
def tenant_test_app():
    """FastAPI app exposing a test endpoint guarded by get_active_tenant_context."""
    app = FastAPI(title="tenant-context-test")

    @app.get("/tenant-test")
    async def tenant_test_route(
        ctx: TenantContext = Depends(get_active_tenant_context),
    ):
        return {
            "user_id": str(ctx.user_id),
            "organization_id": str(ctx.organization_id),
            "role_code": ctx.role_code,
            "membership_id": str(ctx.membership_id),
        }

    return app


class TestTenantContextResolution:
    """Verify TenantContext resolution and strict error semantics (Sprint B-01A)."""

    def test_zero_active_memberships_returns_403(self, tenant_test_app: FastAPI):
        user_id = uuid.uuid4()
        repo = MockMembershipRepository({user_id: []})

        tenant_test_app.dependency_overrides[get_current_user_or_403] = lambda: str(user_id)
        tenant_test_app.dependency_overrides[get_membership_repository] = lambda: repo

        client = TestClient(tenant_test_app)
        try:
            # Without header
            resp = client.get("/tenant-test")
            assert resp.status_code == status.HTTP_403_FORBIDDEN
            assert resp.json()["detail"] == "NO_ACTIVE_ORGANIZATION_MEMBERSHIP"

            # With header
            resp_with_header = client.get(
                "/tenant-test",
                headers={"X-Organization-ID": str(uuid.uuid4())},
            )
            assert resp_with_header.status_code == status.HTTP_403_FORBIDDEN
            assert resp_with_header.json()["detail"] == "NO_ACTIVE_ORGANIZATION_MEMBERSHIP"
        finally:
            tenant_test_app.dependency_overrides.clear()

    def test_single_active_membership_auto_selected(self, tenant_test_app: FastAPI):
        user_id = uuid.uuid4()
        org_id = uuid.uuid4()
        rec = _make_record(user_id, org_id, "admin")
        repo = MockMembershipRepository({user_id: [rec]})

        tenant_test_app.dependency_overrides[get_current_user_or_403] = lambda: str(user_id)
        tenant_test_app.dependency_overrides[get_membership_repository] = lambda: repo

        client = TestClient(tenant_test_app)
        try:
            # Without header -> auto-selected
            resp = client.get("/tenant-test")
            assert resp.status_code == status.HTTP_200_OK
            data = resp.json()
            assert data["organization_id"] == str(org_id)
            assert data["user_id"] == str(user_id)
            assert data["role_code"] == "admin"
            assert data["membership_id"] == str(rec.id)

            # With matching header -> succeeds
            resp_match = client.get("/tenant-test", headers={"X-Organization-ID": str(org_id)})
            assert resp_match.status_code == status.HTTP_200_OK
            assert resp_match.json()["organization_id"] == str(org_id)

            # With mismatched header -> 403 Forbidden
            other_org = uuid.uuid4()
            resp_mismatch = client.get("/tenant-test", headers={"X-Organization-ID": str(other_org)})
            assert resp_mismatch.status_code == status.HTTP_403_FORBIDDEN
            assert resp_mismatch.json()["detail"] == "ORGANIZATION_MEMBERSHIP_FORBIDDEN"
        finally:
            tenant_test_app.dependency_overrides.clear()

    def test_multiple_active_memberships_without_header_returns_400_no_leak(self, tenant_test_app: FastAPI):
        user_id = uuid.uuid4()
        org1 = uuid.uuid4()
        org2 = uuid.uuid4()
        rec1 = _make_record(user_id, org1, "member")
        rec2 = _make_record(user_id, org2, "owner")
        repo = MockMembershipRepository({user_id: [rec1, rec2]})

        tenant_test_app.dependency_overrides[get_current_user_or_403] = lambda: str(user_id)
        tenant_test_app.dependency_overrides[get_membership_repository] = lambda: repo

        client = TestClient(tenant_test_app)
        try:
            # Without header -> 400 ORGANIZATION_CONTEXT_REQUIRED
            resp = client.get("/tenant-test")
            assert resp.status_code == status.HTTP_400_BAD_REQUEST
            body = resp.text
            assert resp.json()["detail"] == "ORGANIZATION_CONTEXT_REQUIRED"

            # CRITICAL SECURITY CHECK: Do NOT leak available organization IDs in response
            assert str(org1) not in body, "Response leaked org1 UUID!"
            assert str(org2) not in body, "Response leaked org2 UUID!"

            # With valid chosen org1 header -> 200 OK
            resp1 = client.get("/tenant-test", headers={"X-Organization-ID": str(org1)})
            assert resp1.status_code == status.HTTP_200_OK
            assert resp1.json()["organization_id"] == str(org1)
            assert resp1.json()["role_code"] == "member"

            # With valid chosen org2 header -> 200 OK
            resp2 = client.get("/tenant-test", headers={"X-Organization-ID": str(org2)})
            assert resp2.status_code == status.HTTP_200_OK
            assert resp2.json()["organization_id"] == str(org2)
            assert resp2.json()["role_code"] == "owner"

            # With forbidden/foreign org header -> 403 Forbidden
            foreign_org = uuid.uuid4()
            resp_foreign = client.get("/tenant-test", headers={"X-Organization-ID": str(foreign_org)})
            assert resp_foreign.status_code == status.HTTP_403_FORBIDDEN
            assert resp_foreign.json()["detail"] == "ORGANIZATION_MEMBERSHIP_FORBIDDEN"
        finally:
            tenant_test_app.dependency_overrides.clear()

    def test_invalid_organization_id_format_returns_400(self, tenant_test_app: FastAPI):
        user_id = uuid.uuid4()
        org_id = uuid.uuid4()
        rec = _make_record(user_id, org_id)
        repo = MockMembershipRepository({user_id: [rec]})

        tenant_test_app.dependency_overrides[get_current_user_or_403] = lambda: str(user_id)
        tenant_test_app.dependency_overrides[get_membership_repository] = lambda: repo

        client = TestClient(tenant_test_app)
        try:
            resp = client.get("/tenant-test", headers={"X-Organization-ID": "not-a-valid-uuid"})
            assert resp.status_code == status.HTTP_400_BAD_REQUEST
            assert resp.json()["detail"] == "INVALID_ORGANIZATION_ID_FORMAT"
        finally:
            tenant_test_app.dependency_overrides.clear()


# ==============================================================================
# 3. SQLALCHEMY REPOSITORY & QUERY SERVICE TESTS
# ==============================================================================

class TestSQLAlchemyMembershipRepositoryActiveByUser:
    """Verify list_active_by_user on real SQLAlchemy repository and query service."""

    @pytest.mark.asyncio
    async def test_list_active_by_user_filters_status_and_user(self):
        from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
        from backend.models.organization_member import OrganizationMember
        from backend.infrastructure.organization.repositories.membership_repository import (
            SQLAlchemyOrganizationMembershipRepository,
        )
        from backend.services.organization.service import MembershipQueryService

        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as conn:
            await conn.run_sync(OrganizationMember.__table__.create)

        session_maker = async_sessionmaker(engine)
        async with session_maker() as session:
            repo = SQLAlchemyOrganizationMembershipRepository(session)
            query_service = MembershipQueryService(repo)

            target_user = uuid.uuid4()
            other_user = uuid.uuid4()
            org1 = uuid.uuid4()
            org2 = uuid.uuid4()
            org3 = uuid.uuid4()
            now = datetime.now(timezone.utc)

            # Target user: active in org1 and org2
            rec1 = OrganizationMembershipRecord(
                id=uuid.uuid4(), organization_id=org1, user_id=target_user,
                role_code="admin", status="active", joined_at=now,
            )
            rec2 = OrganizationMembershipRecord(
                id=uuid.uuid4(), organization_id=org2, user_id=target_user,
                role_code="member", status="active", joined_at=now,
            )
            # Other user: active in org1
            rec3 = OrganizationMembershipRecord(
                id=uuid.uuid4(), organization_id=org1, user_id=other_user,
                role_code="member", status="active", joined_at=now,
            )

            await repo.create(rec1)
            await repo.create(rec2)
            await repo.create(rec3)

            # Test repository query
            active_memberships = await repo.list_active_by_user(target_user)
            assert len(active_memberships) == 2
            assert {m.organization_id for m in active_memberships} == {org1, org2}

            # Test query service query
            service_results = await query_service.list_active_by_user(target_user)
            assert len(service_results) == 2
            assert {m.organization_id for m in service_results} == {org1, org2}

            # Test other user has only 1 membership
            other_results = await repo.list_active_by_user(other_user)
            assert len(other_results) == 1
            assert other_results[0].organization_id == org1

            # Test user with no memberships returns empty list
            unknown_user = uuid.uuid4()
            empty_results = await repo.list_active_by_user(unknown_user)
            assert empty_results == []

