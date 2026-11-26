"""D01 Identity domain: A-1 User aggregate and child entities."""
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import List, Optional
from uuid import UUID, uuid4
from backend.domains.shared.models import AggregateRoot, Entity
from backend.domains.shared.repository import Repository


@dataclass
class UserCredential(Entity):
    user_id: UUID = field(default=None)
    password_hash: str = ""
    salt: str = ""
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass
class UserSession(Entity):
    user_id: UUID = field(default=None)
    token_jti: str = ""
    expires_at: datetime = field(default=None)


@dataclass
class User(AggregateRoot):
    """A-1 User aggregate root (public.users).
    
    Belongs to the global identity plane (tenant_id is global/system).
    """
    email: str = ""
    full_name: str = ""
    phone: str = ""
    is_active: bool = True
    credentials: List[UserCredential] = field(default_factory=list)
    sessions: List[UserSession] = field(default_factory=list)

    def change_email(self, new_email: str) -> None:
        if "@" not in new_email:
            raise ValueError("Invalid email format")
        self.email = new_email
        self.increment_version()

    def deactivate(self) -> None:
        self.is_active = False
        self.increment_version()


class UserRepository(Repository[User]):
    """Repository protocol for User aggregate."""
    async def get_by_email(self, email: str) -> Optional[User]: ...
