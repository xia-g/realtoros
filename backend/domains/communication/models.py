"""D17 Communication domain: A-23 Notification aggregate."""
from dataclasses import dataclass, field
from typing import Optional
from uuid import UUID
from backend.domains.shared.models import AggregateRoot
from backend.domains.shared.repository import Repository


@dataclass
class Notification(AggregateRoot):
    """A-23 Notification aggregate root (app.notifications)."""
    recipient_user_id: UUID = field(default=None)
    title: str = ""
    message: str = ""
    channel: str = "in_app"  # 'in_app' | 'email' | 'telegram' | 'sms'
    is_read: bool = False
    deal_id: Optional[UUID] = None

    def mark_read(self) -> None:
        self.is_read = True
        self.increment_version()


class NotificationRepository(Repository[Notification]): ...
