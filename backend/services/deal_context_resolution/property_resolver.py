"""PropertyResolver — resolves a Property from document profile data.

Resolution strategy (priority order):
  1. Cadastral exact match → RESOLVED
  2. Address match → RESOLVED
  3. No match → create a DRAFT Property from the profile, provided the profile
     identifies the object (cadastral number or address). Without either, the
     resolver refuses: a placeholder property would attach a fake entity to a
     real deal.

Approved Epic 3 semantics for a created property: the type is never guessed
(``UNKNOWN`` when the profile does not state it), the area is stored only when
the profile provides one, both are DRAFT-only states, and the tenant comes from
trusted context. Evidence marks every value as extracted or system-assigned.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models.property import Property
from backend.services.deal_context_resolution.models import (
    ResolutionResult,
    ResolutionStatus,
)
from backend.services.deal_context_resolution.normalization import (
    normalize_cadastral,
)
from structlog import get_logger

logger = get_logger(__name__)

# Canonical `ck_properties_type` values (upper case).
CANONICAL_PROPERTY_TYPES = (
    "APARTMENT",
    "ROOM",
    "HOUSE",
    "LAND",
    "COMMERCIAL",
    "PARKING",
    "UNKNOWN",
)

_TYPE_SYNONYMS = {
    "APARTMENT": "APARTMENT",
    "КВАРТИРА": "APARTMENT",
    "АПАРТАМЕНТЫ": "APARTMENT",
    "АПАРТАМЕНТ": "APARTMENT",
    "ROOM": "ROOM",
    "КОМНАТА": "ROOM",
    "HOUSE": "HOUSE",
    "ДОМ": "HOUSE",
    "ЖИЛОЙ ДОМ": "HOUSE",
    "LAND": "LAND",
    "УЧАСТОК": "LAND",
    "ЗЕМЕЛЬНЫЙ УЧАСТОК": "LAND",
    "COMMERCIAL": "COMMERCIAL",
    "КОММЕРЧЕСКОЕ": "COMMERCIAL",
    "НЕЖИЛОЕ": "COMMERCIAL",
    "PARKING": "PARKING",
    "ПАРКОВКА": "PARKING",
    "МАШИНО-МЕСТО": "PARKING",
    "МАШИНОМЕСТО": "PARKING",
}

_DEFAULT_PROPERTY_TYPE = "UNKNOWN"


def normalize_property_type(raw: str | None) -> str | None:
    """Map OCR type wording onto the canonical enum.

    Returns the canonical value, or ``None`` when the profile does not identify
    the type. Callers store ``UNKNOWN`` in that case — the type is never guessed
    from context.
    """
    if raw:
        text_value = str(raw).strip()
        if len(text_value) > 100:
            logger.warning(
                "property_type_truncated", original=text_value, truncated=text_value[:100]
            )
            text_value = text_value[:100]
        canonical = text_value.upper().replace("Ё", "Е")
        if canonical in CANONICAL_PROPERTY_TYPES:
            return canonical
        if canonical in _TYPE_SYNONYMS:
            return _TYPE_SYNONYMS[canonical]
        for word in canonical.replace("/", " ").replace(",", " ").split():
            if word in _TYPE_SYNONYMS:
                return _TYPE_SYNONYMS[word]
    return None


def _positive_area(raw: object) -> float | None:
    """Return the area only when the profile really provides a usable value."""
    if raw is None or isinstance(raw, bool):
        return None
    try:
        value = float(str(raw).strip().replace("\u00a0", "").replace(",", "."))
    except (TypeError, ValueError):
        return None
    if value <= 0:
        return None
    return round(value, 2)


class PropertyResolver:
    """Resolves a Property from document profile data.

    Uses direct DB queries on the properties table:
    cadastral_number → address → create new (DRAFT, tenant from context).

    ``tenant_id`` for a newly created Property comes from trusted tenant
    context only: the value passed by the caller (the deal's tenant, read under
    RLS) or, failing that, the session binding ``app.current_tenant_id`` written
    by ``app.bind_session``. It is never derived from the profile.
    """

    def __init__(self, session: AsyncSession, tenant_id: UUID | None = None) -> None:
        self._session = session
        self._tenant_id = tenant_id

    async def resolve(
        self,
        cadastral_number: str | None = None,
        address: str | None = None,
        property_type: str | None = None,
        total_area: object = None,
    ) -> ResolutionResult:
        """Resolve a Property from OCR-extracted data.

        Priority:
          1. Exact cadastral number match → RESOLVED (high confidence)
          2. Address ILIKE match → RESOLVED (medium confidence)
          3. No match → create a DRAFT Property from the profile when it
             identifies the object (cadastral number or address); without
             either there is nothing to attach, so the result is NOT_FOUND

        Args:
            cadastral_number: Normalized cadastral number (XX:XX:XXXXXXX:XXXX).
            address: Property address from OCR.
            property_type: Property type wording (apartment, house, land, …).
            total_area: Area in square metres when the profile provides it.
                Unknown area stays NULL — only a DRAFT may carry no area.

        Returns:
            ResolutionResult with status, entity_id, confidence, evidence.
        """
        # Normalize canonical forms before matching
        cadastral_number = (
            normalize_cadastral(cadastral_number)
            if cadastral_number
            else cadastral_number
        )

        # Priority 1: Exact cadastral match
        if cadastral_number:
            existing = await self._find_by_cadastral(cadastral_number)
            if existing:
                return ResolutionResult(
                    status=ResolutionStatus.RESOLVED,
                    entity_id=existing.id,
                    confidence="high",
                    evidence=[
                        {
                            "field": "cadastral_number",
                            "value": cadastral_number,
                        }
                    ],
                )

        # Priority 2: Address match (case-insensitive)
        if address:
            existing = await self._find_by_address(address)
            if existing:
                return ResolutionResult(
                    status=ResolutionStatus.RESOLVED,
                    entity_id=existing.id,
                    confidence="medium",
                    evidence=[
                        {
                            "field": "address",
                            "value": address,
                        }
                    ],
                )

        # Without any address or cadastral number there is nothing to identify the
        # object: creating a placeholder property ("Адрес не указан") would attach
        # a fake entity to a real deal. Refuse instead.
        if not (address or cadastral_number):
            return ResolutionResult(
                status=ResolutionStatus.NOT_FOUND,
                entity_id=None,
                confidence="none",
                evidence=[{"field": "property", "value": "missing address and cadastral_number"}],
            )

        # Priority 3: Create new Property from profile
        result = await self._create_from_profile(
            cadastral_number=cadastral_number,
            address=address,
            property_type=property_type,
            total_area=total_area,
        )

        logger.info(
            "property_resolver_completed",
            entity_id=str(result.entity_id),
            status=result.status.value,
            confidence=result.confidence,
            created=result.created,
        )

        return result

    async def _find_by_cadastral(
        self, cadastral_number: str
    ) -> Property | None:
        """Find a Property by exact cadastral number match."""
        stmt = select(Property).where(
            Property.cadastral_number == cadastral_number
        )
        if self._tenant_id is not None:
            stmt = stmt.where(Property.tenant_id == self._tenant_id)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def _find_by_address(self, address: str) -> Property | None:
        """Find a Property by address ILIKE match."""
        stmt = select(Property).where(
            Property.address_raw.ilike(f"%{address}%")
        )
        if self._tenant_id is not None:
            stmt = stmt.where(Property.tenant_id == self._tenant_id)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def _create_from_profile(
        self,
        cadastral_number: str | None = None,
        address: str | None = None,
        property_type: str | None = None,
        total_area: object = None,
    ) -> ResolutionResult:
        """Create a new DRAFT Property from OCR profile data.

        Approved contract (Epic 3, owner-confirmed):
        - the type is mapped onto the canonical enum when the profile states it
          and stored as ``UNKNOWN`` otherwise — never guessed from context;
        - the area is stored only when the profile provides a usable value,
          otherwise NULL;
        - ``UNKNOWN`` type and missing area are DRAFT-only states: both must be
          supplied before the property leaves DRAFT (schema CHECKs enforce it);
        - ``tenant_id`` comes from trusted context;
        - evidence marks each value as ``extracted`` (from the document) or
          ``system`` (assigned by this resolver).
        """
        tenant_id = self._tenant_id or await self._bound_tenant_id()
        if tenant_id is None:
            logger.warning(
                "property_resolver_no_tenant_context",
                cadastral_number=cadastral_number,
            )
            return ResolutionResult(
                status=ResolutionStatus.NOT_FOUND,
                entity_id=None,
                confidence="none",
                evidence=[
                    {
                        "field": "tenant",
                        "value": "no trusted tenant context",
                    }
                ],
            )

        canonical_type = normalize_property_type(property_type)
        type_identified = canonical_type is not None
        if not type_identified:
            canonical_type = "UNKNOWN"
        area = _positive_area(total_area)

        logger.info(
            "property_resolver_create_from_profile_start",
            cadastral_number=cadastral_number,
            address=address,
            property_type=canonical_type,
            total_area=area,
        )

        prop = Property(
            tenant_id=tenant_id,
            cadastral_number=cadastral_number,
            address_raw=address,
            property_type=canonical_type,
            total_area=area,
            status="DRAFT",
        )

        evidence: list[dict] = [
            {"field": "cadastral_number", "value": cadastral_number, "source": "extracted"},
            {"field": "address", "value": address, "source": "extracted"},
            {
                "field": "property_type",
                "value": canonical_type,
                "source": "extracted" if type_identified else "system",
            },
            {
                "field": "total_area",
                "value": area,
                "source": "extracted" if area is not None else "system",
            },
            {"field": "status", "value": "DRAFT", "source": "system"},
        ]
        if not type_identified:
            evidence.append(
                {
                    "field": "property_type",
                    "value": "UNKNOWN",
                    "source": "system",
                    "reason": "type not identified in profile; not guessed",
                }
            )

        logger.info(
            "property_resolver_property_created",
            property_id=prop.id,
            cadastral_number=cadastral_number,
            address=address,
            total_area=area,
        )

        self._session.add(prop)

        logger.info(
            "property_resolver_property_added_to_session",
            property_id=prop.id,
        )

        await self._session.flush()

        logger.info(
            "property_resolver_property_flushed",
            property_id=prop.id,
        )

        return ResolutionResult(
            status=ResolutionStatus.NOT_FOUND,
            entity_id=prop.id,
            confidence="low",
            evidence=evidence,
            created=True,
        )

    async def _bound_tenant_id(self) -> UUID | None:
        """Trusted tenant from the session binding (``app.bind_session``)."""
        result = await self._session.execute(
            text("SELECT current_setting('app.current_tenant_id', true)")
        )
        raw = result.scalar_one_or_none()
        if raw is None or not str(raw).strip():
            return None
        try:
            return UUID(str(raw))
        except ValueError:
            logger.error("property_resolver_bad_tenant_binding", raw=str(raw))
            return None
