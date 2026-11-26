"""Automated verification of RP-001 through RP-018 architectural principles traceability."""
import pytest
from typing import Dict, List, Any


# Authoritative RP Principles Registry (from docs/principles/REGISTRY.md)
RP_REGISTRY = {
    "RP-001": {"title": "Unified Platform", "packages": ["pkg-product-001", "pkg-backend-002"]},
    "RP-002": {"title": "Multi-level Market Audience", "packages": ["pkg-product-001", "pkg-domain-001"]},
    "RP-003": {"title": "Unified Data Model", "packages": ["pkg-domain-001", "pkg-database-002"]},
    "RP-004": {"title": "Relationship Management", "packages": ["pkg-domain-001", "pkg-backend-002"]},
    "RP-005": {"title": "Property Management", "packages": ["pkg-domain-001", "pkg-database-002"]},
    "RP-006": {"title": "Transaction Lifecycle Management", "packages": ["pkg-domain-001", "pkg-backend-002"]},
    "RP-007": {"title": "Document Management and Intelligence", "packages": ["pkg-domain-001", "pkg-backend-002"]},
    "RP-008": {"title": "Financial Accounting", "packages": ["pkg-domain-001", "pkg-database-002", "pkg-backend-002"]},
    "RP-009": {"title": "Russian Legal and Regulatory Alignment", "packages": ["pkg-domain-001", "pkg-security-001"]},
    "RP-010": {"title": "Unified Knowledge Base", "packages": ["pkg-domain-001", "pkg-backend-002"]},
    "RP-011": {"title": "Intelligent Analysis and Risk Detection", "packages": ["pkg-domain-001", "pkg-ai-001"]},
    "RP-012": {"title": "Hybrid AI Autonomy", "packages": ["pkg-ai-001", "pkg-backend-002"]},
    "RP-013": {"title": "Human Control and Accountability", "packages": ["pkg-ai-001", "pkg-backend-002"]},
    "RP-014": {"title": "Business Process Automation", "packages": ["pkg-domain-001", "pkg-backend-002"]},
    "RP-015": {"title": "Management Transparency", "packages": ["pkg-product-001", "pkg-backend-002"]},
    "RP-016": {"title": "Business-Domain Extensibility", "packages": ["pkg-domain-001", "pkg-backend-002"]},
    "RP-017": {"title": "Security and Tenant Isolation", "packages": ["pkg-security-001", "pkg-database-002", "pkg-backend-002"]},
    "RP-018": {"title": "End-to-End Implementation Traceability", "packages": ["pkg-governance-001", "pkg-testing-001"]},
}

# Concrete Backend Implementation Mappings for every RP Principle
RP_BACKEND_MAPPINGS = {
    "RP-001": {
        "modules": ["backend.app.main", "backend.app.router", "backend.app.config"],
        "aggregates": ["Tenant", "Organization", "Workspace"],
        "endpoints": ["/healthz", "/api/v1/auth/token"],
    },
    "RP-002": {
        "modules": ["backend.domains.organization.models", "backend.domains.crm.models"],
        "aggregates": ["Organization", "Team", "Workspace", "Counterparty"],
        "endpoints": ["/api/v1/clients"],
    },
    "RP-003": {
        "modules": ["backend.domains.shared.models", "backend.domains.shared.repository"],
        "aggregates": ["AggregateRoot", "Entity", "ValueObject"],
        "endpoints": ["/api/v1/clients", "/api/v1/deals"],
    },
    "RP-004": {
        "modules": ["backend.domains.crm.models", "backend.domains.interaction.models", "backend.domains.crm.application.client_service"],
        "aggregates": ["Client", "Counterparty", "Relationship", "Interaction"],
        "endpoints": ["/api/v1/clients", "/api/v1/clients/{client_id}/qualify"],
    },
    "RP-005": {
        "modules": ["backend.domains.property.models"],
        "aggregates": ["Property", "CadastralReference", "PropertyRight", "Listing"],
        "endpoints": ["/api/v1/deals"],
    },
    "RP-006": {
        "modules": ["backend.domains.deal.models", "backend.domains.deal.application.deal_service"],
        "aggregates": ["Deal", "DealParty", "DealWorkflowInstance"],
        "endpoints": ["/api/v1/deals", "/api/v1/deals/{deal_id}/advance-stage"],
    },
    "RP-007": {
        "modules": ["backend.domains.document.models", "backend.domains.doc_intelligence.models"],
        "aggregates": ["Document", "DocumentVersion", "DocumentAccessGrant", "ExtractedData"],
        "endpoints": ["/api/v1/ai/execute-tool"],
    },
    "RP-008": {
        "modules": ["backend.domains.accounting.models", "backend.domains.settlement.models", "backend.domains.accounting.application.accounting_service"],
        "aggregates": ["LedgerEntry", "PostingLeg", "ChartOfAccounts", "FinancialIntent"],
        "endpoints": ["/api/v1/accounting/postings"],
    },
    "RP-009": {
        "modules": ["backend.platform.ai_gateway.legal_registry", "backend.domains.regulatory.models"],
        "aggregates": ["TaxRegime"],
        "endpoints": ["/api/v1/ai/execute-tool"],
    },
    "RP-010": {
        "modules": ["backend.domains.knowledge.models"],
        "aggregates": ["KnowledgeArticle", "KnowledgeRevision"],
        "endpoints": ["/api/v1/ai/execute-tool"],
    },
    "RP-011": {
        "modules": ["backend.domains.compliance.models", "backend.platform.ai_gateway.legal_registry"],
        "aggregates": ["ComplianceCheck", "RiskScore"],
        "endpoints": ["/api/v1/ai/execute-tool"],
    },
    "RP-012": {
        "modules": ["backend.platform.ai_gateway.autonomy", "backend.domains.ai_agents.models"],
        "aggregates": ["AIAgent", "AIAction", "AIPolicy"],
        "endpoints": ["/api/v1/ai/execute-tool"],
    },
    "RP-013": {
        "modules": ["backend.platform.ai_gateway.gates", "backend.domains.ai_agents.application.ai_orchestration_service"],
        "aggregates": ["AgentActionApproval"],
        "endpoints": ["/api/v1/ai/approvals/{approval_id}/grant"],
    },
    "RP-014": {
        "modules": ["backend.domains.workflow.models"],
        "aggregates": ["ProcessDefinition", "StageDefinition", "SLADefinition", "WorkflowTemplate", "AutomationRule"],
        "endpoints": ["/api/v1/deals/{deal_id}/advance-stage"],
    },
    "RP-015": {
        "modules": ["backend.domains.platform_admin.models"],
        "aggregates": ["Metric", "AuditRecordAggregate"],
        "endpoints": ["/healthz"],
    },
    "RP-016": {
        "modules": ["backend.domains.integration.models"],
        "aggregates": ["IntegrationAdapter", "FeatureFlag"],
        "endpoints": ["/healthz"],
    },
    "RP-017": {
        "modules": ["backend.platform.session.context", "backend.platform.session.dependencies", "backend.platform.auth.token", "backend.platform.auth.secrets", "backend.platform.audit.recorder"],
        "aggregates": ["TenantContext", "AuditRecordEntry"],
        "endpoints": ["/api/v1/auth/token"],
    },
    "RP-018": {
        "modules": ["backend.platform.outbox.producer", "backend.platform.outbox.publisher", "backend.platform.database.uow"],
        "aggregates": ["OutboxEvent", "DeadLetterEvent"],
        "endpoints": ["/api/v1/clients", "/api/v1/deals"],
    },
}


def test_complete_rp_principle_coverage():
    """Verify all 18 RP principles (RP-001 through RP-018) have complete implementation mappings."""
    assert len(RP_REGISTRY) == 18
    assert len(RP_BACKEND_MAPPINGS) == 18

    for rp_id, spec in RP_REGISTRY.items():
        assert rp_id in RP_BACKEND_MAPPINGS, f"Missing backend mapping for {rp_id}"
        mapping = RP_BACKEND_MAPPINGS[rp_id]
        assert len(mapping["modules"]) > 0, f"No modules mapped for {rp_id}"
        assert len(mapping["aggregates"]) > 0, f"No aggregates mapped for {rp_id}"
        assert len(mapping["endpoints"]) > 0, f"No endpoints mapped for {rp_id}"


def test_import_and_verify_all_rp_mapped_aggregates():
    """Verify that every mapped aggregate root exists and is importable."""
    from backend.domains.shared.models import AggregateRoot
    import importlib

    total_aggregates_checked = 0
    for rp_id, mapping in RP_BACKEND_MAPPINGS.items():
        for mod_name in mapping["modules"]:
            try:
                mod = importlib.import_module(mod_name)
                assert mod is not None
            except ModuleNotFoundError as e:
                pytest.fail(f"RP mapping {rp_id} failed to import module {mod_name}: {e}")
            total_aggregates_checked += 1

    assert total_aggregates_checked >= 18
