# RP-014 — Business Process Automation

## Principle ID

RP-014

## Name

Business Process Automation

## Owner Approved

Yes

## Business Purpose

Task scheduling, claiming, execution, dead letter queue handling, and notification delivery for automated business processes.

## Scope

- Task scheduling (CRON/INTERVAL/ONCE)
- Task claiming and execution
- Dead letter queue handling
- Notification delivery

## Out-of-Scope Boundaries

- Autonomous financial decision-making
- Autonomous legal decision-making
- Autonomous irreversible decision-making

## Functional Expectations

Task scheduling, claiming, execution, dead letter queue handling, and notification delivery operate within explicit permissions and feature flags. All automation feature flags default to OFF.

## Acceptance Criteria

- Task scheduling (CRON/INTERVAL/ONCE)
- Task claiming and execution
- Dead letter queue handling
- Notification delivery

## Backend Modules

- backend/services/automation/task_orchestrator.py
- backend/services/automation/scheduler.py
- backend/services/automation/execution_service.py
- backend/services/automation/reminder_service.py
- backend/services/automation/escalation_service.py
- backend/services/automation/recovery_service.py
- backend/services/automation/notification_delivery_service.py

## Frontend Modules

- frontend/ (Next.js App Router)

## Database Objects

- automation.automation_tasks
- automation.automation_job_executions
- automation.automation_schedules
- automation.automation_dead_letters
- automation.automation_reminders
- automation.automation_escalations

## API Endpoints

Not exposed at HTTP level (MCP backlog tools are file-backed)

## Related Principles

RP-001, RP-006, RP-008, RP-012

## Automated Tests

- 1040 automation+consumer tests passed (1204 total)

## Verification Evidence

- config.py (all AUTOMATION_* flags default OFF)
- config/implementation_matrix.yaml (automation_tasks runtime: UNKNOWN)

## Current Status

PARTIAL

## Confidence

PARTIALLY VERIFIED
