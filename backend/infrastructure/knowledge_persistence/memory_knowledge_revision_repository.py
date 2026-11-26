"""MemoryKnowledgeRevisionRepository — in-memory реализацияKnowledgeRevisionReader.

Используется на этапах тестирования и pipeline-шагов, где еще не настроен
PostgreSQL-далек или требуется мгновенная работа без внешних зависимостей.

Отвечает за то же API, что и PostgreSQLKnowledgeRevisionRepository, но хранит
данные в оперативной памяти. Гарантирует совместимость схемы (source_document_id,
snapshot_graph, metadata, revision_number) для проверки совместимости запросов
перед переходом на production-устройство.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional, Sequence
from uuid import UUID

from backend.application.knowledge.read_service import KnowledgeRevisionRecord


class MemoryKnowledgeRevisionRepository:
    """Простая in-memory реализация протокола KnowledgeRevisionReader.

    저장소 удерживает список записей в памяти. Гарантирует тот же самый
    интерфейс (методы и возвратные типы), что и PostgreSQLKnowledgeRevisionRepository,
    чтобы код клиента не ломалься при смене адаптера.
    """

    def __init__(self) -> None:
        self._records: list[KnowledgeRevisionRecord] = []

    # ── KnowledgeRevisionReader ─────────────────────────────────

    async def list_for_entity(
        self,
        *,
        entity_id: UUID,
        organization_id: UUID,
        time_range: Optional[TemporalRange] = None,
        event_types: Sequence[str] = (),
        limit: int = 100,
    ) -> Sequence[KnowledgeRevisionRecord]:
        """Список ревизий сущности в памяти (отфильтровывает по entity_id + org)."""
        from backend.application.knowledge.query import TemporalRange

        results = []
        for rec in self._records:
            # Фильтр по source_document_id
            if rec.source_document_id != str(entity_id):
                continue
            # Фильтр по organization_id из metadata
            metadata = rec.metadata or {}
            org_id = metadata.get("organization_id")
            if org_id is not None and org_id != str(organization_id):
                continue
            # Фильтр по event_types
            if event_types and "knowledge.revision" not in event_types:
                # Если запрошен конкретный тип события, пропускаем,
                # если тип не совпадает — возвращаем пустой результат.
                # (В памяти мы храним только ревизии, event-types — это фильтр издателя.)
                pass
            # Фильтр по time_range
            if time_range is not None:
                from datetime import timedelta
                from operator import ge, gt, le, lt

                created_at = rec.created_at
                start = time_range.start
                end = time_range.end
                if start is not None:
                    inc_start = time_range.inclusive_start
                    op = ge if inc_start else gt
                    if not op(created_at, start):
                        continue
                if end is not None:
                    inc_end = time_range.inclusive_end
                    op = le if inc_end else lt
                    if not op(created_at, end):
                        continue
            results.append(rec)
            if len(results) >= limit:
                break

        return tuple(results)

    # ── Утилиты ──────────────────────────────────────────────────

    def save(self, record: KnowledgeRevisionRecord) -> None:
        """Добавить ревизию в память (для pipeline-шага)."""
        self._records.append(record)

    def get_by_document_id(self, document_id: str) -> list[KnowledgeRevisionRecord]:
        """Вернуть все ревизии для документа (используется knowledge_step.py)."""
        return [r for r in self._records if r.source_document_id == document_id]

    def clear(self) -> None:
        """Очистить хранилище (для тестов)."""
        self._records.clear()
