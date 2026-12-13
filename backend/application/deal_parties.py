"""Deal parties extracted from a document by the analysis stage.

Everything the analysis found about the people and organisations of a document
is persisted, not only the two sides of the deal:

* persons            → ``app.clients`` (one row per unique person)
* organisations      → ``app.counterparties`` (one row per unique organisation)
* sided parties      → ``app.deal_parties`` (BUYER / SELLER / *_AGENT)
* the whole payload  → ``app.extracted_data_records`` (jsonb, per document)

``app.clients.phone`` is NOT NULL, but deals documents often carry no phone;
the row is written with an empty phone, which means "unknown" rather than a
made-up number. Passport, ОГРН, bank details and other fields that have no
column in the canonical tables stay in the extracted-data payload.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from typing import Any, Iterable, Mapping

from sqlalchemy import text

_DOCUMENT_CLASS = {
    "dkp": "DKP_SALE",
    "act": "TRANSFER_ACT",
    "egrn": "EGRN_EXTRACT",
    "power_of_attorney": "POWER_OF_ATTORNEY",
    "contract": "OTHER",
    "lease": "OTHER",
    "invoice": "OTHER",
    "receipt": "OTHER",
    "passport": "OTHER",
}

_PERSON_ROLES = {
    "buyer": "BUYER",
    "seller": "SELLER",
}

_ORG_ROLES = {
    "buyer": "BUYER",
    "seller": "SELLER",
}

_AGENT_ROLE = {
    "BUYER": "BUYER_AGENT",
    "SELLER": "SELLER_AGENT",
}


@dataclass(frozen=True)
class ExtractedParty:
    """One person or organisation with its role in the deal (if any)."""

    kind: str  # "person" | "org"
    role: str  # BUYER / SELLER / BUYER_AGENT / SELLER_AGENT / "" (recorded, not sided)
    name: str
    last_name: str = ""
    first_name: str = ""
    middle_name: str = ""
    inn: str = ""
    snils: str = ""
    ogrn: str = ""
    kpp: str = ""
    phone: str = ""
    email: str = ""
    passport_series: str = ""
    passport_number: str = ""
    passport_issued_by: str = ""
    passport_issue_date: str = ""
    passport_department_code: str = ""
    birth_date: str = ""
    address: str = ""
    bank_name: str = ""
    bik: str = ""
    bank_account: str = ""
    share_percentage: str | None = None
    evidence: str = ""

    @property
    def is_sided(self) -> bool:
        return bool(self.role)

    def payload(self) -> dict[str, Any]:
        data = {
            "kind": self.kind,
            "role": self.role,
            "name": self.name,
        }
        for name in (
            "inn", "snils", "ogrn", "kpp", "phone", "email",
            "passport_series", "passport_number", "passport_issued_by",
            "passport_issue_date", "passport_department_code", "birth_date",
            "address", "bank_name", "bik", "bank_account", "share_percentage",
            "evidence",
        ):
            value = getattr(self, name)
            if value:
                data[name] = value
        return data


def _split_name(full_name: str) -> tuple[str, str, str]:
    """``Соколова Анна Сергеевна`` → (Соколова, Анна, Сергеевна)."""
    parts = [part for part in str(full_name or "").split() if part]
    if not parts:
        return "", "", ""
    if len(parts) == 1:
        return parts[0], "", ""
    if len(parts) == 2:
        return parts[0], parts[1], ""
    return parts[0], parts[1], " ".join(parts[2:])


def _clean(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _side_from_evidence(evidence: str) -> str:
    """Which deal side a representative or an unnamed organisation stands for."""
    folded = _clean(evidence).lower()
    if "продавц" in folded and "покупател" not in folded:
        return "SELLER"
    if "покупател" in folded and "продавц" not in folded:
        return "BUYER"
    if "продавц" in folded:
        return "SELLER"
    if "покупател" in folded:
        return "BUYER"
    return ""


def extract_parties(analysis: Mapping[str, Any] | None) -> list[ExtractedParty]:
    """Turn analysis persons/organizations into parties and role assignments."""
    analysis = analysis or {}
    parties: list[ExtractedParty] = []

    org_sides = {_clean(org.get("role")): _ORG_ROLES.get(_clean(org.get("role")), "")
                 for org in analysis.get("organizations") or []
                 if isinstance(org, Mapping)}
    has_seller = "SELLER" in org_sides.values()
    has_buyer = "BUYER" in org_sides.values()

    for person in analysis.get("persons") or []:
        if not isinstance(person, Mapping):
            continue
        full_name = _clean(person.get("full_name") or person.get("name"))
        if not full_name:
            continue
        doc_role = _clean(person.get("role")).lower()
        role = _PERSON_ROLES.get(doc_role, "")
        if not role and doc_role == "representative":
            side = _side_from_evidence(_clean(person.get("evidence")))
            if not side:
                side = "SELLER" if has_seller and not has_buyer else "BUYER" if has_buyer and not has_seller else ""
            role = _AGENT_ROLE.get(side, "")
        last_name, first_name, middle_name = _split_name(full_name)
        parties.append(
            ExtractedParty(
                kind="person",
                role=role,
                name=full_name,
                last_name=last_name,
                first_name=first_name,
                middle_name=middle_name,
                inn=_clean(person.get("inn")),
                snils=_clean(person.get("snils")),
                phone=_clean(person.get("phone")),
                email=_clean(person.get("email")),
                passport_series=_clean(person.get("passport_series")),
                passport_number=_clean(person.get("passport_number")),
                passport_issued_by=_clean(person.get("passport_issued_by")),
                passport_issue_date=_clean(person.get("passport_issue_date")),
                passport_department_code=_clean(person.get("passport_department_code")),
                birth_date=_clean(person.get("birth_date")),
                address=_clean(person.get("registration_address")),
                share_percentage=_clean(person.get("share")) or None,
                evidence=_clean(person.get("evidence")),
            )
        )

    for org in analysis.get("organizations") or []:
        if not isinstance(org, Mapping):
            continue
        name = _clean(org.get("name"))
        if not name:
            continue
        doc_role = _clean(org.get("role")).lower()
        role = _ORG_ROLES.get(doc_role, "")
        if not role and doc_role == "representative":
            role = _side_from_evidence(_clean(org.get("evidence")))
        parties.append(
            ExtractedParty(
                kind="org",
                role=role,
                name=name,
                inn=_clean(org.get("inn")),
                ogrn=_clean(org.get("ogrn")),
                kpp=_clean(org.get("kpp")),
                phone=_clean(org.get("phone")),
                email=_clean(org.get("email")),
                address=_clean(org.get("address")),
                bank_name=_clean(org.get("bank_name")),
                bik=_clean(org.get("bik")),
                bank_account=_clean(org.get("bank_account")),
                evidence=_clean(org.get("evidence")),
            )
        )

    return parties


_FIND_CLIENT = text(
    """
    SELECT client_id::text AS client_id
      FROM app.clients
     WHERE tenant_id = CAST(:tenant_id AS uuid)
       AND deleted_at IS NULL
       AND (
            inn = CAST(:inn AS text)
         OR snils = CAST(:snils AS text)
         OR (lower(last_name) = lower(:last_name)
             AND lower(first_name) = lower(:first_name)
             AND COALESCE(phone, '') = :phone)
       )
     ORDER BY created_at
     LIMIT 1
    """
)

_INSERT_CLIENT = text(
    """
    INSERT INTO app.clients (
        tenant_id, first_name, last_name, middle_name, phone, email,
        snils, inn, client_type, created_by
    ) VALUES (
        CAST(:tenant_id AS uuid), :first_name, :last_name, :middle_name, :phone, :email,
        :snils, :inn, 'INDIVIDUAL', CAST(:user_id AS uuid)
    )
    RETURNING client_id::text AS client_id
    """
)

_UPDATE_CLIENT = text(
    """
    UPDATE app.clients
       SET email = COALESCE(NULLIF(:email, ''), email),
           snils = COALESCE(NULLIF(:snils, ''), snils),
           inn = COALESCE(NULLIF(:inn, ''), inn),
           version = version + 1,
           updated_at = clock_timestamp(),
           updated_by = CAST(:user_id AS uuid)
     WHERE client_id = CAST(:client_id AS uuid)
    """
)

_FIND_COUNTERPARTY = text(
    """
    SELECT counterparty_id::text AS counterparty_id
      FROM app.counterparties
     WHERE tenant_id = CAST(:tenant_id AS uuid)
       AND deleted_at IS NULL
       AND ((:inn <> '' AND inn = :inn) OR lower(name) = lower(:name))
     ORDER BY created_at
     LIMIT 1
    """
)

_INSERT_COUNTERPARTY = text(
    """
    INSERT INTO app.counterparties (
        tenant_id, name, counterparty_type, inn, kpp, phone, email, created_by
    ) VALUES (
        CAST(:tenant_id AS uuid), :name, :counterparty_type, :inn, :kpp, :phone, :email,
        CAST(:user_id AS uuid)
    )
    RETURNING counterparty_id::text AS counterparty_id
    """
)

_UPDATE_COUNTERPARTY = text(
    """
    UPDATE app.counterparties
       SET inn = COALESCE(NULLIF(:inn, ''), inn),
           kpp = COALESCE(NULLIF(:kpp, ''), kpp),
           phone = COALESCE(NULLIF(:phone, ''), phone),
           email = COALESCE(NULLIF(:email, ''), email),
           contact_person = COALESCE(NULLIF(:contact_person, ''), contact_person),
           version = version + 1,
           updated_at = clock_timestamp(),
           updated_by = CAST(:user_id AS uuid)
     WHERE counterparty_id = CAST(:counterparty_id AS uuid)
    """
)

_DEAL_PARTY_EXISTS = text(
    """
    SELECT 1
      FROM app.deal_parties
     WHERE deal_id = CAST(:deal_id AS uuid)
       AND role = :role
       AND client_id IS NOT DISTINCT FROM CAST(:client_id AS uuid)
       AND counterparty_id IS NOT DISTINCT FROM CAST(:counterparty_id AS uuid)
     LIMIT 1
    """
)

_INSERT_DEAL_PARTY = text(
    """
    INSERT INTO app.deal_parties (
        deal_id, tenant_id, role, client_id, counterparty_id, share_percentage, user_id
    ) VALUES (
        CAST(:deal_id AS uuid), CAST(:tenant_id AS uuid), :role,
        CAST(:client_id AS uuid), CAST(:counterparty_id AS uuid),
        CAST(:share_percentage AS numeric), CAST(:user_id AS uuid)
    )
    ON CONFLICT DO NOTHING
    """
)

_INSERT_EXTRACTED_DATA = text(
    """
    INSERT INTO app.extracted_data_records (
        tenant_id, document_id, document_version_id, document_classification,
        confidence_score, cadastral_number, transaction_price, contract_date,
        seller_inn, buyer_inn, seller_name, buyer_name,
        extracted_fields_payload, created_by
    ) VALUES (
        CAST(:tenant_id AS uuid), CAST(:document_id AS uuid), CAST(:document_version_id AS uuid),
        :classification, :confidence, :cadastral_number,
        CAST(:transaction_price AS numeric), CAST(:contract_date AS date),
        :seller_inn, :buyer_inn, :seller_name, :buyer_name,
        CAST(:payload AS jsonb), CAST(:user_id AS uuid)
    )
    RETURNING extracted_data_id::text AS extracted_data_id
    """
)


def _inn_of(parties: Iterable[ExtractedParty], role: str) -> str:
    for party in parties:
        if party.role == role and party.inn:
            return party.inn
    return ""


def _name_of(parties: Iterable[ExtractedParty], role: str) -> str:
    for party in parties:
        if party.role == role:
            return party.name
    return ""


async def persist_extracted_data(
    session: Any,
    *,
    tenant_id: str,
    user_id: str,
    document_id: str,
    analysis: Mapping[str, Any] | None,
    parties: list[ExtractedParty],
    cadastral_number: str = "",
    transaction_price: Any = None,
    contract_date: Any = None,
) -> str | None:
    """Store the full analysis payload for a canonical document (idempotent by document)."""
    if not document_id:
        return None
    existing = (
        await session.execute(
            text(
                "SELECT extracted_data_id::text AS id FROM app.extracted_data_records "
                "WHERE tenant_id = CAST(:t AS uuid) AND document_id = CAST(:d AS uuid) "
                "AND deleted_at IS NULL LIMIT 1"
            ),
            {"t": tenant_id, "d": document_id},
        )
    ).mappings().first()
    if existing:
        return existing["id"]

    version = (
        await session.execute(
            text(
                "SELECT version_id::text AS id FROM app.document_versions "
                "WHERE document_id = CAST(:d AS uuid) ORDER BY version_number LIMIT 1"
            ),
            {"d": document_id},
        )
    ).mappings().first()
    if version is None:
        return None

    analysis = analysis or {}
    confidence = analysis.get("overall_confidence") or analysis.get("confidence")
    if isinstance(confidence, Mapping):
        confidence = confidence.get("overall") or confidence.get("document_type")
    try:
        confidence_value = float(confidence if confidence is not None else 0.0)
    except (TypeError, ValueError):
        confidence_value = 0.0
    confidence_value = min(max(confidence_value, 0.0), 1.0)

    if isinstance(contract_date, str) and contract_date:
        try:
            contract_date = date.fromisoformat(contract_date[:10])
        except ValueError:
            contract_date = None
    if not contract_date:
        contract_date = None

    doc_type = str(analysis.get("document_type") or "").lower()
    document_class = _DOCUMENT_CLASS.get(doc_type, "OTHER")
    payload = {
        "document_classification": document_class,
        "parties": [party.payload() for party in parties],
        "persons": analysis.get("persons") or [],
        "organizations": analysis.get("organizations") or [],
        "properties": analysis.get("properties") or [],
        "amounts": analysis.get("amounts") or [],
        "obligations": analysis.get("obligations") or [],
        "key_dates": analysis.get("key_dates") or {},
        "number": analysis.get("number"),
        "date": analysis.get("date"),
        "document_type": analysis.get("document_type"),
    }
    # app.document_class_schemas declares these keys mandatory per class; the
    # trigger on extracted_data_records rejects the insert without them.
    if cadastral_number:
        payload["cadastral_number"] = cadastral_number
    if transaction_price is not None:
        payload["transaction_price"] = str(transaction_price)
    if contract_date is not None:
        payload["contract_date"] = contract_date.isoformat()
    row = (
        await session.execute(
            _INSERT_EXTRACTED_DATA,
            {
                "tenant_id": tenant_id,
                "document_id": document_id,
                "document_version_id": version["id"],
                "classification": document_class,
                "confidence": confidence_value,
                "cadastral_number": cadastral_number or None,
                "transaction_price": transaction_price,
                "contract_date": contract_date,
                "seller_inn": _inn_of(parties, "SELLER") or None,
                "buyer_inn": _inn_of(parties, "BUYER") or None,
                "seller_name": _name_of(parties, "SELLER") or None,
                "buyer_name": _name_of(parties, "BUYER") or None,
                "payload": json.dumps(payload, ensure_ascii=False, default=str),
                "user_id": user_id,
            },
        )
    ).mappings().first()
    return row["extracted_data_id"] if row else None


async def persist_deal_parties(
    session: Any,
    *,
    tenant_id: str,
    user_id: str,
    deal_id: str,
    parties: list[ExtractedParty],
    identity: Any | None = None,
) -> dict[str, Any]:
    """Write every party: clients, counterparties and the sided deal parties.

    A party that is the tenant itself (its organisation or its employee) is
    never written as a client or a counterparty: it is linked to the deal as
    our own participant, with ``user_id`` when the person is a known user.
    """
    created_clients = updated_clients = created_counterparties = updated_counterparties = 0
    linked: list[dict[str, Any]] = []
    own: list[dict[str, Any]] = []

    for party in parties:
        match = None
        if identity is not None and getattr(identity, "known", False):
            match = identity.match(
                name=party.name,
                inn=party.inn,
                ogrn=party.ogrn,
                kind=party.kind,
            )
        if match is not None:
            entity, basis = match
            own.append(
                {
                    "name": party.name,
                    "role": party.role,
                    "own_name": entity.name,
                    "matched_by": basis,
                    "kind": entity.kind,
                }
            )
            if not party.is_sided:
                continue
            link_params = {
                "deal_id": deal_id,
                "tenant_id": tenant_id,
                "role": party.role,
                "client_id": None,
                "counterparty_id": None,
                "share_percentage": None,
                "user_id": entity.id if entity.kind == "person" else None,
            }
            await session.execute(_INSERT_DEAL_PARTY, link_params)
            linked.append({"name": party.name, "role": party.role, "status": "own"})
            continue

        if party.kind == "person":
            params = {
                "tenant_id": tenant_id,
                "user_id": user_id,
                "inn": party.inn or None,
                "snils": party.snils.replace(" ", "").replace("-", "") or None,
                "last_name": party.last_name or party.name,
                "first_name": party.first_name or party.name,
                "middle_name": party.middle_name or None,
                "phone": party.phone,
                "email": party.email or None,
            }
            found = (await session.execute(_FIND_CLIENT, params)).mappings().first()
            if found:
                client_id = found["client_id"]
                await session.execute(_UPDATE_CLIENT, {**params, "client_id": client_id})
                updated_clients += 1
            else:
                row = (await session.execute(_INSERT_CLIENT, params)).mappings().first()
                client_id = row["client_id"] if row else None
                created_clients += 1
            counterparty_id = None
        else:
            params = {
                "tenant_id": tenant_id,
                "user_id": user_id,
                "name": party.name,
                "counterparty_type": "LEGAL_ENTITY",
                "inn": party.inn or None,
                "kpp": party.kpp or None,
                "phone": party.phone,
                "email": party.email or None,
                "contact_person": None,
            }
            found = (await session.execute(_FIND_COUNTERPARTY, params)).mappings().first()
            if found:
                counterparty_id = found["counterparty_id"]
                await session.execute(_UPDATE_COUNTERPARTY, {**params, "counterparty_id": counterparty_id})
                updated_counterparties += 1
            else:
                row = (await session.execute(_INSERT_COUNTERPARTY, params)).mappings().first()
                counterparty_id = row["counterparty_id"] if row else None
                created_counterparties += 1
            client_id = None

        if not party.is_sided:
            continue
        share = party.share_percentage
        try:
            share_value = float(str(share).replace("%", "").replace(",", ".")) if share else None
        except (TypeError, ValueError):
            share_value = None
        if share_value is not None and not 0 < share_value <= 100:
            share_value = None
        link_params = {
            "deal_id": deal_id,
            "tenant_id": tenant_id,
            "role": party.role,
            "client_id": client_id,
            "counterparty_id": counterparty_id,
            "share_percentage": share_value,
            "user_id": None,
        }
        if (await session.execute(_DEAL_PARTY_EXISTS, link_params)).first():
            linked.append({"name": party.name, "role": party.role, "status": "existing"})
            continue
        await session.execute(_INSERT_DEAL_PARTY, link_params)
        linked.append({"name": party.name, "role": party.role, "status": "created"})

    return {
        "clients_created": created_clients,
        "clients_updated": updated_clients,
        "counterparties_created": created_counterparties,
        "counterparties_updated": updated_counterparties,
        "deal_parties": linked,
        "own_parties": own,
    }
