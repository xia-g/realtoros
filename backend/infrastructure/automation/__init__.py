"""Automation infrastructure package — SQLAlchemy adapters.

Repository adapters implement the stdlib-only ports from
``backend.services.automation.repositories``. They flush, never commit;
application services own transaction boundaries.
"""

from backend.infrastructure.automation.repositories.task_repository import (
    SQLAlchemyAutomationTaskRepository,
)
from backend.infrastructure.automation.repositories.reminder_repository import (
    SQLAlchemyAutomationReminderRepository,
)
from backend.infrastructure.automation.repositories.escalation_repository import (
    SQLAlchemyAutomationEscalationRepository,
)
from backend.infrastructure.automation.repositories.job_execution_repository import (
    SQLAlchemyAutomationJobExecutionRepository,
)
from backend.infrastructure.automation.repositories.dead_letter_repository import (
    SQLAlchemyAutomationDeadLetterRepository,
)
from backend.infrastructure.automation.repositories.schedule_repository import (
    SQLAlchemyAutomationScheduleRepository,
)
from backend.infrastructure.automation.adapters import (
    SQLAlchemyAutomationEscalationEventEmitter,
    SQLAlchemyAutomationExecutionEventEmitter,
    SQLAlchemyAutomationReminderEventEmitter,
    SQLAlchemyAutomationTaskEventEmitter,
    SQLAlchemyDealGateway,
    SQLAlchemyTransaction,
    StructlogAuditWriter,
)
from backend.infrastructure.automation.composition import (
    AutomationComposition,
    build_automation_composition,
)
from backend.infrastructure.automation.notification_gateway import (
    SQLAlchemyNotificationGateway,
    SQLAlchemyNotificationRequestReader,
)

__all__ = [
    "SQLAlchemyAutomationTaskRepository",
    "SQLAlchemyAutomationReminderRepository",
    "SQLAlchemyAutomationEscalationRepository",
    "SQLAlchemyAutomationJobExecutionRepository",
    "SQLAlchemyAutomationDeadLetterRepository",
    "SQLAlchemyAutomationScheduleRepository",
    "SQLAlchemyAutomationTaskEventEmitter",
    "SQLAlchemyAutomationExecutionEventEmitter",
    "SQLAlchemyAutomationReminderEventEmitter",
    "SQLAlchemyAutomationEscalationEventEmitter",
    "SQLAlchemyNotificationGateway",
    "SQLAlchemyNotificationRequestReader",
    "SQLAlchemyDealGateway",
    "SQLAlchemyTransaction",
    "StructlogAuditWriter",
    "AutomationComposition",
    "build_automation_composition",
]
