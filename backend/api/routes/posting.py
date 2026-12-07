"""Production posting API — ``/api/v1/accounting/postings``.

WO_POSTING_API_PRODUCTION.md: the legacy ``backend.app.router`` endpoint is not
mounted here; this module is the production surface, wired into
``backend.api.router`` and therefore into ``backend.main:create_app``.

Contract highlights:

* every error is RFC 7807 ``application/problem+json`` with a short ``type``
  slug and the machine-readable ``code`` extension;
* ``Idempotency-Key`` is mandatory, unique per ``(tenant, operation, key)``;
  the key row, the ledger entry with its legs and the saved response commit in
  one transaction, so a failed request leaves nothing behind;
* a repeat with the same key and the same normalised payload returns the saved
  status and body (``Idempotent-Replayed: true``) and writes no second entry;
  the same key with a different payload answers 409;
* a deal id outside the caller's tenant answers 404, never 403.
"""
from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.api.dependencies import (
    TenantContext,
    get_active_tenant_context,
    get_session,
    require_tenant_id,
)
from backend.domains.accounting.models import LedgerEntry
from backend.infrastructure.accounting.ledger_repository import PostgresLedgerEntryRepository
from backend.platform.errors.base import DomainInvariantError

router = APIRouter(prefix="/accounting", tags=["Accounting (production)"])

PROBLEM_CONTENT_TYPE = "application/problem+json"
POSTING_OPERATION = "record_posting"
POSTING_ROLES = frozenset({"admin", "manager", "agent"})
IDEMPOTENCY_HEADER = "Idempotency-Key"
KEY_MIN_LENGTH = 8
KEY_MAX_LENGTH = 128


class PostingLegIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account_number: str = Field(min_length=1, max_length=32)
    debit_amount: Decimal = Field(default=Decimal("0"), ge=0, max_digits=15, decimal_places=2)
    credit_amount: Decimal = Field(default=Decimal("0"), ge=0, max_digits=15, decimal_places=2)


class PostingCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    description: str = Field(min_length=1, max_length=500)
    deal_id: UUID | None = None
    # The "at least two legs" rule belongs to the F-9 aggregate: it answers
    # POSTING_INCOMPLETE, not a schema error.
    legs: list[PostingLegIn]


def problem(
    status_code: int,
    type_slug: str,
    title: str,
    detail: str,
    code: str,
    instance: str | None = None,
    errors: list[dict] | None = None,
    request_id: str | None = None,
) -> JSONResponse:
    """RFC 7807 body: short ``type`` slug plus the internal ``code``."""
    body: dict = {
        "type": type_slug,
        "title": title,
        "status": status_code,
        "detail": detail,
        "code": code,
    }
    if instance is not None:
        body["instance"] = instance
    if errors:
        body["errors"] = errors
    if request_id:
        body["request_id"] = request_id
    return JSONResponse(status_code=status_code, content=body, media_type=PROBLEM_CONTENT_TYPE)


def _canonical_fingerprint(payload: dict) -> str:
    """Stable hash of the request: key order, whitespace and Decimal formatting
    must not change the result, or a harmless repeat would answer 409."""
    normalized = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _decimal_str(value: Decimal | float | None) -> str:
    return f"{Decimal(str(value or 0)).quantize(Decimal('0.01')):.2f}"


def _entry_payload(entry: LedgerEntry) -> dict:
    total_debit = sum((Decimal(str(leg.debit_amount or 0)) for leg in entry.legs), Decimal("0"))
    total_credit = sum((Decimal(str(leg.credit_amount or 0)) for leg in entry.legs), Decimal("0"))
    return {
        "id": str(entry.id),
        "tenant_id": str(entry.tenant_id),
        "description": entry.description,
        "deal_id": str(entry.deal_id) if entry.deal_id else None,
        "total_debit": _decimal_str(total_debit),
        "total_credit": _decimal_str(total_credit),
        "legs": [
            {
                "account_number": leg.account_number,
                "debit_amount": _decimal_str(leg.debit_amount),
                "credit_amount": _decimal_str(leg.credit_amount),
            }
            for leg in entry.legs
        ],
    }


async def _bind_tenant(session: AsyncSession, tenant_id: UUID, user_id: UUID) -> None:
    await session.execute(
        text("SELECT app.bind_session(:t, :u, 'USER', NULL)"),
        {"t": str(tenant_id), "u": str(user_id)},
    )


async def _deal_belongs_to_tenant(session: AsyncSession, deal_id: UUID, tenant_id: UUID) -> bool:
    row = await session.execute(
        text("SELECT 1 FROM app.deals WHERE deal_id = :deal_id AND tenant_id = :tenant_id"),
        {"deal_id": str(deal_id), "tenant_id": str(tenant_id)},
    )
    return row.first() is not None


def _request_id(request: Request) -> str | None:
    return request.headers.get("X-Request-ID")


@router.post("/postings", status_code=status.HTTP_201_CREATED)
async def create_posting(
    request: Request,
    ctx: TenantContext = Depends(get_active_tenant_context),
    session: AsyncSession = Depends(get_session),
):
    instance = request.url.path
    request_id = _request_id(request)

    key = (request.headers.get(IDEMPOTENCY_HEADER) or "").strip()
    if not KEY_MIN_LENGTH <= len(key) <= KEY_MAX_LENGTH:
        return problem(
            status.HTTP_400_BAD_REQUEST,
            "invalid-request",
            "Idempotency key is missing or malformed",
            f"{IDEMPOTENCY_HEADER} is required and must be {KEY_MIN_LENGTH}-{KEY_MAX_LENGTH} characters.",
            "IDEMPOTENCY_KEY_INVALID",
            instance,
            request_id=request_id,
        )

    try:
        raw = await request.json()
    except Exception:
        return problem(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "invalid-request",
            "Request body is not valid JSON",
            "The request body must be a JSON object.",
            "VALIDATION_ERROR",
            instance,
            request_id=request_id,
        )

    try:
        body = PostingCreateRequest.model_validate(raw)
    except ValidationError as exc:
        return problem(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "invalid-request",
            "Request validation failed",
            "The posting payload does not match the contract.",
            "VALIDATION_ERROR",
            instance,
            errors=[
                {"loc": list(err["loc"]), "msg": err["msg"], "type": err["type"]}
                for err in exc.errors()
            ],
            request_id=request_id,
        )

    if ctx.role_code not in POSTING_ROLES:
        return problem(
            status.HTTP_403_FORBIDDEN,
            "forbidden",
            "Role may not record postings",
            f"Role '{ctx.role_code}' may not create accounting postings.",
            "POSTING_FORBIDDEN",
            instance,
            request_id=request_id,
        )

    tenant_id = require_tenant_id(ctx)
    await _bind_tenant(session, tenant_id, ctx.user_id)

    if body.deal_id is not None and not await _deal_belongs_to_tenant(
        session, body.deal_id, tenant_id
    ):
        await session.rollback()
        return problem(
            status.HTTP_404_NOT_FOUND,
            "not-found",
            "Referenced deal is not available",
            "The deal does not exist in this tenant.",
            "POSTING_REFERENCE_NOT_FOUND",
            instance,
            request_id=request_id,
        )

    entry = LedgerEntry(
        tenant_id=tenant_id,
        deal_id=body.deal_id,
        description=body.description,
    )
    for leg in body.legs:
        entry.add_leg(leg.account_number, float(leg.debit_amount), float(leg.credit_amount))

    try:
        entry.validate_double_entry_balance()
    except DomainInvariantError as exc:
        await session.rollback()
        return problem(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "domain-invariant-violation",
            "Posting is incomplete",
            str(exc),
            "POSTING_INCOMPLETE",
            instance,
            request_id=request_id,
        )

    fingerprint = _canonical_fingerprint(
        {
            "operation": POSTING_OPERATION,
            "description": body.description,
            "deal_id": str(body.deal_id) if body.deal_id else None,
            "legs": [
                {
                    "account_number": leg.account_number,
                    "debit_amount": _decimal_str(leg.debit_amount),
                    "credit_amount": _decimal_str(leg.credit_amount),
                }
                for leg in body.legs
            ],
        }
    )

    try:
        inserted = (
            await session.execute(
                text(
                    """
                    INSERT INTO app.posting_idempotency_keys
                        (tenant_id, operation, idempotency_key, request_fingerprint, state)
                    VALUES
                        (:tenant_id, :operation, :key, :fingerprint, 'IN_PROGRESS')
                    ON CONFLICT (tenant_id, operation, idempotency_key) DO NOTHING
                    RETURNING 1
                    """
                ),
                {
                    "tenant_id": str(tenant_id),
                    "operation": POSTING_OPERATION,
                    "key": key,
                    "fingerprint": fingerprint,
                },
            )
        ).first()

        if inserted is None:
            stored = (
                await session.execute(
                    text(
                        """
                        SELECT request_fingerprint, state, response_status, response_body
                          FROM app.posting_idempotency_keys
                         WHERE tenant_id = :tenant_id
                           AND operation = :operation
                           AND idempotency_key = :key
                         FOR UPDATE
                        """
                    ),
                    {
                        "tenant_id": str(tenant_id),
                        "operation": POSTING_OPERATION,
                        "key": key,
                    },
                )
            ).mappings().first()

            if stored is None:  # the concurrent request rolled back; retry once
                await session.rollback()
                return problem(
                    status.HTTP_409_CONFLICT,
                    "idempotency-conflict",
                    "Idempotency key is in use",
                    "A concurrent request with this key was rolled back; retry the request.",
                    "IDEMPOTENCY_KEY_IN_PROGRESS",
                    instance,
                    request_id=request_id,
                )

            if stored["state"] != "COMPLETED" or stored["response_body"] is None:
                # A reserved key without a recorded response is never replayed,
                # whatever the payload: the caller retries once the other
                # transaction has finished.
                await session.rollback()
                return problem(
                    status.HTTP_409_CONFLICT,
                    "idempotency-conflict",
                    "Idempotency key is in progress",
                    "The request with this key has not completed; retry it.",
                    "IDEMPOTENCY_KEY_IN_PROGRESS",
                    instance,
                    request_id=request_id,
                )

            if stored["request_fingerprint"] != fingerprint:
                await session.rollback()
                return problem(
                    status.HTTP_409_CONFLICT,
                    "idempotency-conflict",
                    "Idempotency key was reused with another payload",
                    "The key is already bound to a different request body.",
                    "IDEMPOTENCY_KEY_REUSED",
                    instance,
                    request_id=request_id,
                )

            saved = stored["response_body"]
            await session.rollback()
            # The saved status stays in the row (it is part of the recorded
            # response); the replay itself is a 200 with the same body.
            return JSONResponse(
                status_code=status.HTTP_200_OK,
                content=saved,
                media_type="application/json",
                headers={
                    "Idempotent-Replayed": "true",
                    "Idempotent-Original-Status": str(int(stored["response_status"])),
                },
            )

        repository = PostgresLedgerEntryRepository(session, actor_id=ctx.user_id)
        await repository.save(entry)

        payload = _entry_payload(entry)
        await session.execute(
            text(
                """
                UPDATE app.posting_idempotency_keys
                   SET state = 'COMPLETED',
                       ledger_entry_id = :entry_id,
                       response_status = :response_status,
                       response_body = CAST(:response_body AS jsonb),
                       completed_at = clock_timestamp()
                 WHERE tenant_id = :tenant_id
                   AND operation = :operation
                   AND idempotency_key = :key
                """
            ),
            {
                "entry_id": str(entry.id),
                "response_status": status.HTTP_201_CREATED,
                "response_body": json.dumps(payload),
                "tenant_id": str(tenant_id),
                "operation": POSTING_OPERATION,
                "key": key,
            },
        )
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        sqlstate = getattr(exc.orig, "sqlstate", None)
        if sqlstate == "23503":
            return problem(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "domain-invariant-violation",
                "Posting references an unknown object",
                "A referenced deal, account or user does not exist in this tenant.",
                "POSTING_REFERENCE_INVALID",
                instance,
                request_id=request_id,
            )
        return problem(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "domain-invariant-violation",
            "Posting is incomplete",
            "The database rejected the posting: it is not a complete double entry.",
            "POSTING_INCOMPLETE",
            instance,
            request_id=request_id,
        )

    return JSONResponse(status_code=status.HTTP_201_CREATED, content=payload)


@router.get("/postings/{entry_id}")
async def get_posting(
    entry_id: UUID,
    request: Request,
    ctx: TenantContext = Depends(get_active_tenant_context),
    session: AsyncSession = Depends(get_session),
):
    instance = request.url.path
    request_id = _request_id(request)

    tenant_id = require_tenant_id(ctx)
    await _bind_tenant(session, tenant_id, ctx.user_id)

    repository = PostgresLedgerEntryRepository(session)
    entry = await repository.get_by_id(entry_id)
    if entry is None or entry.tenant_id != tenant_id:
        # A foreign entry answers exactly like a missing one.
        return problem(
            status.HTTP_404_NOT_FOUND,
            "not-found",
            "Posting is not available",
            "The posting does not exist in this tenant.",
            "POSTING_NOT_FOUND",
            instance,
            request_id=request_id,
        )

    return JSONResponse(status_code=status.HTTP_200_OK, content=_entry_payload(entry))
