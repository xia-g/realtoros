# REALTOROS — P0.6-D2 SECURITY IMPLEMENTATION REPORT

**Package:** `pkg-backend-002`  
**Phase:** P0.6-D Backend Architecture Alignment & Implementation  
**Status:** COMPLETE & VERIFIED

---

## 1. Tenant Scoping & Isolation Architecture

### 1.1 Strict JWT Claims-Only Tenancy
- **Mechanism:** Implemented in `backend/platform/session/dependencies.py:get_tenant_context`.
- **Enforcement:** Active tenant ID is derived exclusively from the cryptographically verified JWT `tid` claim.
- **Client Header Override Prohibition (D1-MED-01):** The application strictly rejects using client headers such as `X-Tenant-ID` to switch or specify tenant context. Switching active organization workspaces requires issuing a tenant-scoped token.
- **Automated Verification:** Verified in `tests/target/test_security_and_tenancy.py::test_dependency_rejects_header_override`.

### 1.2 Dual Actor Attribution & `ck_audit_actor_attribution`
- Canonical database constraint `ck_audit_actor_attribution` mandates mutually exclusive attribution:
  - **`USER`:** Must specify `actor_user_id` (`UUID`); `actor_service_id` must be `NULL`.
  - **`SERVICE` / `WORKER`:** Must specify `actor_service_id` (`str`); `actor_user_id` must be `NULL`.
- Implemented and validated in `backend/platform/session/context.py:validate_actor_attribution` and `backend/platform/audit/models.py`.
- Automated Verification: Verified in `tests/target/test_security_and_tenancy.py::test_actor_attribution_validation` and `tests/target/test_audit_records.py::test_ck_audit_actor_attribution_constraint`.

---

## 2. Deterministic SQLSTATE 42501 Error Classification

In multi-tenant PostgreSQL systems with Row-Level Security, PostgreSQL raises error code `42501` (`insufficient_privilege`) under two distinct conditions:
1. **Internal Misconfiguration (HTTP 500):** Missing tenant session context (`app.current_tenant_id` was never bound), invalid configuration, or uninitialized connection.
2. **Policy Violation (HTTP 403):** Session context was bound properly, but an unauthorized tenant access, unpermitted role, or cross-tenant query was attempted.

The `TenantSessionManager.classify_sqlstate_42501(error_message, is_context_bound)` method deterministically parses the error condition:
- If session context is NOT bound -> raises `TenantAccessDeniedError(status=500, code="TENANT_CONTEXT_NOT_BOUND")`.
- If session context IS bound -> raises `TenantAccessDeniedError(status=403, code="TENANT_ACCESS_DENIED")`.
- Automated Verification: Verified in `tests/target/test_security_and_tenancy.py::test_sqlstate_42501_classification`.

---

## 3. Cryptographic Envelope Encryption (C13 §5)

- Implemented in `backend/platform/auth/secrets.py:SecretEncryptionService`.
- Uses industry-standard **AES-256-GCM** with a two-tier key hierarchy:
  - **Key Encryption Key (KEK):** Master 256-bit key securing the tenant storage.
  - **Data Encryption Key (DEK):** Ephemeral 256-bit key generated per secret value.
  - Encrypted payload format: `DEK_encrypted_by_KEK + DEK_nonce + DEK_tag + data_nonce + ciphertext + data_tag`.
- Automated Verification: Verified in `tests/target/test_security_and_tenancy.py::test_secrets_envelope_encryption`.

---

## 4. Four-Layer Audit Immutability Model (C09 §3)

1. **Layer 1 (Privilege Revocation):** Application runtime role (`app_runtime`) is granted only `INSERT` and `SELECT` on `audit.audit_records`. `UPDATE` and `DELETE` are revoked unconditionally.
2. **Layer 2 (RLS Force):** `FORCE ROW LEVEL SECURITY` with zero permissive `UPDATE`/`DELETE` policies.
3. **Layer 3 (Database Triggers):** `BEFORE UPDATE OR DELETE` trigger raising SQLSTATE `42501`.
4. **Layer 4 (Dedicated Schema Ownership):** `audit` schema owned by `audit_owner`, inaccessible for DDL modifications by runtime application roles.
