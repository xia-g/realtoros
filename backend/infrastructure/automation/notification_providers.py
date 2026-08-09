"""B5 ND3 — NON-PRODUCTION deterministic stub notification provider.

⚠️  NOT PRODUCTION CODE — test/dev adapter only. ⚠️

There are ZERO production providers in this repository (ND1 §6: no email/
SMTP/push code, no SMTP creds in config). The **production delivery gate
(G6/G7) stays OPEN**: a real provider plugs in by configuration (ND5+), NOT
by code, and this stub must never be wired in production. Its name and
docstrings say so; the runtime treats it like any other
``NotificationProvider``.

``StubNotificationProvider`` is a DETERMINISTIC fake (no network, no wall
clock, no randomness — repeatable tests, T5-friendly):

- **Provider-side idempotency simulation**: it remembers every
  ``provider_idempotency_key`` it has durably accepted. A repeated key
  returns the ORIGINAL ``provider_message_id`` WITHOUT a new send
  (``sent_count`` stays put) — exactly how a key-supporting provider
  dedupes the accepted-then-crash retry.
- **Behaviors** (``StubProviderBehavior``):
  - ``SUCCESS`` — sync accept+send (SMTP-250 semantics): accepted+sent,
    message id returned.
  - ``DELAYED`` — async semantics: accepted, NOT sent (the runtime stops at
    accepted, ND1 §12.2).
  - ``TIMEOUT`` — retryable ``timeout`` (accepted=False).
  - ``RETRYABLE`` — retryable ``transient_dependency`` (provider 5xx /
    temporary unavailable).
  - ``PERMANENT`` — permanent ``permanent_dependency_rejection`` (4xx
    semantic rejection).
  - ``ACCEPTED_THEN_CRASH`` — records the durable accept (key → message id,
    ``sent_count`` increments) and then raises ``StubProviderSimulatedCrash``,
    simulating the worker dying AFTER the provider accepted but BEFORE the
    ack. The executor maps this to an unknown-outcome retryable; the retry
    reuses the SAME idempotency key and the simulated provider dedupes (no
    duplicate send).
- ``unsupported_channels`` — sending to one raises ``StubUnsupportedChannel``
  so tests can prove the runtime fails ``unsupported_channel`` BEFORE the
  provider is invoked (or the registry simply has no entry for the channel).

This adapter DOES raise (unlike the frozen contract, which says adapters
translate errors into ``ProviderResult``): the two exceptions above are
deliberate TEST SIMULATIONS of events that happen outside the adapter's
control (process crash / misconfiguration), clearly named and documented —
they are not provider error types leaking out.
"""

from __future__ import annotations

import logging
from enum import StrEnum
from typing import Any
from uuid import uuid4

from backend.services.automation.notification_provider import (
    DeliveryContext,
    NotificationProvider,
    ProviderMessage,
    ProviderResult,
)
from backend.services.automation.notification_delivery_service import (
    DeliveryFailureClassification,
)

logger = logging.getLogger("automation.notification_providers")


class StubProviderBehavior(StrEnum):
    """Deterministic fake behaviors of ``StubNotificationProvider``."""

    SUCCESS = "success"
    DELAYED = "delayed"  # async semantics: accepted, not sent
    TIMEOUT = "timeout"
    RETRYABLE = "retryable"  # provider 5xx / temporary unavailable
    PERMANENT = "permanent"  # 4xx semantic rejection
    ACCEPTED_THEN_CRASH = "accepted_then_crash"  # accept, then simulated crash


class StubProviderSimulatedCrash(Exception):
    """Test simulation: the worker died AFTER the provider durably accepted.

    NOT a provider error — a deliberate simulation of a process crash
    between accept and ack (the accepted-then-crash uncertainty window,
    ND3 service §5). The executor maps it to an unknown-outcome retryable;
    the retry reuses the same idempotency key.
    """


class StubUnsupportedChannel(Exception):
    """Test simulation: the provider cannot handle the requested channel.

    Lets tests prove the runtime checks channel support (registry) BEFORE
    invoking the provider — a provider that cannot serve the channel must
    never be called.
    """


class StubNotificationProvider:
    """NON-PRODUCTION deterministic test/dev provider stub (gate G6/G7 OPEN).

    Never configure in production. See the module docstring for behaviors
    and the idempotency simulation. ``sent_count`` / ``calls`` /
    ``seen_keys`` are test observability — no provider in production would
    expose these.
    """

    def __init__(
        self,
        *,
        behavior: StubProviderBehavior | str = StubProviderBehavior.SUCCESS,
        provider_type: str = "stub",
        supported_channels: tuple[str, ...] = ("email", "sms"),
        fail_on_destination: str | None = None,
    ) -> None:
        self._behavior = StubProviderBehavior(behavior)
        self._provider_type = provider_type
        self._supported_channels = frozenset(supported_channels)
        #: Destination that triggers the PERMANENT behavior (simulates a
        #: provider-side semantic rejection of one specific address).
        self._fail_on_destination = fail_on_destination
        #: provider-side idempotency ledger: key → provider_message_id.
        self.seen_keys: dict[str, str] = {}
        #: Number of messages ACTUALLY sent (deduped repeats do NOT count).
        self.sent_count: int = 0
        #: Every invocation (message, context) — test observability.
        self.calls: list[tuple[ProviderMessage, DeliveryContext]] = []

    @property
    def provider_type(self) -> str:
        return self._provider_type

    @property
    def behavior(self) -> StubProviderBehavior:
        return self._behavior

    # ------------------------------------------------------------------ #
    # port                                                               #
    # ------------------------------------------------------------------ #

    async def send(
        self, message: ProviderMessage, context: DeliveryContext
    ) -> ProviderResult:
        self.calls.append((message, context))
        if message.channel not in self._supported_channels:
            # Never called in a correctly wired runtime (registry check
            # happens first); a direct call is a wiring bug → loud failure.
            raise StubUnsupportedChannel(
                f"stub provider does not support channel {message.channel!r}"
            )

        key = message.provider_idempotency_key
        if key in self.seen_keys:
            # Provider-side dedup: the key was durably accepted before —
            # return the ORIGINAL message id WITHOUT a new send.
            logger.info(
                "stub_provider_dedup key_seen=yes notification_id=%s attempt=%s",
                message.notification_id,
                context.attempt_number,
            )
            return ProviderResult(
                accepted=True,
                sent=True,
                provider_message_id=self.seen_keys[key],
            )

        message_id = str(uuid4())
        self.seen_keys[key] = message_id

        if self._fail_on_destination is not None and (
            message.destination == self._fail_on_destination
        ):
            # Provider-side permanent rejection of a specific address.
            return ProviderResult(
                permanent_failure=True,
                failure_classification=DeliveryFailureClassification.PERMANENT_DEPENDENCY_REJECTION.value,
                error_code="4xx",
                error_summary="stub: address rejected by provider policy",
            )

        if self._behavior is StubProviderBehavior.ACCEPTED_THEN_CRASH:
            # Durable accept recorded (message id assigned, send counted),
            # then the worker "crashes" before the ack can happen.
            self.sent_count += 1
            raise StubProviderSimulatedCrash(
                "stub: accepted then simulated worker crash"
            )

        if self._behavior is StubProviderBehavior.TIMEOUT:
            return ProviderResult(
                retryable_failure=True,
                failure_classification=DeliveryFailureClassification.TIMEOUT.value,
                error_code="timeout",
                error_summary="stub: simulated provider timeout",
            )

        if self._behavior is StubProviderBehavior.RETRYABLE:
            return ProviderResult(
                retryable_failure=True,
                failure_classification=DeliveryFailureClassification.TRANSIENT_DEPENDENCY.value,
                error_code="5xx",
                error_summary="stub: simulated provider 5xx",
            )

        if self._behavior is StubProviderBehavior.PERMANENT:
            return ProviderResult(
                permanent_failure=True,
                failure_classification=DeliveryFailureClassification.PERMANENT_DEPENDENCY_REJECTION.value,
                error_code="4xx",
                error_summary="stub: simulated provider 4xx rejection",
            )

        if self._behavior is StubProviderBehavior.DELAYED:
            # Async semantics: durably accepted, NOT yet sent (the runtime
            # stops at accepted — ND1 §12.2; delivered never faked).
            self.sent_count += 1
            return ProviderResult(
                accepted=True,
                sent=False,
                provider_message_id=message_id,
            )

        # SUCCESS (default): sync accept+send (SMTP-250 semantics).
        self.sent_count += 1
        return ProviderResult(
            accepted=True,
            sent=True,
            provider_message_id=message_id,
        )

    # ------------------------------------------------------------------ #
    # test helpers                                                       #
    # ------------------------------------------------------------------ #

    def keys_seen(self) -> list[str]:
        return list(self.seen_keys)

    def destinations(self) -> list[str]:
        """Every destination the stub was asked to send to (privacy: the
        stub only records what it is GIVEN — the runtime never fabricates)."""
        return [m.destination for m, _ in self.calls]


def make_stub_registry(
    provider: StubNotificationProvider | None = None,
    *,
    channels: tuple[str, ...] = ("email", "sms"),
) -> Any:
    """Build a ``ChannelProviderRegistry`` wired to one stub across channels."""
    from backend.services.automation.notification_provider import (
        ChannelProviderRegistry,
    )

    stub = provider or StubNotificationProvider()
    registry = ChannelProviderRegistry()
    for channel in channels:
        registry.register(channel, stub)
    return registry
