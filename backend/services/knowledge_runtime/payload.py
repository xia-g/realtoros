"""DocumentReadyPayload — формальный контракт payload для document.ready event.

Валидируется при создании IntegrationEvent в EventAdapter.to_integration().
Consumer использует dataclass для type-safe доступа к payload.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from uuid import UUID


@dataclass(frozen=True)
class DocumentReadyPayload:
    """Formal contract for document.ready event payload.

    Validated at event creation time in EventAdapter.to_integration().
    Consumer loads document data from DB — payload stays minimal.

    Attributes:
        document_id: UUID документа (обязательный).
        profile: ContractProfile JSONB (опциональный, может быть пустым).
        source: Источник события — всегда "document.ready".
    """

    document_id: UUID
    profile: dict = field(default_factory=dict)
    source: str = "document.ready"
    #: Trusted tenant taken from the emitting record (document_intake), not from
    #: client input. Optional so events produced before this contract still parse;
    #: consumers must fail closed when it is absent.
    organization_id: str | None = None


def resolve_organization_id(payload: "DocumentReadyPayload", metadata: dict | None = None) -> str:
    """Resolve the tenant for a document.ready event.

    Priority: payload field (emitted from the trusted DB row) → event metadata
    written by the producer. Anything else yields an empty string, which callers
    treat as "no tenant" and refuse to read.
    """
    for candidate in (getattr(payload, "organization_id", None), (metadata or {}).get("organization_id")):
        value = str(candidate or "").strip()
        if value:
            return value
    return ""
