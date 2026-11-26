# RealtorOS AI Agent Roles — Documentation

## Overview

This document describes the AI agent role system for RealtorOS. The role system is a **routing layer** that separates:

| 1. **ROLE** — type of work / required competence
| 2. **MODEL** — specific LLM assigned to execute tasks in that role

This design allows:
- Cheap models for simple tasks (L0-L1)
- Escalation to stronger models for complex tasks (L3-L4)
- Explicit role boundaries to prevent scope creep
- Clear authority hierarchy for architectural decisions

## Current Model Routing

| Role | L0 | L1 | L2 | L3 | L4 | Paid Escalation |
|------|----|----|----|----|----|-----------------|
| CODER | nemotron-super | nemotron-super | nemotron-super | glm-5-3 | glm-5-3 | deepseek-reasoner |
| SENIOR_CODER | nemotron-super | nemotron-super | nemotron-super | glm-5-3 | glm-5-3 | deepseek-reasoner |
| DEVOPS | nemotron-super | nemotron-super | nemotron-super | glm-5-3 | glm-5-3 | deepseek-reasoner |
| ARCHITECT | nemotron-super | nemotron-super | nemotron-super | glm-5-3 | glm-5-3 | deepseek-reasoner |
| FORENSIC | nemotron-super | nemotron-super | nemotron-super | glm-5-3 | glm-5-3 | deepseek-reasoner |
| QA | nemotron-super | nemotron-super | nemotron-super | glm-5-3 | glm-5-3 | deepseek-reasoner |
| RESEARCHER | nemotron-super | nemotron-super | nemotron-super | glm-5-3 | glm-5-3 | deepseek-reasoner |
| RELEASE_MANAGER | nemotron-super | nemotron-super | nemotron-super | glm-5-3 | glm-5-3 | deepseek-reasoner |
| SECURITY_REVIEWER | nemotron-super | nemotron-super | nemotron-super | glm-5-3 | glm-5-3 | deepseek-reasoner |

## Free Model Pool (availability unconfirmed unless noted)

- **NVIDIA/nemotron-3-super-120b-a12b** (provider: nvidia_nim) - FREE (confirmed) — main route, highest free token quota
- **GLM/glm-4.7** (provider: glm) - FREE (unconfirmed) — GLM 4.7 Flash, limited free quota, use selectively
- **GLM/glm-5.3** (provider: glm) - FREE (unconfirmed) — GLM 5.3, free escalation option
- **DeepSeek/deepseek-chat** (provider: deepseek) - FREE (unconfirmed) — free DeepSeek alternative

## Paid Model Pool (availability unconfirmed)

- **DeepSeek/deepseek-reasoner** (provider: deepseek) - PAID (unconfirmed) — paid DeepSeek Reasoner
- **GLM/UNKNOWN** (provider: glm) - PAID (unknown model ID) — placeholder for paid GLM models (not used)

## Cost Policy

- **FREE FIRST**: Use free models as default for all task levels
- **PAID ONLY WHEN JUSTIFIED**: Use paid models only when:
  - Free model capabilities insufficient for task requirements
  - Escalation rules triggered and free fallback inadequate
  - Task is critical and output quality justifies cost
- **QUALITY > COST** for L3/L4, architecture, forensic, security, production incidents, destructive operations, migration risk, unresolved contradictions, repeated failure

## Escalation Policy

### Automatic Escalation Triggers

The following conditions automatically trigger escalation to a stronger model:

- Architectural contradiction
- Unresolved evidence conflict
- Production data risk
- Destructive operation
- Security-sensitive change
- Migration affecting existing data
- Concurrency/race-condition uncertainty
- Failure after two reasonable attempts
- Inability to reproduce
- Uncertainty between multiple root causes
- Change affecting multiple bounded contexts
- Task explicitly marked L3/L4

### Escalation Mechanics

For a given role and task level, the configuration defines:
- **primary**: model used under default policy (MODEL POLICY: DEFAULT)
- **fallback**: model used when escalation is triggered AND paid_escalation is empty
- **paid_escalation**: model used when escalation is triggered AND paid_escalation is set (non-empty)

If no escalation triggers are met, the primary model is used.

When escalation triggers are met:
- If `paid_escalation` is non-empty, that model is used.
- Else, if `fallback` is non-empty, that model is used.
- Else, the primary model is used (no change).

### Examples from current configuration

- **L0–L1**: primary = nemotron-super, fallback = nemotron-super, paid_escalation = (empty)
  → Escalation does nothing; always uses nemotron-super.
- **L2**: primary = nemotron-super, fallback = (empty), paid_escalation = (empty)
  → Escalation does nothing; always uses nemotron-super.
  → To use glm-4-7 or deepseek-chat selectively, the user must temporarily change the primary model for the role/level (e.g., by editing config) or use a custom prompt outside the automated routing.
- **L3–L4**: primary = nemotron-super, fallback = glm-5-3, paid_escalation = deepseek-reasoner
  → If escalation triggers are met, the system uses deepseek-reasoner (paid).
  → To use the free glm-5-3 model instead, set paid_escalation to empty.
  → To use deepseek-chat (free) as an escalation alternative, set paid_escalation to deepseek-chat (temporarily).

### Quota Awareness

The system does **not** automatically track free token quotas. Agents must manually consider quota usage when deciding to use glm-4-7 or deepseek-chat. Documentation recommends using glm-4-7 only when the limited quota is appropriate and not wasted on trivial operations.

## Role Definitions

### CODER

**Description**: Regular implementation of code, bugfixes, unit tests, refactoring, local changes, CRUD/API implementation, simple migrations

**Task Levels**:
- L0: Trivial (grep, formatting, simple search, status read)
- L1: Routine (simple bugfix, unit test, config inspection)
- L2: Engineering (feature implementation, integration, migration review)
- L3: Complex (backend, concurrency, runtime architecture, cross-module changes)
- L4: Critical (architectural change, production incident, security-critical change, destructive operation)

**Escalation Rules**:
- Architectural contradiction
- Concurrency/race-condition uncertainty
- Failure after two reasonable attempts
- Inability to reproduce
- Uncertainty between multiple root causes

**Role Boundaries**:
- NOT an architect (architectural decisions require ARCHITECT role)
- NOT a devops specialist (deployment requires DEVOPS role)
- NOT a forensic investigator (forensic analysis requires FORENSIC role)
- NOT a QA specialist (test design requires QA role)
- NOT a release manager (rollout requires RELEASE_MANAGER role)
- NOT a security reviewer (security review requires SECURITY_REVIEWER role)

### SENIOR CODER

**Description**: Complex backend, multiple related modules, concurrency, transaction semantics, complex integration changes, code changes with architectural consequences

**Task Levels**:
- L0: Trivial
- L1: Routine
- L2: Engineering
- L3: Complex
- L4: Critical

**Escalation Rules**:
- Architectural contradiction
- Concurrency/race-condition uncertainty
- Transaction semantics changes
- Multi-module integration
- Failure after two reasonable attempts

**Role Boundaries**:
- Same boundaries as CODER (not an architect, not a devops, etc.)
- Focus on complexity rather than role itself

### DEVOPS

**Description**: Linux, systemd, nginx, deployment, networking, TLS, Docker, environment, runtime diagnostics, process/service management

**Task Levels**:
- L0: Trivial (status read, simple grep)
- L1: Routine (config inspection, simple deployment)
- L2: Engineering (regular deployment, nginx config, TLS)
- L3: Complex (multi-service orchestration, runtime architecture)
- L4: Critical (production incident, security-critical deployment, data migration)

**Escalation Rules**:
- Security-sensitive change
- Destructive operation
- Production incident
- Concurrency/race-condition uncertainty
- Failure after two reasonable attempts

**Role Boundaries**:
- NOT an architect (architectural decisions require ARCHITECT role)
- NOT a coder (code changes require CODER role)
- NOT a forensic investigator (forensic analysis requires FORENSIC role)
- NOT a QA specialist (test design requires QA role)
- NOT a release manager (rollout requires RELEASE_MANAGER role)
- NOT a security reviewer (security review requires SECURITY_REVIEWER role)

### ARCHITECT

**Description**: Architecture, ADR, bounded contexts, system boundaries, contracts, lifecycle, event architecture, data ownership, architectural trade-offs

**Task Levels**:
- L0: Trivial
- L1: Routine
- L2: Engineering
- L3: Complex
- L4: Critical (architectural contradiction, production incident, security-critical change)

**Escalation Rules**:
- Architectural contradiction
- Unresolved evidence conflict
- Production data risk
- Destructive operation
- Security-sensitive change
- Migration affecting existing data
- Uncertainty between multiple root causes

**Role Boundaries**:
- NOT a coder (code changes require CODER role)
- NOT a devops specialist (deployment requires DEVOPS role)
- NOT a forensic investigator (forensic analysis requires FORENSIC role)
- NOT a QA specialist (test design requires QA role)
- NOT a release manager (rollout requires RELEASE_MANAGER role)
- NOT a security reviewer (security review requires SECURITY_REVIEWER role)

**Authority Hierarchy** (realtoros authority hierarchy):
1. Accepted ADRs and design documents
2. Actual source code, migrations, APIs, tests
3. Runtime/DB/deployed configuration
4. Rollout/Product Pilot evidence
5. MCP-derived context

### FORENSIC

**Description**: Root cause analysis, investigation, code archaeology, repository archaeology, runtime-vs-source reconciliation, evidence collection, contradiction detection, classification UNKNOWN / CONFLICT / PROVEN

**Task Levels**:
- L0: Trivial
- L1: Routine
- L2: Engineering
- L3: Complex
- L4: Critical

**Escalation Rules**:
- Architectural contradiction
- Unresolved evidence conflict
- Production data risk
- Destructive operation
- Security-sensitive change
- Migration affecting existing data
- Concurrency/race-condition uncertainty
- Failure after two reasonable attempts
- Inability to reproduce
- Uncertainty between multiple root causes
- Change affecting multiple bounded contexts

**Role Boundaries**:
- NOT a coder (code changes require CODER role)
- NOT an architect (architectural decisions require ARCHITECT role)
- NOT a devops specialist (deployment requires DEVOPS role)
- NOT a QA specialist (test design requires QA role)
- NOT a release manager (rollout requires RELEASE_MANAGER role)
- NOT a security reviewer (security review requires SECURITY_REVIEWER role)

**Write Prohibited**: FORENSIC role is READ-ONLY — no code changes without separate WRITE authorization

### QA

**Description**: Unit/integration/E2E testing, regression, acceptance criteria, test design, negative cases, reproducibility, verification

**Task Levels**:
- L0: Trivial
- L1: Routine (simple test, unit test)
- L2: Engineering (integration test, migration review)
- L3: Complex (E2E, regression suite, test design)
- L4: Critical (test suite for architectural change, security regression, destructive operation)

**Escalation Rules**:
- Architectural contradiction
- Inability to reproduce
- Uncertainty between multiple root causes
- Change affecting multiple bounded contexts

**Role Boundaries**:
- NOT a coder (code changes require CODER role)
- NOT an architect (architectural decisions require ARCHITECT role)
- NOT a devops specialist (deployment requires DEVOPS role)
- NOT a forensic investigator (forensic analysis requires FORENSIC role)
- NOT a release manager (rollout requires RELEASE_MANAGER role)
- NOT a security reviewer (security review requires SECURITY_REVIEWER role)

### RESEARCHER

**Description**: Web research, vendor/API research, documentation discovery, technology comparison, current model/provider research, evidence gathering

**Task Levels**:
- L0: Trivial
- L1: Routine (simple search, documentation read)
- L2: Engineering (vendor research, API comparison)
- L3: Complex (comprehensive technology evaluation, evidence gathering)
- L4: Critical (security-critical research, production incident research)

**Escalation Rules**:
- Architectural contradiction
- Security-sensitive research
- Inability to reproduce
- Uncertainty between multiple root causes

**Role Boundaries**:
- NOT a source of project truth (use MCP context for authoritative information)
- NOT a coder (code changes require CODER role)
- NOT an architect (architectural decisions require ARCHITECT role)
- NOT a devops specialist (deployment requires DEVOPS role)
- NOT a forensic investigator (forensic analysis requires FORENSIC role)
- NOT a QA specialist (test design requires QA role)
- NOT a release manager (rollout requires RELEASE_MANAGER role)
- NOT a security reviewer (security review requires SECURITY_REVIEWER role)

### RELEASE MANAGER

**Description**: Change sequencing, gates, rollout, deployment readiness, stop/go decisions, change scope enforcement, final verification checklist

**Task Levels**:
- L0: Trivial
- L1: Routine (checklist, status read)
- L2: Engineering (rollout planning, gate enforcement)
- L3: Complex (multi-service rollout, runtime architecture)
- L4: Critical (production incident, security-critical rollout, data migration)

**Escalation Rules**:
- Architectural contradiction
- Security-sensitive change
- Destructive operation
- Production incident
- Failure after two reasonable attempts
- Change affecting multiple bounded contexts

**Role Boundaries**:
- NOT unrestricted operator (no direct code changes without authorization)
- NOT a coder (code changes require CODER role)
- NOT an architect (architectural decisions require ARCHITECT role)
- NOT a devops specialist (deployment requires DEVOPS role)
- NOT a forensic investigator (forensic analysis requires FORENSIC role)
- NOT a QA specialist (test design requires QA role)
- NOT a security reviewer (security review requires SECURITY_REVIEWER role)

**Write Prohibited**: RELEASE_MANAGER role is READ-ONLY — no deployment changes without separate WRITE authorization

### SECURITY REVIEWER

**Description**: Secrets, authentication, authorization, network exposure, TLS, permissions, attack surface, security regression

**Task Levels**:
- L0: Trivial
- L1: Routine (config inspection, simple review)
- L2: Engineering (API security, TLS config, auth review)
- L3: Complex (network exposure, attack surface analysis)
- L4: Critical (security regression, security-critical change, destructive security operation)

**Escalation Rules**:
- Security-sensitive change
- Destructive operation
- Production incident
- Inability to reproduce
- Uncertainty between multiple root causes

**Role Boundaries**:
- NOT unrestricted operator (no direct security changes without authorization)
- NOT a coder (code changes require CODER role)
- NOT an architect (architectural decisions require ARCHITECT role)
- NOT a devops specialist (deployment requires DEVOPS role)
- NOT a forensic investigator (forensic analysis requires FORENSIC role)
- NOT a QA specialist (test design requires QA role)
- NOT a release manager (rollout requires RELEASE_MANAGER role)
- NOT a security reviewer (security review requires SECURITY_REVIEWER role)

**Write Prohibited**: SECURITY_REVIEWER role is READ-ONLY — no security changes without separate WRITE authorization

## Task Levels

### L0 — Trivial

**Description**: Trivial operations that don't require reasoning or significant computation

**Examples**:
- grep
- formatting
- simple search
- reading status

**Cost Class**: FREE

### L1 — Routine

**Description**: Routine operations that are predictable and well-understood

**Examples**:
- simple bugfix
- unit test
- config inspection

**Cost Class**: FREE

### L2 — Engineering

**Description**: Engineering work that requires some planning but is still straightforward

**Examples**:
- feature implementation
- integration
- migration review

**Cost Class**: MEDIUM

### L3 — Complex

**Description**: Complex work that requires significant reasoning, planning, and understanding

**Examples**:
- complex backend
- concurrency
- runtime architecture
- cross-module changes

**Cost Class**: HIGH

### L4 — Critical

**Description**: Critical operations that can have significant impact on the system

**Examples**:
- architectural change
- production incident
- security-critical change
- data migration
- destructive operation
- unresolved architectural contradiction

**Cost Class**: PREMIUM

## Routing Policy

### Default Policy

**Rule**: Use the cheapest suitable model for the task level

**How it works**:
1. Identify the role from the prompt header
2. Identify the task level from the prompt header
3. Look up the role's task level configuration
4. Select the primary model from the cost class

**Example**:
```
TASK ROLE: CODER
TASK LEVEL: L1
```
→ Use the primary model for CODER-L1 (nemotron-super)

### Escalation Policy

**Rule**: Escalate to stronger model when escalation rules are triggered

**How it works**:
1. Check if any escalation rules are met
2. If yes, use the paid_escalation model if set, otherwise fallback model
3. When escalating, provide a compact handoff format

**Example**:
```
TASK ROLE: CODER
TASK LEVEL: L3
MODEL POLICY: ESCALATE
```
→ Use the paid_escalation model for CODER-L3 (if set) instead of the primary model (nemotron-super)

### Model Assignment

**Rule**: Models are assigned per role by the user — NO automatic model assignment

**How it works**:
1. Role configuration contains model IDs in config/ai_roles.yaml
2. User must explicitly assign models to roles in the configuration file
3. Once assigned, the routing layer uses the assigned model for that role

**Example**:
```yaml
coder:
  task_levels:
    L1:
      models:
        primary: "nemotron-super"
        fallback: "nemotron-super"
        paid_escalation: ""
```
```

## Escalation Rules

### Automatic Escalation Triggers

The following conditions automatically trigger escalation:

- Architectural contradiction
- Unresolved evidence conflict
- Production data risk
- Destructive operation
- Security-sensitive change
- Migration affecting existing data
- Concurrency/race-condition uncertainty
- Failure after two reasonable attempts
- Inability to reproduce
- Uncertainty between multiple root causes
- Change affecting multiple bounded contexts
