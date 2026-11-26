NEXT PRODUCT TASK

Task: User Acceptance Testing — Deployment Validation on Production Infrastructure
Source: roadmap/mvp.md ("Next: Deployment to production / User acceptance testing on 100 clients / 50 properties / 30 deals")
Current status: Infrastructure freeze complete — BACKEND GO, MCP GO, all systems stable. Frontend at :3000, backend at :8090 both running. MCP server operational.
Dependencies: 
  - BACKEND GO (verified: backend.main import contract PASS)
  - MCP GO (verified: project_tools import and functions PASS)  
  - Frontend running at :3000, backend at :8090
  - Database populated: 100 clients, 50 properties, 30 deals, 212 documents
Acceptance criteria:
  - Deployment to production with NGINX reverse proxy
  - User acceptance testing on sample workload (100 clients / 50 properties / 30 deals)
  - MCP → backend/API → read-only smoke test PASS
  - No infrastructure blockers (all infrastructure items CLOSED)
  - Authentication works through existing mechanism
Why this is next: The roadmap explicitly identifies "Deployment to production" and "User acceptance testing" as the immediate next steps after Sprint UI-2 finalization. With infrastructure stabilization complete (infrastructure freeze), the project can now proceed to product-level validation. This is the first product-phase item, not an infrastructure item.
