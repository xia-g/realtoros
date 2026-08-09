"""B5 ND3 — ``NotificationProvider`` contract (frozen, nd1-delivery-audit.md §5).

The provider abstraction boundary of the Notification delivery runtime.
Contract-only in v1: there are ZERO providers in the repository (ND1 §6 —
grep ``smtp|send_email|smtplib`` → 0 hits, no SMTP creds), so this module
defines the interface + DTOs and the delivery runtime (ND2/ND3) drives ANY
provider through ``NotificationProvider``. The non-production test/dev stub
lives in ``backend/infrastructure/automation/notification_providers.py``.

Invariants (frozen — do not extend without an ADR, freeze N1–N5):

- **ProviderResult is the ONLY boundary**: provider-specific response
  objects/exceptions NEVER leave the adapter. An adapter translates its
  errors into ``retryable_failure`` / ``permanent_failure`` result flags —
  the runtime never sees a provider exception type. (The one deliberate
  exception is the clearly-marked test simulation crash in the stub —
  ``StubProviderSimulatedCrash`` — which the executor maps to an
  unknown-outcome retryable, see §5 of the service module.)
- **Idempotency**: ``provider_idempotency_key`` is deterministic —
  ``notification:{notification_id}`` (per-NOTIFICATION, stable across
  attempts). Retries of the same request reuse the SAME key, so a
  key-supporting provider dedupes the accepted-then-crash retry (crash
  after provider accept, ack lost → attempt N+1 sends the same key → the
  provider returns the original message id, no duplicate send). Deviation
  note: the ND1 audit §5 sketch showed ``{notification_id}:{attempt_number}``
  (per-attempt); the ND3 task overrides to a per-notification key because a
  per-attempt key would NOT survive an accepted-then-crash retry (attempt N+1
  would carry a fresh key → duplicate send on key-supporting providers).
  Uncertainty window (documented, ND3 service §5): when the provider does
  NOT support idempotency keys, an accepted-then-crash can deliver twice —
  the runtime cannot observe the first accept.
- **Privacy**: ``ProviderResult`` error fields are sanitized (never raw
  provider responses, never destination/content — plan §11.2, %s-only
  logging). ``ProviderMessage`` carries the resolved destination and the
  rendered body ONLY inside the message; they never appear in logs/metrics.
- ``accepted=True`` + ``sent=False`` = async semantics (provider durably
  accepted; the runtime STOPS at accepted — never fakes delivered, ND1
  §12.2). ``delivered=True`` ONLY on a sync provider confirmation.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol, runtime_checkable
from uuid import UUID

# --------------------------------------------------------------------------- #
# Channel vocabulary (ND1 §5 — v1 allowlist)                                   #
# --------------------------------------------------------------------------- #


class NotificationChannel(StrEnum):
    """Delivery channel allowlist (v1 contract; persisted strings frozen)."""

    EMAIL = "email"
    SMS = "sms"
    PUSH = "push"


#: Convenience aliases (contract strings, do not inline literals).
CHANNEL_EMAIL = NotificationChannel.EMAIL.value
CHANNEL_SMS = NotificationChannel.SMS.value
CHANNEL_PUSH = NotificationChannel.PUSH.value

#: The v1 channel allowlist. Provider availability is a SEPARATE concern
#: (a channel may be allowed by contract yet have no provider configured —
#: the runtime then fails the attempt ``unsupported_channel``, permanent).
SUPPORTED_CHANNELS_V1: frozenset[str] = frozenset(
    {CHANNEL_EMAIL, CHANNEL_SMS, CHANNEL_PUSH}
)

#: Idempotency-key prefix (per-notification stable key, see module docstring).
_IDEMPOTENCY_KEY_PREFIX = "notification"


def provider_idempotency_key(notification_id: UUID) -> str:
    """Deterministic provider-send idempotency key for a notification.

    ``notification:{notification_id}`` — stable across ALL attempts of the
    request, so retries reuse the same key (provider-side dedup where
    supported; accepted-then-crash retries do not duplicate sends). The key
    is notification-scoped, NOT org-scoped: ``notification_id`` is globally
    unique (UUID), so no org prefix is required for uniqueness.
    """
    return f"{_IDEMPOTENCY_KEY_PREFIX}:{notification_id}"


# --------------------------------------------------------------------------- #
# DTOs (frozen — ND1 §5 contract)                                              #
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class ProviderMessage:
    """What the runtime sends to a provider. Carries NO raw secrets."""

    notification_id: UUID
    channel: str  # one of the v1 allowlist ('email' | 'sms' | 'push')
    destination: str  # resolved address (email/phone) — via the contact boundary ONLY
    subject: str | None  # template output (header); None when no subject
    body: str  # rendered payload (plain request body in v1 — rendering deferred)
    provider_idempotency_key: str  # deterministic: notification:{notification_id}
    metadata: dict  # template_key, notification_type, organization_id, attempt (safe fields only)


@dataclass(frozen=True, slots=True)
class DeliveryContext:
    """Per-attempt delivery context handed alongside the message."""

    notification_id: UUID
    organization_id: UUID | None
    attempt_number: int
    correlation_id: str | None = None
    causation_id: str | None = None
    template_key: str | None = None


@dataclass(frozen=True, slots=True)
class ProviderResult:
    """Single outcome boundary — provider-specific objects never leave the adapter.

    Outcome flags are mutually exclusive by construction of the adapter:
    - ``accepted`` (durable provider accept — stop here, async semantics)
    - ``retryable_failure`` (timeout / 5xx / 429 / transient — retry policy decides)
    - ``permanent_failure`` (4xx semantic rejection / invalid payload — terminal)
    ``sent``/``delivered`` refine an accepted outcome (sync semantics).
    An accepted result with ``sent=False`` = async accept (stop at accepted,
    ND1 §12). ``delivered=True`` ONLY on a sync provider confirmation.

    Failure fields are SANITIZED (no raw responses, no destination/body —
    privacy, plan §11.2).
    """

    accepted: bool = False
    sent: bool = False
    delivered: bool = False
    retryable_failure: bool = False
    permanent_failure: bool = False
    failure_classification: str | None = None  # DeliveryFailureClassification value
    error_code: str | None = None  # sanitized
    error_summary: str | None = None  # sanitized (NOT raw responses/addresses/content)
    provider_message_id: str | None = None  # safe (idempotent key / provider id)


# --------------------------------------------------------------------------- #
# Port                                                                         #
# --------------------------------------------------------------------------- #


@runtime_checkable
class NotificationProvider(Protocol):
    """Provider adapter port (frozen, ND1 §5).

    One adapter per channel per provider. Implementations MUST:
    - translate ALL provider errors into ``ProviderResult`` flags (never
      raise provider-specific types; see the one documented exception in the
      stub);
    - return a deterministic result for the same
      ``message.provider_idempotency_key`` (provider-side dedup where the
      provider supports keys);
    - never put raw destination/body/credentials into result error fields.
    """

    #: Stable provider type identifier persisted on the attempt row
    #: (``notification_delivery_attempts.provider_type``).
    provider_type: str

    async def send(
        self, message: ProviderMessage, context: DeliveryContext
    ) -> ProviderResult:
        """Send one delivery attempt; returns the single outcome boundary."""
        ...


# --------------------------------------------------------------------------- #
# Provider registry                                                            #
# --------------------------------------------------------------------------- #


@runtime_checkable
class NotificationProviderRegistry(Protocol):
    """Channel → provider lookup for the delivery runtime.

    One channel maps to AT MOST one provider (no dual send, ND1 §10). A
    channel without a provider → the runtime fails the attempt with the
    permanent ``unsupported_channel`` classification (never a silent drop).
    """

    def provider_for(self, channel: str) -> NotificationProvider | None:
        """The provider configured for the channel, or None (unsupported)."""
        ...


class ChannelProviderRegistry:
    """Dict-backed ``NotificationProviderRegistry`` (composition-friendly)."""

    def __init__(self, providers: dict[str, NotificationProvider] | None = None) -> None:
        self._providers: dict[str, NotificationProvider] = dict(providers or {})

    def register(self, channel: str, provider: NotificationProvider) -> None:
        self._providers[channel] = provider

    def provider_for(self, channel: str) -> NotificationProvider | None:
        return self._providers.get(channel)

    @property
    def channels(self) -> tuple[str, ...]:
        return tuple(sorted(self._providers))
