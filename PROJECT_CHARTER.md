# PROJECT_CHARTER.md

## Section 1 — Project Identity

| Attribute | Value | Source |
|-----------|-------|--------|
| project_id | `realtoros` | `config/project_identity.yaml` |
| project_name | Real Estate OS | `config/project_identity.yaml` |
| Repository | `/home/xiag/real-estate-os` | `config/project_identity.yaml` |
| MCP server name | RealEstateOS | `config/project_identity.yaml` |
| Branch | `master` | `git branch --show-current` |
| HEAD | `faabf30fe6fead08088f83ba971ba4d154b3e109` | `git rev-parse HEAD` |

## Section 2 — Purpose

**Real Estate OS** is an AI-powered platform for real estate agencies. It provides a knowledge-driven pipeline for processing property documents, managing deals, automating compliance, and handling Russian tax accounting (USN/OSNO/PSN).

### Business Problems Solved

1. **Document processing** — OCR + semantic analysis of real estate contracts (ДКП, acceptance acts, EGRN extracts)
2. **Deal management** — Full deal lifecycle from lead to registration (SALE_APARTMENT, MORTGAGE, RENT, etc.)
3. **Tax accounting** — Russian tax regime automation (USN Доход, USN Доход-Расход, OSNO, Patent)
4. **Compliance checking** — Deal completeness validation against regulatory requirements (Росреестр, ФНС, Минфин)
5. **Knowledge management** — Document-to-knowledge graph pipeline with revision tracking and explainability

### Target Users

- Real estate agents managing deal pipelines
- Accountants handling Russian tax reporting
- Compliance officers validating document packages
- Agency operators overseeing multi-tenant isolation

## Section 3 — Scope

### In Scope

- Document upload, OCR, semantic analysis, and classification
- Deal lifecycle state machine (lead → document_review → ready_for_accounting → completed)
- Multi-tenant organization isolation (1:N company→organization mapping)
- Russian tax accounting (tax regimes, periods, registers, explanations)
- Event-driven accounting with exactly-once reservation
- Document-to-accounting promotion bridge
- Compliance validation against regulatory checkpoints
- Knowledge graph construction with revision history
- Automation task scheduling and execution (feature-flagged)
- Notification delivery (feature-flagged)

### Out of Scope

- Production deployment (NGINX, SSL, DNS — pending)
- Multi-region deployment
- Mobile applications
- Third-party API integrations beyond document import

## Section 4 — Governance

- **Owner authority**: Sole developer / final decision authority
- **Architecture decisions**: Documented in ADRs (`config/adr_registry.yaml`)
- **MCP governance**: Read-only MCP; write interface blocked (no documented MCP write capability)
- **Hermes governance**: Chief Architect & Engineering Task Controller role (proposed)
- **Safety rules**: No destructive database operations without explicit owner authorization; no Git mutations without owner approval

## Section 5 — Version

| Field | Value |
|-------|-------|
| Charter version | 1.0.0 |
| Last updated | 2026-11-20 |
| Evidence references | `config/project_identity.yaml`, `README.md`, `DOMAIN_COMPLETION.md`, `docs/project_status.md` |

---

**Confidence: VERIFIED** — All fields sourced from actual project files.
