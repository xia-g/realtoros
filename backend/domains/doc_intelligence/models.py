"""D11 Document Intelligence domain: A-10 ExtractedData aggregate."""
from dataclasses import dataclass, field
from typing import List, Dict, Any
from uuid import UUID
from backend.domains.shared.models import AggregateRoot, Entity
from backend.domains.shared.repository import Repository


@dataclass
class ExtractedFieldItem(Entity):
    extracted_data_id: UUID = field(default=None)
    field_key: str = ""
    field_value: str = ""
    confidence_score: float = 1.0


@dataclass
class ExtractedData(AggregateRoot):
    """A-10 ExtractedData aggregate root (app.extracted_data_records)."""
    document_id: UUID = field(default=None)
    ocr_model_version: str = "v1.0"
    structured_payload: Dict[str, Any] = field(default_factory=dict)
    field_items: List[ExtractedFieldItem] = field(default_factory=list)

    def add_field(self, key: str, value: str, confidence: float) -> ExtractedFieldItem:
        item = ExtractedFieldItem(
            extracted_data_id=self.id,
            field_key=key,
            field_value=value,
            confidence_score=confidence,
        )
        self.field_items.append(item)
        self.structured_payload[key] = value
        self.increment_version()
        return item


class ExtractedDataRepository(Repository[ExtractedData]):
    """Repository protocol for ExtractedData aggregate."""
    async def get_by_document(self, tenant_id: UUID, document_id: UUID) -> List[ExtractedData]: ...
