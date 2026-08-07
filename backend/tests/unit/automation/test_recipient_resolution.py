"""B5 ND3 — recipient destination resolution (nd1-delivery-audit.md §7.1).

Pure unit tests (NO database): the canonical ``user_id → contact reader →
email/phone`` boundary, membership backstop (G0-B pass-through), and the
permanent/policy classifications for missing/inactive/foreign recipients.

The resolution → ack mapping inside the delivery loop is covered in
test_notification_delivery_execution.py.
"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest

from backend.services.automation.errors import MembershipCapabilityUnavailable
from backend.services.automation.recipient_resolution import (
    INVALID_DESTINATION,
    MISSING_CONTACT,
    POLICY_SPECIFIC,
    NotificationContactReader,
    RecipientContact,
    RecipientResolution,
    resolve_recipient_destination,
)

ORG = uuid4()
USER = uuid4()
SYSTEM_USER_ID = uuid4()
EMAIL = "agent@example.com"
PHONE = "+79990001122"


class FakeContactReader:
    """In-memory ``NotificationContactReader`` (org-scoped by key)."""

    def __init__(self, contacts=None) -> None:
        self._contacts: dict[tuple, RecipientContact] = dict(contacts or {})
        self.calls: list[tuple] = []

    async def get_contact(self, organization_id, user_id):
        self.calls.append((organization_id, user_id))
        return self._contacts.get((organization_id, user_id))


class FakeMembershipReader:
    def __init__(self, *, active: bool = True, unavailable: bool = False) -> None:
        self._active = active
        self._unavailable = unavailable

    async def is_active_member(self, organization_id, user_id) -> bool:
        if self._unavailable:
            raise MembershipCapabilityUnavailable(organization_id)
        return self._active


def contact(**overrides) -> RecipientContact:
    params = dict(
        user_id=USER,
        organization_id=ORG,
        email=EMAIL,
        phone=PHONE,
    )
    params.update(overrides)
    return RecipientContact(**params)


async def resolve(**kwargs) -> RecipientResolution:
    defaults = dict(
        organization_id=ORG,
        user_id=USER,
        contact_reader=FakeContactReader({(ORG, USER): contact()}),
    )
    defaults.update(kwargs)
    return await resolve_recipient_destination(**defaults)


# --------------------------------------------------------------------------- #
# Resolved outcomes                                                            #
# --------------------------------------------------------------------------- #


class TestResolved:
    @pytest.mark.asyncio
    async def test_valid_member_resolves_email(self):
        reader = FakeContactReader({(ORG, USER): contact()})
        r = await resolve_recipient_destination(
            organization_id=ORG,
            user_id=USER,
            contact_reader=reader,
            membership_reader=FakeMembershipReader(active=True),
        )
        assert r.resolved is True
        assert r.channel == "email"
        assert r.destination == EMAIL

    @pytest.mark.asyncio
    async def test_phone_fallback_resolves_sms(self):
        reader = FakeContactReader({(ORG, USER): contact(email=None)})
        r = await resolve_recipient_destination(
            organization_id=ORG, user_id=USER, contact_reader=reader
        )
        assert r.resolved is True
        assert r.channel == "sms"
        assert r.destination == PHONE

    @pytest.mark.asyncio
    async def test_destination_comes_only_from_contact_boundary(self):
        # No hardcoded destination: the resolution output is EXACTLY the
        # contact reader's address — never a default/inferred one.
        reader = FakeContactReader({(ORG, USER): contact()})
        r = await resolve_recipient_destination(
            organization_id=ORG, user_id=USER, contact_reader=reader
        )
        assert r.destination == EMAIL
        assert reader.calls == [(ORG, USER)]

    @pytest.mark.asyncio
    async def test_membership_capability_unavailable_skips_backstop(self):
        # G0-B pass-through: capability not live → validation skipped, the
        # contact boundary still resolves (caller already resolved in-org).
        r = await resolve_recipient_destination(
            organization_id=ORG,
            user_id=USER,
            contact_reader=FakeContactReader({(ORG, USER): contact()}),
            membership_reader=FakeMembershipReader(unavailable=True),
        )
        assert r.resolved is True
        assert r.destination == EMAIL


# --------------------------------------------------------------------------- #
# Permanent / policy outcomes                                                  #
# --------------------------------------------------------------------------- #


class TestPermanent:
    @pytest.mark.asyncio
    async def test_no_recipient_is_skipped_not_failed(self):
        # user_id None (escalation without a recipient) → the request stays
        # pending (ND1 §7.2) — NOT a failure, NOT retryable.
        r = await resolve(user_id=None)
        assert r.skipped is True
        assert r.resolved is False
        assert r.failure_classification is None

    @pytest.mark.asyncio
    async def test_system_user_never_tenant_recipient(self):
        # I28 / ADR-054 §2.9 — policy-classified permanent, no retry.
        r = await resolve(user_id=SYSTEM_USER_ID, system_user_id=SYSTEM_USER_ID)
        assert r.resolved is False
        assert r.failure_classification == POLICY_SPECIFIC
        assert r.reason == "system_user_not_tenant_recipient"

    @pytest.mark.asyncio
    async def test_missing_contact_is_permanent(self):
        r = await resolve(
            contact_reader=FakeContactReader({})  # unknown user
        )
        assert r.resolved is False
        assert r.failure_classification == MISSING_CONTACT
        assert r.reason == "contact_not_found"

    @pytest.mark.asyncio
    async def test_contact_without_address_is_missing_contact(self):
        reader = FakeContactReader({(ORG, USER): contact(email=None, phone=None)})
        r = await resolve_recipient_destination(
            organization_id=ORG, user_id=USER, contact_reader=reader
        )
        assert r.resolved is False
        assert r.failure_classification == MISSING_CONTACT
        assert r.reason == "contact_without_address"

    @pytest.mark.asyncio
    async def test_inactive_user_is_policy_specific(self):
        reader = FakeContactReader({(ORG, USER): contact(status="disabled")})
        r = await resolve_recipient_destination(
            organization_id=ORG, user_id=USER, contact_reader=reader
        )
        assert r.resolved is False
        assert r.failure_classification == POLICY_SPECIFIC
        assert r.reason == "inactive_or_disabled_contact"

    @pytest.mark.asyncio
    async def test_deleted_user_is_policy_specific(self):
        from datetime import datetime, timezone

        reader = FakeContactReader(
            {
                (ORG, USER): contact(
                    deleted_at=datetime.now(timezone.utc)
                )
            }
        )
        r = await resolve_recipient_destination(
            organization_id=ORG, user_id=USER, contact_reader=reader
        )
        assert r.failure_classification == POLICY_SPECIFIC

    @pytest.mark.asyncio
    async def test_foreign_org_membership_mismatch_is_invalid_destination(self):
        # User outside the org at claim time → permanent invalid_destination
        # + audit (defense-in-depth backstop, ND1 §7.1).
        r = await resolve(
            membership_reader=FakeMembershipReader(active=False)
        )
        assert r.resolved is False
        assert r.failure_classification == INVALID_DESTINATION
        assert r.reason == "not_an_active_member"

    @pytest.mark.asyncio
    async def test_membership_mismatch_wins_over_contact(self):
        # A contact may exist for a foreign user; the membership backstop
        # still rejects the delivery (never deliver cross-org).
        reader = FakeContactReader({(ORG, USER): contact()})
        r = await resolve_recipient_destination(
            organization_id=ORG,
            user_id=USER,
            contact_reader=reader,
            membership_reader=FakeMembershipReader(active=False),
        )
        assert r.failure_classification == INVALID_DESTINATION

    @pytest.mark.asyncio
    async def test_system_user_check_precedes_contact_read(self):
        # The policy check happens BEFORE the contact reader is consulted —
        # no address lookup for the system user at all.
        reader = FakeContactReader({(ORG, USER): contact()})
        r = await resolve_recipient_destination(
            organization_id=ORG,
            user_id=SYSTEM_USER_ID,
            contact_reader=reader,
            system_user_id=SYSTEM_USER_ID,
        )
        assert r.failure_classification == POLICY_SPECIFIC
        assert reader.calls == []  # never asked for the system user's contact


# --------------------------------------------------------------------------- #
# Reader is a runtime-checkable protocol                                       #
# --------------------------------------------------------------------------- #


def test_contact_reader_protocol_is_runtime_checkable():
    assert isinstance(FakeContactReader(), NotificationContactReader)
    assert isinstance(RecipientContact(user_id=USER, organization_id=ORG), RecipientContact)
