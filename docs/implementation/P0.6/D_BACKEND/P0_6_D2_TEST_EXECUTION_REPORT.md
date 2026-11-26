# REALTOROS — P0.6-D2 AUTOMATED TEST EXECUTION REPORT

**Package:** `pkg-backend-002`  
**Phase:** P0.6-D Backend Architecture Alignment & Implementation  
**Execution Environment:** Linux, Python 3.13.7, pytest 9.1.1, FastAPI 0.140.0, Pydantic 2.13.4  
**Date:** 2026-11-22  
**Database Connection:** ZERO (100% mocked / in-memory isolated execution)  
**Status:** **32 PASSED / 0 FAILED / 0 SKIPPED (100% PASS)**

---

## 1. Test Suite Summary

The automated target test suite in `tests/target/` comprehensively exercises the target-state backend architecture without requiring live PostgreSQL database connections, DDL execution, or external network calls.

```
============================= test session starts ==============================
platform linux -- Python 3.13.7, pytest-9.1.1, pluggy-1.6.0 -- /usr/bin/python3
rootdir: /home/xiag/real-estate-os
configfile: pytest.ini
plugins: anyio-4.14.2, platformdirs-4.13.3, asyncio-1.4.0, typeguard-4.4.2
asyncio: mode=Mode.AUTO
collected 32 items

tests/target/test_ai_autonomy_and_legal_gates.py::test_autonomy_evaluator_levels_and_l5_ban PASSED [  3%]
tests/target/test_ai_autonomy_and_legal_gates.py::test_legal_gates_fail_closed_on_d10_and_d16 PASSED [  6%]
tests/target/test_ai_autonomy_and_legal_gates.py::test_ai_orchestration_human_approval_gates_g1_g5 PASSED [  9%]
tests/target/test_api_routes.py::test_healthz_endpoint PASSED            [ 12%]
tests/target/test_api_routes.py::test_auth_token_issuance PASSED         [ 15%]
tests/target/test_api_routes.py::test_tenant_auth_enforcement_and_unauthorized_rejection PASSED [ 18%]
tests/target/test_api_routes.py::test_crm_and_deal_api_lifecycle PASSED  [ 21%]
tests/target/test_api_routes.py::test_accounting_postings_api_balanced_and_unbalanced PASSED [ 25%]
tests/target/test_api_routes.py::test_ai_tool_execution_api_and_legal_gate PASSED [ 28%]
tests/target/test_application_services.py::test_client_service_lifecycle PASSED [ 31%]
tests/target/test_application_services.py::test_accounting_service_balanced_transaction PASSED [ 34%]
tests/target/test_audit_records.py::test_audit_record_quarterly_partitioning PASSED [ 37%]
tests/target/test_audit_records.py::test_ck_audit_action_type_constraint PASSED [ 40%]
tests/target/test_audit_records.py::test_ck_audit_actor_attribution_constraint PASSED [ 43%]
tests/target/test_audit_records.py::test_audit_recorder_and_context_recording PASSED [ 46%]
tests/target/test_domain_aggregates.py::test_aggregate_optimistic_concurrency_vc1 PASSED [ 50%]
tests/target/test_domain_aggregates.py::test_soft_delete_semantics PASSED [ 53%]
tests/target/test_domain_aggregates.py::test_deal_stage_transition_invariants PASSED [ 56%]
tests/target/test_domain_aggregates.py::test_double_entry_balance_invariant PASSED [ 59%]
tests/target/test_idempotency.py::test_idempotency_store_reservation_and_completion PASSED [ 62%]
tests/target/test_idempotency.py::test_idempotency_payload_hash_conflict PASSED [ 65%]
tests/target/test_outbox_and_dedup.py::test_outbox_event_composite_pk_and_partitioning PASSED [ 68%]
tests/target/test_outbox_and_dedup.py::test_outbox_producer_gapless_sequencing_and_dedup PASSED [ 71%]
tests/target/test_outbox_and_dedup.py::test_outbox_publisher_exponential_backoff_and_dlq PASSED [ 75%]
tests/target/test_outbox_and_dedup.py::test_consumer_dedup_store_idempotency PASSED [ 78%]
tests/target/test_rp_traceability.py::test_complete_rp_principle_coverage PASSED [ 81%]
tests/target/test_rp_traceability.py::test_import_and_verify_all_rp_mapped_aggregates PASSED [ 84%]
tests/target/test_security_and_tenancy.py::test_actor_attribution_validation PASSED [ 87%]
tests/target/test_security_and_tenancy.py::test_jwt_tenant_token_verification PASSED [ 90%]
tests/target/test_security_and_tenancy.py::test_dependency_rejects_header_override PASSED [ 93%]
tests/target/test_security_and_tenancy.py::test_sqlstate_42501_classification PASSED [ 96%]
tests/target/test_security_and_tenancy.py::test_secrets_envelope_encryption PASSED [100%]

============================== 32 passed in 0.71s ==============================
```

---

## 2. Invariant Verification Breakdown

1. **VC-1 Optimistic Concurrency:** Verified that aggregate mutation increments `version` and that out-of-order or stale updates raise `ConcurrencyError` (`test_aggregate_optimistic_concurrency_vc1`).
2. **Double-Entry Balance:** Verified that ledger transactions must balance ($\sum \text{Debit} = \sum \text{Credit}$) to within 0.001 precision or raise `DomainInvariantError` (`test_double_entry_balance_invariant`, `test_accounting_service_balanced_transaction`, `test_accounting_postings_api_balanced_and_unbalanced`).
3. **Dual Actor Attribution:** Verified that `ck_audit_actor_attribution` requires valid `actor_user_id` for `USER` and `actor_service_id` for `SERVICE`/`WORKER` (`test_actor_attribution_validation`, `test_ck_audit_actor_attribution_constraint`).
4. **Tenant Scoping & Security:** Verified that client header `X-Tenant-ID` is unconditionally ignored in favor of verified JWT `tid` claim (`test_dependency_rejects_header_override`, `test_tenant_auth_enforcement_and_unauthorized_rejection`).
5. **AI Autonomy & Legal Gating:** Verified that L5 is unconditionally prohibited, G1-G5 gates suspend consequential actions, and D10/D16 tools are fail-closed pending legal sign-off (`test_autonomy_evaluator_levels_and_l5_ban`, `test_ai_orchestration_human_approval_gates_g1_g5`, `test_legal_gates_fail_closed_on_d10_and_d16`, `test_ai_tool_execution_api_and_legal_gate`).
6. **Outbox Integrity:** Verified gapless sequence allocation per aggregate, global event dedup, truncated exponential backoff with jitter, and DLQ archiving after 5 failed attempts (`test_outbox_event_composite_pk_and_partitioning`, `test_outbox_producer_gapless_sequencing_and_dedup`, `test_outbox_publisher_exponential_backoff_and_dlq`, `test_consumer_dedup_store_idempotency`).
