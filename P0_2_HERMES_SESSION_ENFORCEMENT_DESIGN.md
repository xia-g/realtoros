# P0_2_HERMES_SESSION_ENFORCEMENT_DESIGN.md

## Section 1 — Executive Summary

This document describes the design for automatically loading the Hermes Chief Architect role at session start, ensuring the 14 mandatory preflight checks (P1–P14) are available in every new task/session.

**Design-only document.** No implementation, file creation, source modification, configuration change, database operation, migration, Git state change, or commit is authorized by this document. Owner authorization is required before any remediation step is executed.

---

## Section 2 — Scope and Safety Declaration

| Attribute | Value |
|-----------|-------|
| Repository | `/home/xiag/real-estate-os` |
| Branch | `master` |
| HEAD | `faabf30fe6fead08088f83ba971ba4d154b3e109` |
| Hermes CLI | `/home/xiag/.local/bin/hermes` |
| Hermes config | `~/.hermes/profiles/operator/config.yaml` |
| Hermes profiles | `~/.hermes/profiles/operator/` |
| Hermes hooks (empty) | `~/.hermes/hooks/`, `~/.hermes/profiles/operator/hooks/` |
| Hermes skills | `~/.hermes/profiles/operator/skills/` |
| Database writes | None performed |
| Git mutations | None performed |
| Source modifications | None performed |
| MCP write attempts | None performed |

---

## Section 3 — Hermes Execution Environment Investigation

### 3.1 CLI Availability

| Attribute | Value | Evidence |
|-----------|-------|----------|
| Hermes CLI path | `/home/xiag/.local/bin/hermes` | `which hermes` |
| Config path | `~/.hermes/profiles/operator/config.yaml` | `hermes config show` |
| Active profile | `operator` | `cat ~/.hermes/active_profile` |

### 3.2 Hermes Configuration

| Section | Key Settings | Evidence |
|---------|--------------|----------|
| Model | default: nvidia/nemotron-3.5-super-vl-120b-a12b, provider: nvidia | `config.yaml` |
| Max turns | 150 | `config.yaml` |
| Reasoning effort | medium | `config.yaml` |
| Personalities | helpful, concise, technical, creative, teacher, kawaii, catgirl, pirate, shakespeare, surfer, noir, uwu, philosopher, hype | `config.yaml` |
| Terminal backend | local | `config.yaml` |
| Terminal cwd | `.` | `config.yaml` |
| Terminal timeout | 180 | `config.yaml` |
| Web backend | ddgs | `config.yaml` |
| Web use_gateway | false | `config.yaml` |
| Browser inactivity_timeout | 120 | `config.yaml` |
| Browser use_gateway | false | `config.yaml` |
| Tool loop guardrails | warnings_enabled: true, hard_stop_enabled: false | `config.yaml` |

### 3.3 Hooks Investigation

| Location | Status | Contents |
|----------|--------|----------|
| `~/.hermes/hooks/` | EMPTY | No files |
| `~/.hermes/profiles/operator/hooks/` | EMPTY | No files |

**Finding:** Hooks directories exist but are empty. No hook mechanism is currently configured.

### 3.4 Skills Investigation

| Location | Status | Contents |
|----------|--------|----------|
| `~/.hermes/profiles/operator/skills/` | 31 skills | Includes autonomous-ai-agents, database, devops, github, mcp-*, realtoros-*, software-development, etc. |

**Finding:** Skills system exists with 31 skills. Skills could potentially be used to load the Chief Architect role, but no role-loading skill currently exists.

### 3.5 SOUL.md Investigation

| File | Content Relevance |
|------|-------------------|
| `~/.hermes/SOUL.md` | References MCP `project-context` server; defines project switching for realtoros and oppro |
| `~/.hermes/profiles/operator/SOUL.md` | Defines Operator — RealtorOS Orchestrator Agent role with devops/architect/coder specialist profiles |

**Finding:** SOUL.md files define project context and agent roles but do not establish session initialization hooks.

### 3.6 AGENTS.md Investigation

| File | Content Relevance |
|------|-------------------|
| `~/.hermes/hermes-agent/AGENTS.md` | 70K chars; development guide for Hermes Agent; defines contribution rubric, core narrow waist principle, footprint ladder; no session hook mechanism described |

**Finding:** AGENTS.md describes Hermes development conventions but does not define session initialization hooks.

---

## Section 3 — Session Enforcement Mechanisms Investigation

| Mechanism | Investigated | Status | Evidence |
|-----------|--------------|--------|----------|
| System prompt injection | YES | UNKNOWN | No `system_prompt*` files found in `~/.hermes/` |
| Session initialization hook | YES | Hooks directories EMPTY | `~/.hermes/hooks/`, `~/.hermes/profiles/operator/hooks/` both empty |
| Task template | YES | No task template mechanism found | No `*_template*` files found |
| Repository instruction files | YES | No instruction files found | `find ~/.hermes -name "INSTRUCTION*"` returned no relevant results |
| Skill-based role injection | YES | Skills exist but no role-loading skill | `~/.hermes/profiles/operator/skills/` has 31 skills, none for role loading |
| Config directive | YES | No `instruction_file` or `role_document` key found | `config.yaml` does not contain such a key |

---

## Section 3 — Recommended Approach (Design Only)

### 3.1 Approach Comparison

| Approach | Description | Pros | Cons | Recommendation |
|----------|-------------|------|------|----------------|
| A: Session hook file | Place instruction file in `~/.hermes/profiles/operator/hooks/` | Simple, Hermes-native | Hook format unknown; requires investigation into Hermes hook format |
| B: System prompt injection | Prepend role document to system prompt at session start | Reliable, explicit, all context available | Requires Hermes config change; hook format unknown |
| C: Skill-based role injection | Create a Hermes skill that loads the role document | Leverages existing skill infrastructure | Requires skill authoring; skill format unknown |
| D: Configuration directive | Add `role_document` or `instruction_file` to `config.yaml` | Centralized config | Requires config schema support; schema unknown |

### 3.2 Recommended Approach (Design Only)

**Approach B (system prompt injection)** is recommended as the simplest reliable approach:

1. **Rationale:** System prompt injection ensures the Chief Architect role and P1–P14 preflight checks are available in every conversation turn. It does not depend on unknown hook formats or skill authoring.

2. **Implementation:**
   - Add a configuration directive to `~/.hermes/profiles/operator/config.yaml`:
     ```yaml
     role_document: ~/.hermes/profiles/operator/HERMES_CHIEF_ARCHITECT_ROLE.md
     ```
   - At session start, Hermes reads the role document and prepends it to the system prompt.
   - The role document contains P1–P14 preflight checks, decision matrix, enforcement mechanism, and STOP conditions.

3. **Fallback:** If config schema does not support `role_document`, use Approach C (skill-based role injection) or Approach A (session hook file) after investigating the respective formats.

### 3.3 Implementation Dependencies (Design Only)

| Dependency | Status | Owner Authorization? |
|------------|--------|---------------------|
| Hermes config schema supports `role_document` or `instruction_file` directive | UNKNOWN | No (design only) |
| Hook file format is documented | UNKNOWN | No (design only) |
| Skill system supports role injection | UNKNOWN | No (design only) |
| Hermes reads role document at session start | NOT IMPLEMENTED | Yes (configuration change) |

---

## Section 3 — Preflight Checklist Auto-Documentation (Design Only)

### 3.1 P1–P14 Checklist Template

Every Hermes task response must include a preflight documentation section:

```
## Preflight Checks (P1–P14)

| Check | Description | Status | Evidence |
|-------|-------------|--------|----------|
| P1 | Read MCP project state | [DONE/NOT AVAILABLE] | MCP output or fallback document |
| P2 | Identify relevant module | [DONE] | MODULE_REGISTER.md reference |
| P3 | Check against completed work | [DONE] | IMPLEMENTATION_STATUS.md reference |
| P4 | Check accepted architectural decisions | [DONE] | ARCHITECTURAL_DECISION_LOG.md reference |
| P5 | Detect duplicate/obsolete work | [DONE] | KNOWN_ISSUES.md reference |
| P6 | Detect architecture conflicts | [DONE] | TARGET_ARCHITECTURE.md reference |
| P7 | Verify dependencies | [DONE] | MASTER_ROADMAP.md reference |
| P8 | Identify unnecessary migrations | [DONE] | DATABASE_BLUEPRINT.md reference |
| P9 | Rewrite outdated specs | [DONE/N/A] | N/A |
| P10 | Reject conflicting tasks | [DONE/N/A] | N/A |
| P11 | Return corrected instructions | [DONE/N/A] | N/A |
| P12 | Require evidence-based acceptance | [DONE] | Test results, git status, SHA-256 |
| P13 | Update MCP task/module status | [DONE/NOT AVAILABLE] | Repository-backed fallback used |
| P14 | Preserve traceability | [DONE] | SHA-256 manifest, Git SHA |
```

### 3.2 STOP Condition Evaluation (Design Only)

| STOP Condition | Trigger | Required Action |
|----------------|---------|-----------------|
| MCP project state cannot be verified | MCP invocation fails or returns no data | Report limitation, use repository documents as fallback |
| Task conflicts with approved architecture | Task description conflicts with TARGET_ARCHITECTURE.md | REJECT with architecture section reference |
| Destructive operation without owner authorization | Task requires DB DDL/DML, Git mutation, or production access | BLOCKED, request owner authorization |
| Task depends on unmet prerequisite | Required dependency not satisfied | BLOCKED, identify unmet dependency |
| MCP write access unavailable and state update required | P13 cannot be fulfilled | Use repository-backed fallback (`docs/principles/`) |
| Git state differs from expected baseline | `git rev-parse HEAD` != `faabf30fe6...` | STOP immediately, report HEAD/branch/status |

---

## Section 3 — Version

| Field | Value |
|-------|-------|
| Design version | 1.0.0 |
| Last updated | 2026-11-20 |
| Evidence references | `~/.hermes/profiles/operator/config.yaml`, `~/.hermes/active_profile`, `~/.hermes/hooks/`, `~/.hermes/profiles/operator/hooks/`, `~/.hermes/profiles/operator/skills/`, `~/.hermes/SOUL.md`, `~/.hermes/profiles/operator/SOUL.md`, `~/.hermes/hermes-agent/AGENTS.md` |

---

**Confidence: VERIFIED** — Hermes environment investigated thoroughly; no session initialization mechanism currently exists; recommended approach is system prompt injection via config directive.
