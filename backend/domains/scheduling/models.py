"""D18 Scheduling domain: A-24 Task aggregate."""
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional, List
from uuid import UUID
from backend.domains.shared.models import AggregateRoot, Entity
from backend.domains.shared.repository import Repository


@dataclass
class TaskActivity(Entity):
    task_id: UUID = field(default=None)
    activity_type: str = "comment"
    description: str = ""
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass
class TaskReminder(Entity):
    task_id: UUID = field(default=None)
    remind_at: datetime = field(default=None)
    sent: bool = False


@dataclass
class Task(AggregateRoot):
    """A-24 Task aggregate root (app.tasks)."""
    title: str = ""
    assigned_to_user_id: Optional[UUID] = None
    deal_id: Optional[UUID] = None
    due_date: Optional[datetime] = None
    status: str = "open"  # 'open' | 'in_progress' | 'completed' | 'cancelled'
    activities: List[TaskActivity] = field(default_factory=list)
    reminders: List[TaskReminder] = field(default_factory=list)

    def complete(self) -> None:
        self.status = "completed"
        self.increment_version()

    def add_activity(self, activity_type: str, description: str) -> TaskActivity:
        act = TaskActivity(task_id=self.id, activity_type=activity_type, description=description)
        self.activities.append(act)
        self.increment_version()
        return act


class TaskRepository(Repository[Task]): ...
