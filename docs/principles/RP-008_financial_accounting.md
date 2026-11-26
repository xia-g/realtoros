# RP-008 — Financial Accounting

## Principle ID

RP-008

## Name

Financial Accounting

## Owner Approved

Yes

## Business Purpose

Russian tax accounting (USN/OSNO/PSN), ledger posting, tax registers, reconciliation, and event-driven accounting with exactly-once reservation.

## Scope

- Tax regime management (USN/OSNO/PSN)
- Tax period management (monthly/quarterly/yearly)
- Accounting event creation with identity reservation
- Ledger posting (double-entry)
- Tax register management
- Reporting and reconciliation

## Out-of-Scope Boundaries

- Multi-currency accounting beyond RUB
- International tax compliance
- Audit firm integration

## Functional Expectations

Russian tax accounting with event-driven creation, ledger posting, tax registers, reporting, and reconciliation. Exactly-once event creation with deterministic fingerprinting.

## Acceptance Criteria

- Tax regime management (USN/OSNO/PSN)
- Tax period management (monthly/quarterly/yearly)
- Accounting event creation with identity reservation (UNIQUE event_fingerprint, scope)
- Ledger posting (double-entry debit/credit invariants)
- Tax register management
- Reporting and reconciliation

## Backend Modules

- backend/accounting/orchestrator/
- backend/services/accounting/
- backend/accounting/ledger/
- backend/accounting/tax/
- backend/accounting/report/
- backend/accounting/reconciliation/
- backend/accounting/rules/

## Frontend Modules

- frontend/ (Next.js App Router)

## Database Objects

- accounting.tax_regime
- accounting.tax_period
- accounting.accounting_batch
- accounting.accounting_event (partitioned by RANGE event_date)
- accounting.accounting_decision
- accounting.decision_explanation
- accounting.recognition_snapshot
- accounting.event_transaction
- accounting.event_document
- accounting.event_identity_reservation
- accounting.chart_of_accounts
- accounting.ledger_entry
- accounting.ledger_line
- accounting.posting_batch
- accounting.posting_decision_link
- accounting.tax_policy
- accounting.tax_policy_version
- accounting.tax_rule
- accounting.tax_assignment
- accounting.tax_register
- accounting.tax_register_entry
- accounting.tax_explanation

## API Endpoints

- backend/api/routes/accounting.py
- backend/accounting/tax/api/routes.py
- backend/accounting/report/routes.py
- backend/accounting/reconciliation/routes.py
- backend/accounting/ledger/api/routes.py

## Related Principles

RP-001, RP-003, RP-009, RP-013, RP-017

## Automated Tests

- 99 unit accounting tests
- 1172 unit automation tests
- 16 concurrent worker tests
- G1–G10 idempotency tests (10/10)

## Verification Evidence

- P4-05.2B-R4 (idempotency verified)
- P4-05.2B-AR1 (9 critical safety invariants verified)
- create_canary.py lines 148-154 (ON CONFLICT DO NOTHING + retry loop)
- Migration 070 (event_identity_reservation table with UNIQUE(event_fingerprint, scope))

## Current Status

PARTIAL

## Confidence

PARTIALLY VERIFIED
