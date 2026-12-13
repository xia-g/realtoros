"""Unit tests for API-key primitives and the API-key middleware."""

from __future__ import annotations

import uuid

import jwt
import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from backend.config import settings
from backend.core.auth.api_keys import (
    APIKeyPrincipal,
    generate_api_key,
    hash_api_key,
    mint_access_token,
)
from backend.core.middleware.api_key import APIKeyAuthMiddleware


def _principal() -> APIKeyPrincipal:
    return APIKeyPrincipal(
        key_id=uuid.uuid4(),
        key_name="agent-ci",
        user_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        organization_id=uuid.uuid4(),
        role_code="admin",
    )


class TestKeyMaterial:
    def test_generated_key_has_marker_and_prefix(self):
        secret, prefix = generate_api_key()
        assert secret.startswith("reos_")
        assert len(secret) > 32
        assert prefix == secret[:12]
        assert prefix.startswith("reos_")

    def test_hash_is_stable_sha256_hex(self):
        secret, _ = generate_api_key()
        digest = hash_api_key(secret)
        assert len(digest) == 64
        assert digest == hash_api_key(secret)
        assert digest != hash_api_key(secret + "x")
        int(digest, 16)  # lowercase hex only

    def test_two_generated_keys_differ(self):
        first, _ = generate_api_key()
        second, _ = generate_api_key()
        assert first != second


class TestMintedToken:
    def test_claims_match_login_contract(self):
        principal = _principal()
        token = mint_access_token(principal)
        payload = jwt.decode(
            token, settings.SECRET_KEY, algorithms=[settings.JWT_ALGORITHM]
        )
        assert payload["sub"] == str(principal.user_id)
        assert payload["tid"] == str(principal.tenant_id)
        assert payload["role"] == principal.role_code
        assert payload["akid"] == str(principal.key_id)
        assert payload["auth"] == "api_key"
        assert payload["exp"] > payload["iat"]


def _app() -> FastAPI:
    app = FastAPI()

    @app.get("/ping")
    async def ping(request: Request):
        return {
            "authorization": request.headers.get("authorization"),
            "api_key": (request.scope.get("state") or {}).get("api_key"),
        }

    app.add_middleware(APIKeyAuthMiddleware)
    return app


class TestMiddleware:
    def test_valid_key_is_exchanged_for_bearer_token(self, monkeypatch):
        principal = _principal()

        async def fake_resolve(raw):
            assert raw == "reos_valid"
            return principal

        monkeypatch.setattr(
            "backend.core.middleware.api_key.resolve_api_key", fake_resolve
        )
        response = TestClient(_app()).get("/ping", headers={"X-API-Key": "reos_valid"})
        assert response.status_code == 200
        body = response.json()
        assert body["authorization"].startswith("Bearer ")
        assert body["api_key"]["key_id"] == str(principal.key_id)

    def test_invalid_key_is_401_and_never_reaches_route(self, monkeypatch):
        called = False

        async def fake_resolve(raw):
            return None

        async def boom(*_args, **_kwargs):  # pragma: no cover - guard
            nonlocal called
            called = True
            raise AssertionError("route must not run")

        monkeypatch.setattr(
            "backend.core.middleware.api_key.resolve_api_key", fake_resolve
        )
        app = _app()
        app.router.routes[0].endpoint = boom

        response = TestClient(app).get("/ping", headers={"X-API-Key": "reos_bad"})
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "INVALID_API_KEY"
        assert called is False

    def test_resolver_failure_fails_closed_with_503(self, monkeypatch):
        async def fake_resolve(raw):
            raise RuntimeError("db down")

        monkeypatch.setattr(
            "backend.core.middleware.api_key.resolve_api_key", fake_resolve
        )
        response = TestClient(_app()).get("/ping", headers={"X-API-Key": "reos_x"})
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "API_KEY_AUTH_UNAVAILABLE"

    def test_apikey_authorization_scheme_is_accepted(self, monkeypatch):
        principal = _principal()

        async def fake_resolve(raw):
            assert raw == "reos_scheme"
            return principal

        monkeypatch.setattr(
            "backend.core.middleware.api_key.resolve_api_key", fake_resolve
        )
        response = TestClient(_app()).get(
            "/ping", headers={"Authorization": "ApiKey reos_scheme"}
        )
        assert response.status_code == 200
        assert response.json()["api_key"]["key_name"] == principal.key_name

    def test_requests_without_a_key_are_untouched(self):
        response = TestClient(_app()).get("/ping")
        assert response.status_code == 200
        assert response.json() == {"authorization": None, "api_key": None}
