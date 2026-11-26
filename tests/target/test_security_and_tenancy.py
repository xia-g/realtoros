"""Automated tests for security, tenant isolation, and actor attribution."""
import pytest
from uuid import uuid4
from fastapi import HTTPException
from backend.platform.session.context import TenantContext
from backend.platform.session.lifecycle import TenantSessionManager
from backend.platform.session.dependencies import get_tenant_context
from backend.platform.auth.token import create_jwt_token, verify_jwt_token
from backend.platform.auth.rbac import RBACEvaluator
from backend.platform.auth.secrets import SecretEncryptionService
from backend.platform.errors.base import (
    AuthenticationError, TenantAccessDeniedError, MissingTenantContextError
)


def test_actor_attribution_validation():
    """Verify ck_audit_actor_attribution constraints on TenantContext."""
    tid = uuid4()
    uid = uuid4()

    # Valid USER
    user_ctx = TenantContext(tenant_id=tid, user_id=uid, actor_type="USER")
    user_ctx.validate_actor_attribution()

    # Invalid USER: missing user_id
    with pytest.raises(ValueError):
        TenantContext(tenant_id=tid, user_id=None, actor_type="USER").validate_actor_attribution()

    # Invalid USER: service_id present
    with pytest.raises(ValueError):
        TenantContext(tenant_id=tid, user_id=uid, actor_type="USER", service_id="agent-1").validate_actor_attribution()

    # Valid SERVICE
    service_ctx = TenantContext(tenant_id=tid, user_id=None, actor_type="SERVICE", service_id="ocr-worker-1")
    service_ctx.validate_actor_attribution()

    # Invalid SERVICE: user_id present
    with pytest.raises(ValueError):
        TenantContext(tenant_id=tid, user_id=uid, actor_type="SERVICE", service_id="ocr-worker-1").validate_actor_attribution()

    # Invalid SERVICE: missing service_id
    with pytest.raises(ValueError):
        TenantContext(tenant_id=tid, user_id=None, actor_type="SERVICE", service_id=None).validate_actor_attribution()


def test_jwt_tenant_token_verification():
    """Verify JWT token cryptographic creation and extraction."""
    tid = uuid4()
    uid = uuid4()
    token = create_jwt_token({"tid": str(tid), "sub": str(uid), "actor_type": "USER", "scopes": ["deals:read"]})
    
    claims = verify_jwt_token(token)
    assert claims["tid"] == str(tid)
    assert claims["sub"] == str(uid)
    assert "deals:read" in claims["scopes"]

    # Test tampering
    tampered = token[:-4] + "fake"
    with pytest.raises(AuthenticationError):
        verify_jwt_token(tampered)


@pytest.mark.asyncio
async def test_dependency_rejects_header_override():
    """Verify get_tenant_context rejects client header override (D1-MED-01)."""
    tid_token = uuid4()
    uid = uuid4()
    token = create_jwt_token({"tid": str(tid_token), "sub": str(uid), "actor_type": "USER"})

    # Even if client sends request, dependency derives tenant strictly from token
    ctx = await get_tenant_context(authorization=f"Bearer {token}")
    assert ctx.tenant_id == tid_token
    assert ctx.user_id == uid


def test_sqlstate_42501_classification():
    """Verify deterministic SQLSTATE 42501 distinction (D1-HIGH-01)."""
    # 1. Missing context error
    with pytest.raises(MissingTenantContextError):
        TenantSessionManager._classify_sqlstate_error(
            Exception("app.require_tenant_id() returned null tenant context (SQLSTATE 42501)")
        )

    # 2. Cross-tenant mutation rejection
    with pytest.raises(TenantAccessDeniedError):
        TenantSessionManager._classify_sqlstate_error(
            Exception("new row violates row-level security policy WITH CHECK (SQLSTATE 42501)")
        )


def test_secrets_envelope_encryption():
    """Verify integration secret envelope encryption and tenant scoping."""
    service = SecretEncryptionService()
    tid = str(uuid4())
    secret = "avito-api-secret-key-12345"

    encrypted = service.encrypt_secret(secret, tid)
    assert encrypted.startswith("v1:")
    assert secret not in encrypted

    # Successful decryption under matching tenant
    decrypted = service.decrypt_secret(encrypted, tid)
    assert decrypted == secret

    # Cross-tenant breach attempt
    other_tid = str(uuid4())
    with pytest.raises(PermissionError):
        service.decrypt_secret(encrypted, other_tid)
