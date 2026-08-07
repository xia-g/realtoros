"""B5 ND3 — recipient destination resolution (nd1-delivery-audit.md §7.1).

Canonical destination source: the request's ``recipient user_id`` (resolved
at creation, N3) → a **User/Identity contact reader** → email/phone. The
reader is a Notification-domain READ port over ``users.email/phone``
(Identity owns the data, Notification owns the read contract); Automation
has NO direct access to addresses and there are NO hardcoded destinations.

Decisions (frozen in ND1 §7.1/§7.2 — this module implements them):

- ``user_id`` is None (escalation without a resolved recipient) → the worker
  does NOT deliver; the request STAYS pending (``skipped``) until
  cancellation/policy — audit ``invalid_recipient``.
- ``SYSTEM_USER_ID`` is never a tenant recipient (I28 / ADR-054 §2.9) →
  permanent ``policy_specific`` (policy rule, not a malformed address).
- Org membership validation is a defense-in-depth backstop at claim time via
  ``OrganizationMembershipReader``; G0-B pass-through: capability not live
  (``MembershipCapabilityUnavailable``) → validation skipped (the S3/S4
  caller already resolved the recipient in-org). A membership mismatch at
  claim → permanent ``invalid_destination`` + audit.
- Contact missing / no address on the contact → permanent ``missing_contact``
  (terminal, no retry cycle).
- Inactive/disabled contact (``status != active`` or ``deleted_at`` set) →
  policy-classified permanent ``policy_specific`` (NOT retryable).

Channel derivation (v1, no channel column on the request): email when the
contact has an email, else SMS when it has a phone, else ``missing_contact``.
A channel without a configured provider is a SEPARATE permanent failure
(``unsupported_channel``) decided by the delivery executor.

Failure-classification STRING constants below deliberately mirror the frozen
``DeliveryFailureClassification`` values (notification_delivery_service.py)
without importing it — this module stays stdlib-only and import-free of the
service (the executor passes the string through; ``_as_value`` accepts both).
An alignment test pins the two vocabularies together.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, runtime_checkable
from uuid import UUID

from backend.services.automation.errors import MembershipCapabilityUnavailable

# --------------------------------------------------------------------------- #
# Failure classification strings (mirror of the frozen delivery vocabulary —  #
# ND1 §8.3; values MUST match DeliveryFailureClassification, pinned by test)   #
# --------------------------------------------------------------------------- #

#: Permanent/policy classes produced by recipient resolution (never retryable).
INVALID_DESTINATION = "invalid_destination"
MISSING_CONTACT = "missing_contact"
POLICY_SPECIFIC = "policy_specific"

#: User status values treated as deliverable (identity-owned, users.status).
ACTIVE_USER_STATUS = "active"


@dataclass(frozen=True, slots=True)
class RecipientContact:
    """Read-model of a recipient's contact data (Identity-owned fields).

    Read via ``NotificationContactReader`` — the ONLY sanctioned path to
    addresses. ``status`` mirrors ``users.status``; ``deleted_at`` mirrors
    ``users.deleted_at`` (soft-deleted users are never deliverable).
    """

    user_id: UUID
    organization_id: UUID | None
    email: str | None = None
    phone: str | None = None
    status: str = ACTIVE_USER_STATUS
    deleted_at: datetime | None = None


@runtime_checkable
class NotificationContactReader(Protocol):
    """Read-only recipient contact port (Notification domain, ND1 §7.1).

    Org-scoped by construction (org_id is part of every call); returns the
    contact for ``(org, user)`` or None. Implementations read
    ``users.email/phone`` — Identity owns the data, Notification owns this
    read contract. Never writes, never infers.
    """

    async def get_contact(
        self, organization_id: UUID | None, user_id: UUID
    ) -> RecipientContact | None:
        """Contact for the user in the org, or None (unknown/foreign)."""
        ...


@dataclass(frozen=True, slots=True)
class RecipientResolution:
    """Outcome of recipient destination resolution.

    Exactly one of:
    - ``resolved=True`` → ``channel`` + ``destination`` (address from the
      contact boundary only);
    - ``skipped=True`` → no recipient at all (``user_id`` None) — the request
      stays pending (ND1 §7.2), NOT a failure;
    - ``resolved=False`` → permanent/policy ``failure_classification`` +
      ``reason`` (terminal — the executor acks permanently_failed).
    """

    resolved: bool = False
    channel: str | None = None
    destination: str | None = None
    skipped: bool = False
    failure_classification: str | None = None  # permanent class value (see above)
    reason: str | None = None


async def resolve_recipient_destination(
    *,
    organization_id: UUID | None,
    user_id: UUID | None,
    contact_reader: NotificationContactReader,
    membership_reader=None,
    system_user_id: UUID | None = None,
) -> RecipientResolution:
    """Resolve the delivery destination for a claim (outside any tx).

    Order of evaluation (defense-in-depth, ND1 §7.1):
    1. no recipient (``user_id`` None) → skipped (stays pending);
    2. ``SYSTEM_USER_ID`` → permanent policy_specific (I28);
    3. membership backstop (reader wired + capability live): non-member /
       foreign org → permanent invalid_destination; G0-B pass-through skips;
    4. contact missing → permanent missing_contact;
    5. inactive/disabled contact → permanent policy_specific;
    6. no address on the contact → permanent missing_contact;
    7. resolved: email preferred, else phone (v1 channel derivation).
    """
    if user_id is None:
        return RecipientResolution(skipped=True, reason="no_recipient")

    if system_user_id is not None and user_id == system_user_id:
        # I28 / ADR-054 §2.9 — SYSTEM_USER_ID is never a tenant recipient.
        return RecipientResolution(
            failure_classification=POLICY_SPECIFIC,
            reason="system_user_not_tenant_recipient",
        )

    if membership_reader is not None:
        try:
            is_member = await membership_reader.is_active_member(
                organization_id, user_id
            )
        except MembershipCapabilityUnavailable:
            # G0-B pass-through — capability not live: skip the backstop
            # (the S3/S4 caller already resolved the recipient in-org).
            is_member = None
        if is_member is False:
            # Foreign-org / non-member at claim time — permanent + audit.
            return RecipientResolution(
                failure_classification=INVALID_DESTINATION,
                reason="not_an_active_member",
            )

    contact = await contact_reader.get_contact(organization_id, user_id)
    if contact is None:
        return RecipientResolution(
            failure_classification=MISSING_CONTACT,
            reason="contact_not_found",
        )
    if contact.deleted_at is not None or contact.status != ACTIVE_USER_STATUS:
        return RecipientResolution(
            failure_classification=POLICY_SPECIFIC,
            reason="inactive_or_disabled_contact",
        )

    if contact.email:
        return RecipientResolution(
            resolved=True, channel="email", destination=contact.email
        )
    if contact.phone:
        return RecipientResolution(
            resolved=True, channel="sms", destination=contact.phone
        )
    return RecipientResolution(
        failure_classification=MISSING_CONTACT,
        reason="contact_without_address",
    )
