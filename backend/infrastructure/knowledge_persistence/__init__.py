"""D2.5 — knowledge_persistence: read-only адаптер knowledge_revisions.

Пакет содержит PostgreSQLKnowledgeRevisionRepository — production-адаптер
протокола D2.3 ``KnowledgeRevisionReader`` (backend/application/knowledge/
read_service.py). Только SELECT (I15); никаких DML, никаких импортов
write-side (KnowledgeEdgeWriter / accounting_binding).

Таблица ``knowledge_revisions`` создаётся write-side
(services/accounting_binding, psycopg2) — backend не владеет схемой (I13):
здесь определяется только лёгкое read-only отображение (SQLAlchemy Core
Table на отдельной MetaData, вне реестра backend/models).
"""

from backend.infrastructure.knowledge_persistence.postgresql_knowledge_revision_repository import (
    PostgreSQLKnowledgeRevisionRepository,
)

__all__ = ["PostgreSQLKnowledgeRevisionRepository"]
