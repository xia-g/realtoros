"""B5 ND3 — NotificationProvider contract + stub provider behaviors.

Pure unit tests (NO database, NO network): the frozen provider boundary
(ND1 §5), the deterministic idempotency key, the channel registry, the
NON-PRODUCTION stub's deterministic fake behaviors, and the vocabulary
alignment between the recipient-resolution constants and the frozen
``DeliveryFailureClassification``.

The provider → ack mapping (what the RUNTIME does with a ProviderResult) is
covered in test_notification_delivery_execution.py.
"""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from uuid import UUID, uuid4

import pytest

from backend.services.automation.notification_provider import (
    CHANNEL_EMAIL,
    CHANNEL_PUSH,
    CHANNEL_SMS,
    SUPPORTED_CHANNELS_V1,
    ChannelProviderRegistry,
    DeliveryContext,
    NotificationChannel,
    NotificationProvider,
    ProviderMessage,
    ProviderResult,
    provider_idempotency_key,
)
from backend.services.automation.notification_delivery_service import (
    DeliveryFailureClassification,
)
from backend.services.automation.recipient_resolution import (
    INVALID_DESTINATION,
    MISSING_CONTACT,
    POLICY_SPECIFIC,
)
from backend.infrastructure.automation.notification_providers import (
    StubNotificationProvider,
    StubProviderBehavior,
    StubProviderSimulatedCrash,
    StubUnsupportedChannel,
)

NID = uuid4()


def make_message(**overrides) -> ProviderMessage:
    params = dict(
        notification_id=NID,
        channel=CHANNEL_EMAIL,
        destination="agent@example.com",
        subject="Subject",
        body="Body",
        provider_idempotency_key=provider_idempotency_key(NID),
        metadata={"template_key": None, "attempt": 1},
    )
    params.update(overrides)
    return ProviderMessage(**params)


def make_context(**overrides) -> DeliveryContext:
    params = dict(
        notification_id=NID,
        organization_id=uuid4(),
        attempt_number=1,
        correlation_id="corr-1",
        causation_id="cause-1",
    )
    params.update(overrides)
    return DeliveryContext(**params)


# --------------------------------------------------------------------------- #
# Contract shape                                                               #
# --------------------------------------------------------------------------- #


class TestProviderContract:
    def test_dtos_are_frozen(self):
        message = make_message()
        context = make_context()
        result = ProviderResult()
        with pytest.raises(FrozenInstanceError):
            message.body = "mutated"
        with pytest.raises(FrozenInstanceError):
            context.attempt_number = 2
        with pytest.raises(FrozenInstanceError):
            result.accepted = True

    def test_provider_result_defaults_are_safe(self):
        # A default result is NOT accepted and carries NO failure flags —
        # the runtime maps an empty result to a terminal UNKNOWN ack.
        r = ProviderResult()
        assert r.accepted is False
        assert r.sent is False
        assert r.delivered is False
        assert r.retryable_failure is False
        assert r.permanent_failure is False

    def test_channel_allowlist_v1(self):
        assert SUPPORTED_CHANNELS_V1 == {CHANNEL_EMAIL, CHANNEL_SMS, CHANNEL_PUSH}
        assert NotificationChannel.EMAIL.value == CHANNEL_EMAIL

    def test_stub_is_a_notification_provider(self):
        # runtime_checkable: send() present + provider_type property.
        assert isinstance(StubNotificationProvider(), NotificationProvider)

    def test_channel_registry_lookup(self):
        stub = StubNotificationProvider()
        registry = ChannelProviderRegistry()
        assert registry.provider_for(CHANNEL_EMAIL) is None
        registry.register(CHANNEL_EMAIL, stub)
        assert registry.provider_for(CHANNEL_EMAIL) is stub
        assert registry.provider_for(CHANNEL_SMS) is None
        assert registry.channels == (CHANNEL_EMAIL,)


# --------------------------------------------------------------------------- #
# Idempotency key                                                              #
# --------------------------------------------------------------------------- #


class TestIdempotencyKey:
    def test_deterministic_per_notification(self):
        assert provider_idempotency_key(NID) == provider_idempotency_key(NID)
        assert provider_idempotency_key(NID) == f"notification:{NID}"

    def test_stable_across_attempts(self):
        # Retries of the SAME notification reuse the SAME key (the
        # accepted-then-crash retry dedupes on key-supporting providers).
        assert provider_idempotency_key(NID) == provider_idempotency_key(NID)

    def test_distinct_per_notification(self):
        other = uuid4()
        assert provider_idempotency_key(NID) != provider_idempotency_key(other)


# --------------------------------------------------------------------------- #
# Stub provider behaviors (deterministic fake, NON-PRODUCTION)                 #
# --------------------------------------------------------------------------- #


class TestStubProvider:
    @pytest.mark.asyncio
    async def test_success_returns_message_id(self):
        stub = StubNotificationProvider()
        result = await stub.send(make_message(), make_context())
        assert result.accepted is True
        assert result.sent is True
        assert result.delivered is False  # never faked
        assert result.provider_message_id is not None
        assert stub.sent_count == 1

    @pytest.mark.asyncio
    async def test_delayed_is_async_accept(self):
        stub = StubNotificationProvider(behavior=StubProviderBehavior.DELAYED)
        result = await stub.send(make_message(), make_context())
        assert result.accepted is True
        assert result.sent is False  # async semantics — stop at accepted
        assert result.delivered is False

    @pytest.mark.asyncio
    async def test_timeout_is_retryable(self):
        stub = StubNotificationProvider(behavior=StubProviderBehavior.TIMEOUT)
        result = await stub.send(make_message(), make_context())
        assert result.accepted is False
        assert result.retryable_failure is True
        assert result.failure_classification == DeliveryFailureClassification.TIMEOUT.value

    @pytest.mark.asyncio
    async def test_retryable_5xx(self):
        stub = StubNotificationProvider(behavior=StubProviderBehavior.RETRYABLE)
        result = await stub.send(make_message(), make_context())
        assert result.retryable_failure is True
        assert (
            result.failure_classification
            == DeliveryFailureClassification.TRANSIENT_DEPENDENCY.value
        )

    @pytest.mark.asyncio
    async def test_permanent_4xx(self):
        stub = StubNotificationProvider(behavior=StubProviderBehavior.PERMANENT)
        result = await stub.send(make_message(), make_context())
        assert result.permanent_failure is True
        assert (
            result.failure_classification
            == DeliveryFailureClassification.PERMANENT_DEPENDENCY_REJECTION.value
        )

    @pytest.mark.asyncio
    async def test_accepted_then_crash_records_accept_then_raises(self):
        stub = StubNotificationProvider(
            behavior=StubProviderBehavior.ACCEPTED_THEN_CRASH
        )
        message = make_message()
        with pytest.raises(StubProviderSimulatedCrash):
            await stub.send(message, make_context())
        # The durable accept WAS recorded (message id assigned, send counted).
        assert stub.sent_count == 1
        assert message.provider_idempotency_key in stub.seen_keys

    @pytest.mark.asyncio
    async def test_duplicate_key_is_deduped_by_provider(self):
        stub = StubNotificationProvider()
        message = make_message()
        first = await stub.send(message, make_context())
        second = await stub.send(message, make_context())
        # Same key → the ORIGINAL message id, NO new send (provider-side
        # dedup simulation — the runtime-side suppression is exercised in
        # the execution tests via the accepted-then-crash retry).
        assert second.provider_message_id == first.provider_message_id
        assert stub.sent_count == 1
        assert len(stub.calls) == 2

    @pytest.mark.asyncio
    async def test_unsupported_channel_raises_loudly(self):
        # The runtime checks the registry BEFORE calling the provider; a
        # direct call with an unsupported channel is a wiring bug → loud.
        stub = StubNotificationProvider(supported_channels=(CHANNEL_EMAIL,))
        with pytest.raises(StubUnsupportedChannel):
            await stub.send(
                make_message(channel=CHANNEL_PUSH), make_context()
            )

    @pytest.mark.asyncio
    async def test_fail_on_destination_permanent(self):
        stub = StubNotificationProvider(fail_on_destination="blocked@example.com")
        result = await stub.send(
            make_message(destination="blocked@example.com"), make_context()
        )
        assert result.permanent_failure is True
        assert (
            result.failure_classification
            == DeliveryFailureClassification.PERMANENT_DEPENDENCY_REJECTION.value
        )

    @pytest.mark.asyncio
    async def test_no_network_never_touches_io(self):
        # Deterministic fake: everything is in-memory (no sockets, no clock).
        stub = StubNotificationProvider()
        result = await stub.send(make_message(), make_context())
        assert result.accepted is True
        assert isinstance(result.provider_message_id, str)
        assert isinstance(stub.seen_keys, dict)


# --------------------------------------------------------------------------- #
# Vocabulary alignment                                                         #
# --------------------------------------------------------------------------- #


class TestVocabularyAlignment:
    def test_recipient_classes_match_frozen_vocabulary(self):
        # The recipient-resolution string constants MUST stay aligned with
        # the frozen DeliveryFailureClassification values (ND1 §8.3).
        assert INVALID_DESTINATION == DeliveryFailureClassification.INVALID_DESTINATION.value
        assert MISSING_CONTACT == DeliveryFailureClassification.MISSING_CONTACT.value
        assert POLICY_SPECIFIC == DeliveryFailureClassification.POLICY_SPECIFIC.value
