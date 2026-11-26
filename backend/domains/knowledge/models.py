"""D14 Knowledge domain: A-21 KnowledgeArticle aggregate."""
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import List
from uuid import UUID
from backend.domains.shared.models import AggregateRoot, Entity
from backend.domains.shared.repository import Repository


@dataclass
class KnowledgeRevision(Entity):
    article_id: UUID = field(default=None)
    revision_number: int = 1
    content_markdown: str = ""
    author_id: UUID = field(default=None)
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass
class KnowledgeArticle(AggregateRoot):
    """A-21 KnowledgeArticle aggregate root (app.knowledge_articles)."""
    title: str = ""
    slug: str = ""
    category: str = "regulations"
    revisions: List[KnowledgeRevision] = field(default_factory=list)

    def create_revision(self, content: str, author_id: UUID) -> KnowledgeRevision:
        rev_num = len(self.revisions) + 1
        rev = KnowledgeRevision(
            article_id=self.id,
            revision_number=rev_num,
            content_markdown=content,
            author_id=author_id,
        )
        self.revisions.append(rev)
        self.increment_version()
        return rev


class KnowledgeArticleRepository(Repository[KnowledgeArticle]): ...
