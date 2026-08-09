"""B5 GAP3a — production SMTP notification provider adapter.

The first PRODUCTION ``NotificationProvider`` for the B5 delivery runtime.
ND1 §6 audited the repository as having ZERO production providers (grep
``smtp/send_email/smtplib`` → 0 hits, 0 SMTP creds in config); the only other
adapter is the explicitly NON-PRODUCTION ``StubNotificationProvider`` in
``notification_providers.py``. The production delivery gate G6/G7 stays open
until composition (GAP3b) wires this provider by configuration — this module
provides the adapter + a ``build_smtp_provider_from_settings`` helper for that
composition, and the ``is_production_ready`` capability marker that
distinguishes it from the stub WITHOUT class-name checks.

Scope (GAP3a): the adapter itself — config model + validation, TLS policy,
secret handling, connection lifecycle, recipient/envelope hygiene, SMTP error
classification, deterministic Message-ID and the production-ready marker.
Composition / health / metrics are GAP3b and stay out of this module.

Frozen-contract invariants (notification_provider.py):

- **ProviderResult is the ONLY boundary**: every SMTP error is translated into
  a ``ProviderResult`` (retryable/permanent + classification); ``send`` never
  raises provider-specific types. The only exception in this module is
  ``SMTPProviderConfigError``, raised at CONSTRUCTION time (startup/readiness
  error), never during a delivery attempt.
- **Channel allowlist**: this adapter serves ``email`` ONLY. Any other channel
  is an explicit permanent ``unsupported_channel`` reject (never a silent drop).
- **Privacy**: the recipient address and body travel ONLY inside
  ``ProviderMessage``; error fields are sanitized fixed strings (no addresses,
  no content, no credentials). ``password`` is excluded from ``__repr__`` and
  ``log_safe()``; no SMTP URL is ever built or logged (health/metrics never see
  host credentials).
- **accepted+sent semantics**: an SMTP 250 acceptance is a synchronous
  accept+send (the stub's "SMTP-250 semantics") → ``accepted=True, sent=True``.
  ``delivered`` is NEVER set: SMTP acceptance does not prove final recipient
  delivery (no DSN/receipt in v1), ND1 §12.2.
- **Idempotency / uncertainty**: the deterministic provider idempotency key
  (``notification:{notification_id}``) is reused across retries; the RFC
  Message-ID is derived from the SAME notification id
  (``notification-{notification_id}@{domain}``) — same retry → same Message-ID,
  different notification → different. Residual uncertainty window (documented,
  ND3 service §5): provider accepted → worker crash → ack not committed → the
  retry may deliver a duplicate; SMTP has no provider-side idempotency keys, so
  the honest guarantee is at-least-once. Exactly-once is never claimed.
- **TLS policy**: STARTTLS or implicit TLS, BOTH with certificate verification
  (``ssl.create_default_context()`` → ``CERT_REQUIRED`` + hostname check).
  Plaintext mode exists ONLY for dev/test and requires the explicit
  ``allow_insecure_dev_only=True`` override; without it the configuration is
  REJECTED at construction. Global certificate verification is never disabled.
- **Connection lifecycle (option A)**: ONE connection per delivery attempt,
  opened inside ``send`` and closed in ``finally`` — no pool, no connection
  held across attempts, no connection inside any DB transaction (the runtime
  calls ``send`` outside transactions). Every SMTP operation is bounded by
  socket timeouts; an overall wall-clock guard bounds the whole attempt.
- **Recipient/envelope**: the recipient comes from the Notification runtime
  (contact boundary); the provider validates approved email form, non-emptiness
  and header-injection safety, normalizes the subject and never queries
  Organization Membership / Automation data.

Pre-flight audit (GAP3a §1) — existing mail stack: NONE. ``grep
smtp/send_email/smtplib/MIMEText`` over project code → 0 hits (only docstring
references); ``backend/config.py`` has no SMTP settings; ``.env`` has no SMTP
keys; no email template rendering exists (``template_registry.py`` is a
Protocol + empty registry); no legacy mail sender; no test SMTP fixtures.
Decision: there is no valid existing stack to wrap → this module is the FIRST
production mail stack, not a competing second one.
"""

from __future__ import annotations

import asyncio
import logging
import re
import smtplib
import socket
import ssl
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import formataddr
from enum import StrEnum
from typing import Any, Callable
from uuid import UUID

from backend.services.automation.notification_delivery_service import (
    DeliveryFailureClassification,
)
from backend.services.automation.notification_provider import (
    CHANNEL_EMAIL,
    DeliveryContext,
    NotificationProvider,
    ProviderMessage,
    ProviderResult,
)

logger = logging.getLogger("automation.smtp_notification_provider")

#: Stable provider type identifier persisted on the attempt row
#: (``notification_delivery_attempts.provider_type``).
PROVIDER_TYPE = "smtp"

#: Local part prefix of the deterministic RFC Message-ID.
_MESSAGE_ID_PREFIX = "notification"

#: Approved email form (defense-in-depth — the runtime resolves addresses via
#: the contact boundary; the provider only re-checks the envelope).
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+$")

#: RFC 5322 domain (dot-atom; single labels like ``localhost`` allowed).
_DOMAIN_RE = re.compile(
    r"^(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$"
)

__all__ = [
    "PROVIDER_TYPE",
    "SMTPTLSMode",
    "SMTPProviderConfig",
    "SMTPProviderConfigError",
    "SMTPNotificationProvider",
    "build_smtp_provider_from_settings",
    "build_message_id",
    "validate_smtp_recipient",
    "normalize_email_subject",
    "classify_smtp_status",
    "classify_smtp_exception",
]


# --------------------------------------------------------------------------- #
# TLS mode vocabulary                                                          #
# --------------------------------------------------------------------------- #


class SMTPTLSMode(StrEnum):
    """Transport security mode for the SMTP connection (GAP3a §4)."""

    #: Upgrade the plain connection with STARTTLS (certificate verification ON).
    STARTTLS = "starttls"
    #: Implicit TLS from the first byte (SMTPS, port 465 typically).
    IMPLICIT_TLS = "implicit_tls"
    #: Plaintext SMTP — DEV/TEST ONLY, requires ``allow_insecure_dev_only``.
    INSECURE_EXPLICIT_DEV_ONLY = "insecure_explicit_dev_only"


# --------------------------------------------------------------------------- #
# Configuration model + validation                                             #
# --------------------------------------------------------------------------- #


class SMTPProviderConfigError(ValueError):
    """Invalid SMTP provider configuration (startup/readiness error).

    Raised at CONSTRUCTION time only — never during a delivery attempt. The
    delivery runtime treats an unconstructable provider as a blocked gate
    (GAP-1 policy), never as a per-message failure.
    """

    def __init__(self, errors: list[str]) -> None:
        self.errors: list[str] = list(errors)
        super().__init__("; ".join(errors) or "invalid SMTP provider configuration")


@dataclass(frozen=True, slots=True)
class SMTPProviderConfig:
    """SMTP provider configuration (secrets via Settings/env — GAP3a §2/§3).

    ``password`` is a SECRET: it is excluded from ``__repr__`` (``repr=False``)
    and from ``log_safe()``; it is never logged and never rendered into an SMTP
    URL. All values are validated by ``validation_errors()`` /
    ``raise_if_invalid()`` (GAP3a §12).
    """

    host: str
    port: int = 587
    from_address: str = ""
    tls_mode: SMTPTLSMode | str = SMTPTLSMode.STARTTLS
    username: str | None = None
    password: str | None = field(default=None, repr=False)
    from_display_name: str | None = None
    connection_timeout_seconds: float = 10.0
    send_timeout_seconds: float = 30.0
    ehlo_hostname: str | None = None
    message_id_domain: str | None = None
    #: Explicit dev/test override for plaintext SMTP. NEVER True in production.
    allow_insecure_dev_only: bool = False

    # -- validation -------------------------------------------------- #

    def validation_errors(self) -> list[str]:
        """Every configuration problem, as stable human-readable strings.

        Empty list = valid configuration. Centralized here (GAP3a §12) so the
        provider constructor, ``is_production_ready`` and composition share ONE
        validation path.
        """
        errors: list[str] = []
        if not self.host or not self.host.strip():
            errors.append("SMTP host is required")
        if not (1 <= self.port <= 65535):
            errors.append(f"SMTP port {self.port} is outside 1-65535")
        if not self.from_address or not _EMAIL_RE.match(self.from_address.strip()):
            errors.append("SMTP from_address must be a valid email address")
        if self.from_display_name and (
            "\r" in self.from_display_name or "\n" in self.from_display_name
        ):
            errors.append("SMTP from_display_name must not contain header injection characters")
        try:
            tls_mode = SMTPTLSMode(self.tls_mode)
        except ValueError:
            errors.append(
                f"invalid SMTP tls_mode {self.tls_mode!r} "
                "(starttls | implicit_tls | insecure_explicit_dev_only)"
            )
            tls_mode = None
        if tls_mode is SMTPTLSMode.INSECURE_EXPLICIT_DEV_ONLY and not self.allow_insecure_dev_only:
            errors.append(
                "insecure SMTP (plaintext) requires explicit "
                "allow_insecure_dev_only=True (dev/test only)"
            )
        if (self.username is None) != (self.password is None):
            errors.append("SMTP username and password must be set together (both or neither)")
        if self.connection_timeout_seconds <= 0:
            errors.append("SMTP connection_timeout_seconds must be positive")
        if self.send_timeout_seconds <= 0:
            errors.append("SMTP send_timeout_seconds must be positive")
        if not _DOMAIN_RE.match(self.effective_message_id_domain):
            errors.append(
                f"SMTP message_id_domain {self.effective_message_id_domain!r} "
                "is not a valid RFC domain"
            )
        return errors

    def raise_if_invalid(self) -> None:
        """Raise ``SMTPProviderConfigError`` when the configuration is invalid."""
        errors = self.validation_errors()
        if errors:
            raise SMTPProviderConfigError(errors)

    @property
    def effective_tls_mode(self) -> SMTPTLSMode:
        return SMTPTLSMode(self.tls_mode)

    @property
    def effective_message_id_domain(self) -> str:
        """Message-ID domain: explicit config, else the host when it is a valid
        RFC domain (and not a purely numeric IP literal), else ``localhost`` —
        an IP host like ``127.0.0.1`` is not a meaningful Message-ID domain and
        silently falls back."""
        if self.message_id_domain:
            return self.message_id_domain.strip().lower()
        host = self.host.strip().lower()
        if _DOMAIN_RE.match(host) and re.search(r"[A-Za-z]", host):
            return host
        return "localhost"

    @property
    def is_production_ready(self) -> bool:
        """True only when the config is valid AND transport is secure.

        Plaintext mode is never production-ready even with the dev/test
        override (GAP3a §11).
        """
        if self.validation_errors():
            return False
        return self.effective_tls_mode is not SMTPTLSMode.INSECURE_EXPLICIT_DEV_ONLY

    # -- secrets-safe exposure --------------------------------------- #

    def log_safe(self) -> dict[str, Any]:
        """Configuration for logs/health/metrics: NO password, NO username
        value, NO SMTP URL — booleans only for auth presence (GAP3a §3)."""
        return {
            "host": self.host,
            "port": self.port,
            "tls_mode": str(self.tls_mode),
            "from_address": self.from_address,
            "auth_configured": self.username is not None and self.password is not None,
            "connection_timeout_seconds": self.connection_timeout_seconds,
            "send_timeout_seconds": self.send_timeout_seconds,
            "message_id_domain": self.effective_message_id_domain,
            "production_ready": self.is_production_ready,
        }

    # -- canonical Settings/env source (GAP3a §3) --------------------- #

    @classmethod
    def from_settings(cls, settings: Any) -> "SMTPProviderConfig":
        """Build from a Settings-like object (duck-typed, no env reads here).

        Reads the canonical ``SMTP_*`` env conventions of ``backend.config``.
        Empty ``SMTP_PASSWORD``/``SMTP_USERNAME`` collapse to ``None`` (the
        both-or-neither rule is enforced by validation).
        """
        return cls(
            host=(getattr(settings, "SMTP_HOST", "") or "").strip(),
            port=int(getattr(settings, "SMTP_PORT", 587) or 587),
            username=(getattr(settings, "SMTP_USERNAME", "") or "").strip() or None,
            password=getattr(settings, "SMTP_PASSWORD", "") or None,
            from_address=(getattr(settings, "SMTP_FROM_ADDRESS", "") or "").strip(),
            from_display_name=(
                getattr(settings, "SMTP_FROM_DISPLAY_NAME", "") or ""
            ).strip() or None,
            tls_mode=getattr(settings, "SMTP_TLS_MODE", SMTPTLSMode.STARTTLS.value),
            connection_timeout_seconds=float(
                getattr(settings, "SMTP_CONNECTION_TIMEOUT_SECONDS", 10.0) or 10.0
            ),
            send_timeout_seconds=float(
                getattr(settings, "SMTP_SEND_TIMEOUT_SECONDS", 30.0) or 30.0
            ),
            ehlo_hostname=(getattr(settings, "SMTP_EHLO_HOSTNAME", "") or "").strip() or None,
            message_id_domain=(
                getattr(settings, "SMTP_MESSAGE_ID_DOMAIN", "") or ""
            ).strip() or None,
            allow_insecure_dev_only=bool(
                getattr(settings, "SMTP_ALLOW_INSECURE_DEV_ONLY", False)
            ),
        )


# --------------------------------------------------------------------------- #
# Deterministic Message-ID (GAP3a §10)                                         #
# --------------------------------------------------------------------------- #


def build_message_id(notification_id: UUID, domain: str) -> str:
    """Deterministic RFC Message-ID for a notification.

    ``notification-{notification_id}@{domain}`` — a retry of the SAME
    notification (same id) produces the SAME Message-ID (dedup-friendly at the
    mailbox level); a different notification produces a different one. The
    domain is validated at config time (``effective_message_id_domain``).
    """
    return f"{_MESSAGE_ID_PREFIX}-{notification_id}@{domain}"


# --------------------------------------------------------------------------- #
# Recipient / envelope hygiene (GAP3a §6)                                      #
# --------------------------------------------------------------------------- #


def validate_smtp_recipient(destination: str) -> str | None:
    """None when the address is acceptable, else a fixed (safe) error summary.

    Defense-in-depth over the runtime-resolved destination: non-empty,
    header-injection safe (no CR/LF), approved email form.
    """
    addr = (destination or "").strip()
    if not addr:
        return "empty recipient address"
    if "\r" in addr or "\n" in addr:
        return "recipient contains header injection characters"
    if not _EMAIL_RE.match(addr):
        return "malformed recipient email address"
    return None


def normalize_email_subject(subject: str | None) -> str:
    """Normalize a rendered subject for the envelope: None → empty, CR/LF
    replaced so header injection through the Subject header is impossible."""
    if subject is None:
        return ""
    return str(subject).replace("\r", " ").replace("\n", " ")


# --------------------------------------------------------------------------- #
# Error classification (centralized — GAP3a §9)                                #
# --------------------------------------------------------------------------- #


def classify_smtp_status(code: int) -> tuple[bool, str, str]:
    """Map an SMTP reply code to ``(retryable, classification, error_code)``.

    Policy (GAP3a §9): 2xx = accepted (caller); 4xx = retryable transient
    (including the temporary-mailbox codes 450/451/452 and the rate-limit 429);
    5xx = permanent. Recipient-level 550/551/553 classify as permanent
    ``invalid_destination`` (malformed/unavailable mailbox — retry cannot fix
    it); other 5xx are ``permanent_dependency_rejection`` (server policy/config).
    """
    if code == 421:
        # Service not available / shutting down — transient, retryable.
        return True, DeliveryFailureClassification.TRANSIENT_DEPENDENCY.value, "service_unavailable"
    if code == 429:
        # Rate limited — retryable (backoff helps).
        return True, DeliveryFailureClassification.RATE_LIMITED.value, "rate_limited"
    if code in (450, 451, 452):
        # Temporary mailbox failure (busy / try again later / full) — retryable.
        return True, DeliveryFailureClassification.TRANSIENT_DEPENDENCY.value, "temporary_mailbox"
    if 400 <= code <= 499:
        return True, DeliveryFailureClassification.TRANSIENT_DEPENDENCY.value, "smtp_4xx"
    if code in (550, 551, 553):
        # Mailbox unavailable / no such user — permanent recipient problem.
        return False, DeliveryFailureClassification.INVALID_DESTINATION.value, "recipient_rejected"
    if 500 <= code <= 599:
        return False, DeliveryFailureClassification.PERMANENT_DEPENDENCY_REJECTION.value, "smtp_5xx"
    return False, DeliveryFailureClassification.PERMANENT_DEPENDENCY_REJECTION.value, "unexpected_smtp_status"


def classify_smtp_exception(exc: BaseException) -> tuple[bool, str, str, str]:
    """Translate an SMTP-layer exception into ``(retryable, classification,
    error_code, sanitized_summary)``.

    Config failures (auth rejected, EHLO rejected, missing extension) are
    PERMANENT — retrying identical credentials/commands cannot fix them;
    transient network/TLS/server failures are retryable. Summaries are fixed
    strings: never the exception message, never addresses, never credentials.
    """
    if isinstance(exc, (socket.timeout, TimeoutError, asyncio.TimeoutError)):
        return (
            True,
            DeliveryFailureClassification.TIMEOUT.value,
            "timeout",
            "smtp operation timed out",
        )
    if isinstance(exc, ConnectionRefusedError):
        return (
            True,
            DeliveryFailureClassification.TRANSIENT_DEPENDENCY.value,
            "connection_refused",
            "smtp connection refused",
        )
    if isinstance(exc, socket.gaierror):
        return (
            True,
            DeliveryFailureClassification.TRANSIENT_DEPENDENCY.value,
            "dns_resolution_failed",
            "smtp hostname resolution failed",
        )
    if isinstance(exc, ssl.SSLError):
        # Transient TLS failure (handshake/negotiation) — retryable (GAP3a §9).
        return (
            True,
            DeliveryFailureClassification.TRANSIENT_DEPENDENCY.value,
            "tls_error",
            "smtp tls handshake failed",
        )
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        # Auth/config failure — permanent: retrying the same credentials
        # cannot fix it (GAP3a §9: never retry invalid credentials forever).
        return (
            False,
            DeliveryFailureClassification.PERMANENT_DEPENDENCY_REJECTION.value,
            "auth_failed",
            "smtp authentication rejected (config)",
        )
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        code = _first_smtp_code(exc)
        retryable, classification, code_name = classify_smtp_status(code)
        return retryable, classification, code_name, "smtp recipient refused"
    if isinstance(exc, smtplib.SMTPSenderRefused):
        retryable, classification, code_name = classify_smtp_status(int(exc.smtp_code))
        return retryable, classification, code_name, "smtp sender refused"
    if isinstance(exc, smtplib.SMTPDataError):
        retryable, classification, code_name = classify_smtp_status(int(exc.smtp_code))
        return retryable, classification, code_name, "smtp data rejected"
    if isinstance(exc, smtplib.SMTPHeloError):
        # Server rejected our EHLO — server-side policy/config, permanent.
        # NOTE: SMTPHeloError subclasses SMTPResponseException — checked first.
        return (
            False,
            DeliveryFailureClassification.PERMANENT_DEPENDENCY_REJECTION.value,
            "helo_rejected",
            "smtp ehlo rejected (config)",
        )
    if isinstance(exc, smtplib.SMTPResponseException):
        code = exc.smtp_code
        retryable, classification, code_name = classify_smtp_status(int(code))
        return retryable, classification, code_name, "smtp error response"
    if isinstance(exc, (smtplib.SMTPServerDisconnected, smtplib.SMTPConnectError)):
        return (
            True,
            DeliveryFailureClassification.TRANSIENT_DEPENDENCY.value,
            "server_unreachable",
            "smtp server unreachable or disconnected",
        )
    if isinstance(exc, smtplib.SMTPNotSupportedError):
        # Missing required extension (e.g. AUTH) — config, permanent.
        return (
            False,
            DeliveryFailureClassification.PERMANENT_DEPENDENCY_REJECTION.value,
            "not_supported",
            "smtp server does not support required extension",
        )
    if isinstance(exc, OSError):
        return (
            True,
            DeliveryFailureClassification.TRANSIENT_DEPENDENCY.value,
            "network_error",
            "smtp network error",
        )
    # Unknown exception — retryable fallback (never poison on the unexpected;
    # the executor's own catch maps escapes the same way).
    return (
        True,
        DeliveryFailureClassification.TRANSIENT_DEPENDENCY.value,
        "unexpected",
        "unexpected smtp error",
    )


def _first_smtp_code(exc: smtplib.SMTPRecipientsRefused) -> int:
    """First SMTP code from a ``SMTPRecipientsRefused.recipients`` dict."""
    for _addr, code_message in exc.recipients.items():
        if isinstance(code_message, tuple) and code_message:
            try:
                return int(code_message[0])
            except (TypeError, ValueError):
                return 550
    return 550


def _first_refused_code(refused: dict[str, Any]) -> int:
    """First SMTP code from a ``sendmail`` refusal dict (no exception path)."""
    for _addr, code_message in refused.items():
        if isinstance(code_message, tuple) and code_message:
            try:
                return int(code_message[0])
            except (TypeError, ValueError):
                return 550
    return 550


# --------------------------------------------------------------------------- #
# The adapter                                                                  #
# --------------------------------------------------------------------------- #


def _set_socket_timeout(client: Any, timeout_seconds: float) -> None:
    """Apply the send-timeout to the client socket (idempotent, fake-safe)."""
    sock = getattr(client, "sock", None)
    if sock is not None:
        try:
            sock.settimeout(timeout_seconds)
        except OSError:  # pragma: no cover — socket already closed
            pass


class SMTPNotificationProvider:
    """Production SMTP email adapter for the frozen ``NotificationProvider``.

    One connection per delivery attempt (option A — the simplest reliable
    lifecycle, GAP3a §5); the connection is opened inside ``send`` and closed
    in ``finally`` even on failure, so the next retry reconnects fresh.
    ``is_production_ready`` distinguishes this production-capable adapter from
    the NON-PRODUCTION stub by capability (config valid + TLS secure + sender
    and credentials sufficient), never by class-name checks (GAP3a §11).
    """

    provider_type: str = PROVIDER_TYPE

    def __init__(
        self,
        config: SMTPProviderConfig,
        *,
        smtp_client_factory: Callable[[], Any] | None = None,
    ) -> None:
        # Fail fast at construction: invalid config is a startup/readiness
        # error (GAP-1 policy), NOT a per-message failure (GAP3a §12).
        config.raise_if_invalid()
        self._config = config
        #: Protocol-boundary injection for tests (mock boundary) — the default
        #: factory builds real smtplib clients.
        self._client_factory = smtp_client_factory

    # -- capability marker (GAP3a §11) ------------------------------- #

    @property
    def is_production_ready(self) -> bool:
        """True when config is valid + TLS secure + sender/credentials set."""
        return self._config.is_production_ready

    @property
    def config_errors(self) -> tuple[str, ...]:
        """Every config problem (empty when valid) — for startup reporting."""
        return tuple(self._config.validation_errors())

    @property
    def config(self) -> SMTPProviderConfig:
        return self._config

    def health_metadata(self) -> dict[str, Any]:
        """Bounded, secret-free provider metadata for the health view (GAP3b).

        The ONLY provider dimensions the health contract exposes: provider
        type, production-readiness and the TLS mode. NEVER host, username,
        password, from_address or any raw SMTP error text (I28 — the health
        view must not carry credentials or recipient data). Duck-typed so
        the ND5 health builder can read it without a class-name check; a
        provider without this method (e.g. the NON-PRODUCTION stub) falls
        back to ``provider_type`` + ``is_production_ready`` only.
        """
        return {
            "provider_type": self.provider_type,
            "production_ready": self.is_production_ready,
            "tls_mode": self._config.effective_tls_mode.value,
        }

    # -- port -------------------------------------------------------- #

    async def send(
        self, message: ProviderMessage, context: DeliveryContext
    ) -> ProviderResult:
        """Send one delivery attempt; returns the single outcome boundary."""
        # Channel allowlist — ONLY email; explicit permanent reject otherwise
        # (the runtime's registry normally prevents this, but a direct call
        # must never silently drop, GAP3a §2).
        if message.channel != CHANNEL_EMAIL:
            return ProviderResult(
                permanent_failure=True,
                failure_classification=DeliveryFailureClassification.UNSUPPORTED_CHANNEL.value,
                error_code="unsupported_channel",
                error_summary="smtp provider serves the email channel only",
            )

        # Recipient/envelope hygiene (GAP3a §6): non-empty, no header
        # injection, approved email form.
        recipient_error = validate_smtp_recipient(message.destination)
        if recipient_error is not None:
            return ProviderResult(
                permanent_failure=True,
                failure_classification=DeliveryFailureClassification.INVALID_DESTINATION.value,
                error_code="invalid_recipient",
                error_summary=recipient_error,
            )

        subject = normalize_email_subject(message.subject)
        email_message = self._build_email_message(message, subject)
        payload = email_message.as_string()

        # Bound the whole provider call (GAP3a §5): connect + a few SMTP ops.
        overall_timeout = (
            self._config.connection_timeout_seconds + 4 * self._config.send_timeout_seconds
        )
        logger.debug(
            "smtp_provider_send notification_id=%s attempt=%s",
            message.notification_id,
            context.attempt_number,
        )
        try:
            refused = await asyncio.wait_for(
                asyncio.to_thread(self._send_sync, message.destination, payload),
                timeout=overall_timeout,
            )
        except Exception as exc:  # noqa: BLE001 — translated, never raised
            retryable, classification, code, summary = classify_smtp_exception(exc)
            logger.debug(
                "smtp_provider_failure notification_id=%s attempt=%s error_code=%s",
                message.notification_id,
                context.attempt_number,
                code,
            )
            return ProviderResult(
                retryable_failure=retryable,
                permanent_failure=not retryable,
                failure_classification=classification,
                error_code=code,
                error_summary=summary,
            )

        if refused:
            # sendmail returned a refusal dict without raising (late RCPT
            # refusal) — classify by the first refused code.
            code = _first_refused_code(refused)
            retryable, classification, code_name = classify_smtp_status(code)
            return ProviderResult(
                retryable_failure=retryable,
                permanent_failure=not retryable,
                failure_classification=classification,
                error_code=code_name,
                error_summary="smtp recipient refused",
            )

        # SMTP 250 accept = synchronous accept+send. delivered is NEVER set:
        # acceptance does not prove final recipient delivery (ND1 §12.2). The
        # provider_message_id is the deterministic Message-ID — stable and
        # meaningful (same retry → same id), GAP3a §8/§10.
        message_id = build_message_id(
            message.notification_id, self._config.effective_message_id_domain
        )
        logger.debug(
            "smtp_provider_accepted notification_id=%s attempt=%s",
            message.notification_id,
            context.attempt_number,
        )
        return ProviderResult(
            accepted=True,
            sent=True,
            delivered=False,
            provider_message_id=message_id,
        )

    # -- sandbox validation (GAP3c — admin tooling, NO mail sent) ---- #

    async def probe_connection(self) -> dict[str, Any]:
        """Connect + EHLO + STARTTLS + AUTH probe — NO message is sent.

        Admin/sandbox validation (GAP3c): proves the SMTP endpoint is
        reachable, the transport security (TLS policy) works and the
        configured credentials are accepted, WITHOUT sending any mail.
        Mirrors the ``send`` connection lifecycle (one connection, bounded
        by the same timeouts, closed in ``finally`` even on failure).

        The result is SANITIZED by construction: ``ok`` + ``auth_checked``
        on success; on failure only the bounded ``error_code`` /
        ``error_summary`` (fixed strings from ``classify_smtp_exception``)
        — never the exception text, never the host/username/credentials,
        never the recipient or message content.
        """

        def _probe_sync() -> dict[str, Any]:
            client = self._new_client()
            try:
                client.ehlo(self._config.ehlo_hostname or "")
                if self._config.effective_tls_mode is SMTPTLSMode.STARTTLS:
                    client.starttls(context=self._tls_context())
                    _set_socket_timeout(client, self._config.send_timeout_seconds)
                    client.ehlo(self._config.ehlo_hostname or "")
                if self._config.username is not None:
                    client.login(self._config.username, self._config.password or "")
                return {"ok": True, "auth_checked": self._config.username is not None}
            except Exception as exc:  # noqa: BLE001 — translated, never raised
                _retryable, _classification, code, summary = classify_smtp_exception(
                    exc
                )
                return {"ok": False, "error_code": code, "error_summary": summary}
            finally:
                try:
                    client.close()
                except Exception:  # noqa: BLE001 — close is best-effort
                    pass

        overall_timeout = (
            self._config.connection_timeout_seconds + 2 * self._config.send_timeout_seconds
        )
        return await asyncio.wait_for(
            asyncio.to_thread(_probe_sync), timeout=overall_timeout
        )

    # -- internals --------------------------------------------------- #

    def _build_email_message(self, message: ProviderMessage, subject: str) -> EmailMessage:
        """Plain-text email envelope; the canonical renderer owns templates
        (GAP3a §7) — the adapter only transports the rendered subject/body."""
        msg = EmailMessage()
        from_header = (
            formataddr((self._config.from_display_name, self._config.from_address))
            if self._config.from_display_name
            else self._config.from_address
        )
        msg["From"] = from_header
        msg["To"] = message.destination
        msg["Subject"] = subject
        # RFC 5322 §3.6.5: a msg-id is wrapped in angle brackets. The bare
        # identifier (without brackets) is the stable provider_message_id.
        msg["Message-ID"] = f"<{build_message_id(message.notification_id, self._config.effective_message_id_domain)}>"
        # Mailbox-level tracing without leaking the address; the id is the
        # same safe identifier the runtime already persists/logs.
        msg["X-Notification-Id"] = str(message.notification_id)
        msg.set_content(message.body or "")
        return msg

    def _send_sync(self, destination: str, payload: str) -> dict[str, Any]:
        """Blocking SMTP transaction (runs in a worker thread via to_thread).

        One connection per attempt, closed in ``finally`` even on failure —
        the next retry reconnects fresh (GAP3a §5).
        """
        client = self._new_client()
        try:
            client.ehlo(self._config.ehlo_hostname or "")
            if self._config.effective_tls_mode is SMTPTLSMode.STARTTLS:
                client.starttls(context=self._tls_context())
                _set_socket_timeout(client, self._config.send_timeout_seconds)
                client.ehlo(self._config.ehlo_hostname or "")
            if self._config.username is not None:
                client.login(self._config.username, self._config.password or "")
            refused = client.sendmail(
                self._config.from_address,
                [destination],
                payload,
            )
            return dict(refused or {})
        finally:
            try:
                client.close()
            except Exception:  # noqa: BLE001 — close is best-effort
                pass

    def _new_client(self) -> Any:
        """Build the SMTP client: implicit TLS = SMTP_SSL, otherwise SMTP
        (STARTTLS / dev-only plaintext). Certificate verification is ALWAYS on
        for the TLS modes (GAP3a §4) — the global verification is never
        disabled."""
        cfg = self._config
        if self._client_factory is not None:
            client = self._client_factory()
        elif cfg.effective_tls_mode is SMTPTLSMode.IMPLICIT_TLS:
            client = smtplib.SMTP_SSL(
                cfg.host,
                cfg.port,
                timeout=cfg.connection_timeout_seconds,
                context=self._tls_context(),
            )
        else:
            client = smtplib.SMTP(
                cfg.host,
                cfg.port,
                timeout=cfg.connection_timeout_seconds,
            )
        # Connect-phase timeout is applied by the constructor; from here on
        # every SMTP operation is bounded by the send timeout.
        _set_socket_timeout(client, cfg.send_timeout_seconds)
        return client

    @staticmethod
    def _tls_context() -> ssl.SSLContext:
        # Certificate verification ON (CERT_REQUIRED + hostname check).
        return ssl.create_default_context()


# --------------------------------------------------------------------------- #
# Composition helper (GAP3b wires this; the stub is never returned)            #
# --------------------------------------------------------------------------- #


def build_smtp_provider_from_settings(settings: Any) -> SMTPNotificationProvider | None:
    """Build the provider from a Settings-like object.

    - SMTP not configured (empty host) → ``None`` (channel stays unsupported;
      the delivery gate stays blocked — GAP-1 policy, GAP3a §12);
    - configured but INVALID → raises ``SMTPProviderConfigError`` (startup
      readiness error — never a per-message failure, never a crash of an
      unrelated API operation while delivery is disabled);
    - valid → production-capable ``SMTPNotificationProvider``.
    """
    config = SMTPProviderConfig.from_settings(settings)
    if not config.host:
        return None
    return SMTPNotificationProvider(config)
