"""D09 Document domain: A-9 Document aggregate."""
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import List, Optional
from uuid import UUID
from backend.domains.shared.models import AggregateRoot, Entity
from backend.domains.shared.repository import Repository


@dataclass
class DocumentVersion(Entity):
    document_id: UUID = field(default=None)
    version_number: int = 1
    s3_key: str = ""
    sha256_hash: str = ""
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass
class DocumentAccessGrant(Entity):
    document_id: UUID = field(default=None)
    granted_to_user_id: UUID = field(default=None)
    permission: str = "read"  # 'read' | 'write'


@dataclass
class Document(AggregateRoot):
    """A-9 Document aggregate root (app.documents)."""
    title: str = ""
    document_type: str = "passport"  # 'passport' | 'egrn' | 'dkp' | 'act' | 'power_of_attorney'
    deal_id: Optional[UUID] = None
    versions: List[DocumentVersion] = field(default_factory=list)
    access_grants: List[DocumentAccessGrant] = field(default_factory=list)

    def add_version(self, s3_key: str, sha256_hash: str) -> DocumentVersion:
        v_num = len(self.versions) + 1
        ver = DocumentVersion(
            document_id=self.id,
            version_number=v_num,
            s3_key=s3_key,
            sha256_hash=sha256_hash,
        )
        self.versions.append(ver)
        self.increment_version()
        return ver


class DocumentRepository(Repository[Document]):
    """Repository protocol for Document aggregate."""
    async def get_by_deal(self, tenant_id: UUID, deal_id: UUID) -> List[Document]: ...
