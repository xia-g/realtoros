"""Who «we» are in a document: the tenant's organisations and staff.

The analysis lists every person and organisation of a document — including the
agency itself (its ИП / ООО) and its employees. Those are never clients and
never counterparties: they are *our side*. This module loads the tenant's
identities from ``app.organizations`` and ``public.users``, matches extraction
results against them, and reports which side of the deal we are on.

Matching is deliberately conservative: an exact ИНН/ОГРН match always wins, and
a name match requires the surname to be equal and the initials to be prefixes,
so «Шульгина И. Ю.» matches «ИП Шульгина Ирина Юрьевна» but «Шульгин И. Ю.»
does not.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

_LEGAL_FORMS = (
    "ИНДИВИДУАЛЬНЫЙ ПРЕДПРИНИМАТЕЛЬ",
    "ИП",
    "ООО",
    "ОАО",
    "ЗАО",
    "ПАО",
    "НАО",
    "АО",
    "ФГУП",
    "ГУП",
    "МУП",
    "ГБУ",
    "АНО",
    "НКО",
    "ПК",
    "ТСЖ",
)
_NON_LETTERS = re.compile(r"[^А-ЯЁA-Z ]+")
_SPACES = re.compile(r"\s+")

_ORG_SQL = text(
    """
    SELECT organization_id::text AS id, name, legal_name, inn, ogrn
      FROM app.organizations
     WHERE tenant_id = CAST(:tenant_id AS uuid)
       AND deleted_at IS NULL
       AND is_active
    """
)
_PEOPLE_SQL = text(
    """
    SELECT DISTINCT u.user_id::text AS id,
           btrim(concat_ws(' ', u.last_name, u.first_name, u.middle_name)) AS full_name
      FROM public.users u
      JOIN public.organization_members m ON m.user_id = u.user_id
     WHERE m.organization_id = CAST(:tenant_id AS uuid)
       AND m.status = 'active'
       AND u.deleted_at IS NULL
       AND u.is_active
    """
)

_SIDES = {
    "buyer": "BUYER",
    "seller": "SELLER",
    "buyer_agent": "BUYER",
    "seller_agent": "SELLER",
    "buyer_representative": "BUYER",
    "seller_representative": "SELLER",
    # The analysis prompts name roles in the language of the document.
    "покупатель": "BUYER",
    "продавец": "SELLER",
    "приобретатель": "BUYER",
    "собственник": "",
}
#: Russian role words arrive with cases («Покупателя», «Продавцу»).
_SIDE_PREFIXES = (
    ("покупат", "BUYER"),
    ("приобретат", "BUYER"),
    ("продав", "SELLER"),
)


def name_tokens(value: str | None) -> list[str]:
    """Uppercase letter words of a name without legal forms and punctuation."""
    if not value:
        return []
    folded = str(value).upper().replace("Ё", "Е")
    folded = _NON_LETTERS.sub(" ", folded)
    folded = _SPACES.sub(" ", folded).strip()
    tokens = folded.split(" ") if folded else []
    while tokens and tokens[0] in _LEGAL_FORMS:
        tokens = tokens[1:]
    return [t for t in tokens if t]


def _prefix_ok(a: str, b: str) -> bool:
    return a == b or a.startswith(b) or b.startswith(a)


def person_names_match(left: str | None, right: str | None) -> bool:
    """«Шульгина И. Ю.» ↔ «Шульгина Ирина Юрьевна»; surname must be equal."""
    a, b = name_tokens(left), name_tokens(right)
    if not a or not b or a[0] != b[0] or len(a[0]) < 3:
        return False
    for x, y in zip(a[1:], b[1:]):
        if not (_prefix_ok(x, y) or _prefix_ok(y, x)):
            return False
    return True


def org_names_match(left: str | None, right: str | None) -> bool:
    """Organisation names: the same meaningful words in the same order."""
    a, b = name_tokens(left), name_tokens(right)
    if not a or not b:
        return False
    if len(a) != len(b):
        return person_names_match(left, right)
    return all(_prefix_ok(x, y) for x, y in zip(a, b))


def _digits(value: Any) -> str:
    return re.sub(r"\D", "", str(value)) if value else ""


@dataclass(frozen=True)
class OwnEntity:
    """One of the tenant's identities: its organisation or one of its people."""

    kind: str  # "organization" | "person"
    id: str
    name: str
    inn: str = ""
    ogrn: str = ""


@dataclass
class TenantIdentity:
    organizations: list[OwnEntity] = field(default_factory=list)
    people: list[OwnEntity] = field(default_factory=list)

    @property
    def known(self) -> bool:
        return bool(self.organizations or self.people)

    @property
    def primary_organization(self) -> dict[str, str] | None:
        """The tenant's own organisation, as the accounting company record."""
        if not self.organizations:
            return None
        entity = self.organizations[0]
        return {"id": entity.id, "name": entity.name, "inn": entity.inn, "ogrn": entity.ogrn}

    def match(
        self,
        *,
        name: str | None = None,
        inn: str | None = None,
        ogrn: str | None = None,
        kind: str = "",
    ) -> tuple[OwnEntity, str] | None:
        """(entity, basis) for a party of the document, or None."""
        inn_d, ogrn_d = _digits(inn), _digits(ogrn)
        for entity in self.organizations:
            if inn_d and entity.inn and inn_d == entity.inn:
                return entity, "inn"
            if ogrn_d and entity.ogrn and ogrn_d == entity.ogrn:
                return entity, "ogrn"
        for entity in self.people:
            if inn_d and entity.inn and inn_d == entity.inn:
                return entity, "inn"
        for entity in self.organizations:
            if name and org_names_match(name, entity.name):
                return entity, "name"
        for entity in self.people:
            if name and person_names_match(name, entity.name):
                return entity, "name"
        if kind == "person":
            for entity in self.organizations:
                if name and person_names_match(name, entity.name):
                    return entity, "name"
        return None


def _entity_rows(rows: Iterable[Mapping[str, Any]], kind: str) -> list[OwnEntity]:
    from backend.application.deal_parties import _split_name  # local: avoids a cycle

    out: list[OwnEntity] = []
    for row in rows:
        if kind == "organization":
            names = [row.get("legal_name") or "", row.get("name") or ""]
            name = next((n for n in names if n), "")
        else:
            full = row.get("full_name") or ""
            last, first, middle = _split_name(full)
            name = " ".join(p for p in (last, first, middle) if p) or full
        if not name:
            continue
        out.append(
            OwnEntity(
                kind=kind,
                id=str(row.get("id") or ""),
                name=name,
                inn=_digits(row.get("inn")),
                ogrn=_digits(row.get("ogrn")),
            )
        )
    return out


async def load_tenant_identity(session: AsyncSession, tenant_id: str | UUID) -> TenantIdentity:
    """Tenant organisations and staff; never raises for a missing table row.

    The session may be bound to a different tenant (or not bound at all): the
    row-level security on ``app.organizations`` then hides everything. The
    context is set for this transaction before reading.
    """
    await session.execute(
        text("SELECT set_config('app.current_tenant_id', :tenant_id, true)"),
        {"tenant_id": str(tenant_id)},
    )
    orgs = _entity_rows(
        (await session.execute(_ORG_SQL, {"tenant_id": str(tenant_id)})).mappings().all(),
        "organization",
    )
    people = _entity_rows(
        (await session.execute(_PEOPLE_SQL, {"tenant_id": str(tenant_id)})).mappings().all(),
        "person",
    )
    return TenantIdentity(organizations=orgs, people=people)


def _side_of(role: str) -> str:
    role_l = str(role or "").strip().lower().strip("«»\"' ")
    if role_l in _SIDES:
        return _SIDES[role_l]
    if role_l.startswith("seller"):
        return "SELLER"
    if role_l.startswith("buyer"):
        return "BUYER"
    for prefix, side in _SIDE_PREFIXES:
        if role_l.startswith(prefix):
            return side
    return ""


def detect_our_participation(
    analysis: Mapping[str, Any] | None,
    identity: TenantIdentity,
) -> dict[str, Any]:
    """Which side of the document is ours, and who are the counterparties.

    Reads the analysis JSON directly (persons/organizations with their roles),
    so it works for a document that is only analysed and never applied.
    """
    analysis = analysis or {}
    participants: list[dict[str, Any]] = []
    counterparties: list[dict[str, Any]] = []
    sides: list[str] = []

    for kind, key in (("person", "persons"), ("organization", "organizations")):
        for item in analysis.get(key) or []:
            if not isinstance(item, Mapping):
                continue
            name = str(item.get("full_name") or item.get("name") or "").strip()
            inn = str(item.get("inn") or "").strip()
            ogrn = str(item.get("ogrn") or "").strip()
            role = str(item.get("role") or "").strip()
            entry = {
                "kind": kind,
                "name": name,
                "inn": inn,
                "role": role,
                "side": _side_of(role),
                "evidence": str(item.get("evidence") or "")[:300],
            }
            match = identity.match(name=name, inn=inn, ogrn=ogrn, kind=kind)
            if match is None:
                if role:
                    counterparties.append(entry)
                continue
            entity, basis = match
            entry["matched_by"] = basis
            entry["own_id"] = entity.id
            entry["own_name"] = entity.name
            item["is_our"] = True  # the panel and the executor read the same flag
            participants.append(entry)
            if entry["side"]:
                sides.append(entry["side"])

    side = ""
    if sides:
        # One side both ways means we are on both sides (ИП продаёт своё);
        # keep the first named side and let the UI show the participants.
        side = sides[0]
    role = ""
    if participants:
        agent = any("agent" in str(p.get("role") or "").lower() or "represent" in str(p.get("role") or "").lower() for p in participants)
        role = "AGENT" if agent else ("SIDE" if side else "PARTY")

    present = bool(participants)
    if not present:
        summary = "Наше участие в документе не найдено"
    elif side:
        label = {"SELLER": "продавца", "BUYER": "покупателя"}.get(side, "")
        summary = f"Мы на стороне {label}" if label else "Наше участие в документе"
    else:
        summary = "Наш участник найден, сторона не определена"
    return {
        "present": present,
        "side": side,
        "role": role,
        "participants": participants,
        "counterparties": counterparties,
        "summary": summary,
    }
