"""B5 GAP3a — SMTPNotificationProvider unit tests.

Pure unit tests (NO external Internet): an in-process asyncio fake SMTP server
exercises the REAL ``smtplib`` client path (banner / EHLO / MAIL / RCPT / DATA
/ QUIT, scripted 4xx/5xx replies, silent-server timeout, dropped connection);
a fake client boundary verifies the TLS policy wiring (STARTTLS / implicit TLS
contexts, certificate verification, auth failure) without certificates.

Coverage (GAP3a §13): valid config; missing host; missing sender; invalid TLS;
insecure production rejected; success; 4xx retryable; 5xx permanent; auth
failure; timeout; unsupported channel; invalid recipient; deterministic
Message-ID; retry → same Message-ID; password never in repr/log-safe config;
``is_production_ready`` marker.
"""

from __future__ import annotations

import asyncio
import re
import smtplib
import socket
import ssl
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

import backend.infrastructure.automation.smtp_notification_provider as smtp_module
from backend.infrastructure.automation.smtp_notification_provider import (
    SMTPNotificationProvider,
    SMTPProviderConfig,
    SMTPProviderConfigError,
    SMTPTLSMode,
    build_message_id,
    build_smtp_provider_from_settings,
    classify_smtp_exception,
    classify_smtp_status,
    normalize_email_subject,
    validate_smtp_recipient,
)
from backend.services.automation.notification_delivery_service import (
    DeliveryFailureClassification,
)
from backend.services.automation.notification_provider import (
    CHANNEL_EMAIL,
    CHANNEL_PUSH,
    CHANNEL_SMS,
    DeliveryContext,
    ProviderMessage,
    provider_idempotency_key,
)

NID = uuid4()
DOMAIN = "example.test"


def make_config(**overrides) -> SMTPProviderConfig:
    params = dict(
        host="127.0.0.1",
        port=587,
        from_address="no-reply@example.test",
        tls_mode=SMTPTLSMode.STARTTLS,
        message_id_domain=DOMAIN,
        connection_timeout_seconds=2.0,
        send_timeout_seconds=1.0,
    )
    params.update(overrides)
    return SMTPProviderConfig(**params)


def make_message(**overrides) -> ProviderMessage:
    params = dict(
        notification_id=NID,
        channel=CHANNEL_EMAIL,
        destination="agent@example.test",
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
# In-process fake SMTP server (real smtplib client path, no external network)  #
# --------------------------------------------------------------------------- #


class FakeSMTPServer:
    """Minimal scriptable SMTP server over asyncio streams.

    Speaks just enough SMTP for smtplib: banner, EHLO/HELO, MAIL FROM, RCPT TO,
    DATA (dot-terminated), QUIT. Per-command reply codes are scriptable so the
    tests can exercise 4xx/5xx/timeout/disconnect paths deterministically.
    """

    def __init__(self) -> None:
        self.mail_response = 250
        self.recipient_response = 250
        self.data_initial = 354
        self.data_response = 250
        self.helo_delay = 0.0  # seconds to sleep before answering EHLO
        self.drop_after_banner = False  # answer the banner, then drop
        self.recipients: list[str] = []
        self.messages: list[str] = []
        self.connections = 0
        self._server: asyncio.AbstractServer | None = None

    @property
    def port(self) -> int:
        assert self._server is not None
        sock = self._server.sockets[0]
        return sock.getsockname()[1]

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def _handle(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        self.connections += 1
        try:
            writer.write(b"220 fake.test ESMTP\r\n")
            await writer.drain()
            while not self.drop_after_banner:
                line = await reader.readline()
                if not line:
                    break
                cmd = line.strip().decode("ascii", "replace")
                upper = cmd.upper()
                if upper.startswith("EHLO") or upper.startswith("HELO"):
                    if self.helo_delay:
                        await asyncio.sleep(self.helo_delay)
                    writer.write(b"250-fake.test\r\n250 PIPELINING\r\n")
                elif upper.startswith("MAIL FROM"):
                    if self.mail_response >= 400:
                        writer.write(f"{self.mail_response} mail rejected\r\n".encode())
                    else:
                        writer.write(b"250 mail ok\r\n")
                elif upper.startswith("RCPT TO"):
                    self.recipients.append(cmd)
                    writer.write(f"{self.recipient_response} rcpt ok\r\n".encode())
                elif upper.startswith("DATA"):
                    if self.data_initial >= 400:
                        writer.write(f"{self.data_initial} data rejected\r\n".encode())
                    else:
                        writer.write(f"{self.data_initial} go ahead\r\n".encode())
                        await writer.drain()
                        data: list[bytes] = []
                        while True:
                            data_line = await reader.readline()
                            if not data_line or data_line == b".\r\n":
                                break
                            data.append(data_line)
                        self.messages.append(b"".join(data).decode("utf-8", "replace"))
                        writer.write(f"{self.data_response} data ok\r\n".encode())
                elif upper.startswith("QUIT"):
                    writer.write(b"221 bye\r\n")
                    await writer.drain()
                    break
                else:
                    writer.write(b"500 unknown command\r\n")
                await writer.drain()
        except (ConnectionResetError, asyncio.IncompleteReadError, OSError, TimeoutError):
            pass
        finally:
            try:
                writer.close()
            except Exception:  # noqa: BLE001
                pass


@pytest.fixture
async def smtp_server():
    server = FakeSMTPServer()
    await server.start()
    try:
        yield server
    finally:
        await server.stop()


def make_dev_provider(port: int, **config_overrides) -> SMTPNotificationProvider:
    """Provider against the fake server (plaintext dev/test mode)."""
    config = make_config(
        port=port,
        tls_mode=SMTPTLSMode.INSECURE_EXPLICIT_DEV_ONLY,
        allow_insecure_dev_only=True,
        **config_overrides,
    )
    return SMTPNotificationProvider(config)


# --------------------------------------------------------------------------- #
# Fake client boundary (TLS policy / auth / close guarantees, no sockets)      #
# --------------------------------------------------------------------------- #


class FakeSMTPClient:
    """Records the SMTP client surface the adapter drives."""

    def __init__(
        self,
        *,
        login_error: Exception | None = None,
        sendmail_result: dict | None = None,
        sendmail_error: Exception | None = None,
    ) -> None:
        self.calls: list[tuple] = []
        self.starttls_context: ssl.SSLContext | None = None
        self.login_error = login_error
        self.sendmail_result = sendmail_result
        self.sendmail_error = sendmail_error

    def ehlo(self, name: str = ""):
        self.calls.append(("ehlo", name))
        return (250, b"ok")

    def starttls(self, context=None):
        self.calls.append(("starttls",))
        self.starttls_context = context
        return (220, b"ready")

    def login(self, user: str, password: str):
        self.calls.append(("login", user))
        if self.login_error is not None:
            raise self.login_error
        return (235, b"ok")

    def sendmail(self, from_addr, to_addrs, msg, mail_options=(), rcpt_options=()):
        self.calls.append(("sendmail", from_addr, list(to_addrs)))
        if self.sendmail_error is not None:
            raise self.sendmail_error
        return self.sendmail_result

    def close(self):
        self.calls.append(("close",))


# --------------------------------------------------------------------------- #
# Config validation                                                           #
# --------------------------------------------------------------------------- #


class TestSMTPProviderConfig:
    def test_valid_config_has_no_errors(self):
        assert make_config().validation_errors() == []

    def test_missing_host_rejected(self):
        errors = make_config(host="  ").validation_errors()
        assert any("host" in e.lower() for e in errors)

    def test_missing_sender_rejected(self):
        assert any("from_address" in e for e in make_config(from_address="").validation_errors())
        assert any(
            "from_address" in e
            for e in make_config(from_address="not-an-email").validation_errors()
        )

    def test_invalid_port_rejected(self):
        assert make_config(port=0).validation_errors()
        assert make_config(port=70000).validation_errors()
        assert make_config(port=587).validation_errors() == []

    def test_invalid_tls_mode_rejected(self):
        errors = make_config(tls_mode="totes-insecure").validation_errors()
        assert any("tls_mode" in e for e in errors)

    def test_insecure_production_rejected_without_override(self):
        # Plaintext without the explicit dev-only override → REJECTED.
        errors = make_config(
            tls_mode=SMTPTLSMode.INSECURE_EXPLICIT_DEV_ONLY, allow_insecure_dev_only=False
        ).validation_errors()
        assert any("insecure" in e for e in errors)

    def test_insecure_with_override_allowed_but_not_production_ready(self):
        config = make_config(
            tls_mode=SMTPTLSMode.INSECURE_EXPLICIT_DEV_ONLY, allow_insecure_dev_only=True
        )
        assert config.validation_errors() == []
        assert config.is_production_ready is False

    def test_username_password_must_be_paired(self):
        assert any(
            "together" in e for e in make_config(username="user").validation_errors()
        )
        assert any(
            "together" in e for e in make_config(password="secret").validation_errors()
        )
        assert make_config(username="user", password="secret").validation_errors() == []

    def test_non_positive_timeouts_rejected(self):
        assert make_config(connection_timeout_seconds=0).validation_errors()
        assert make_config(connection_timeout_seconds=-1).validation_errors()
        assert make_config(send_timeout_seconds=0).validation_errors()

    def test_invalid_message_id_domain_rejected(self):
        assert make_config(message_id_domain="not a domain!").validation_errors()
        assert make_config(message_id_domain="a@b").validation_errors()

    def test_message_id_domain_defaults_from_host(self):
        assert (
            make_config(host="smtp.example.com", message_id_domain=None).effective_message_id_domain
            == "smtp.example.com"
        )

    def test_message_id_domain_falls_back_to_localhost_for_ip_host(self):
        # An IP host is not a valid Message-ID domain → documented fallback.
        assert (
            make_config(host="127.0.0.1", message_id_domain=None).effective_message_id_domain
            == "localhost"
        )

    def test_display_name_header_injection_rejected(self):
        errors = make_config(from_display_name="Bob\r\nBcc: x@y.test").validation_errors()
        assert any("display_name" in e for e in errors)

    def test_from_settings_duck_typed(self):
        settings = SimpleNamespace(
            SMTP_HOST="smtp.example.com",
            SMTP_PORT=465,
            SMTP_USERNAME="robot",
            SMTP_PASSWORD="s3cret",
            SMTP_FROM_ADDRESS="no-reply@example.com",
            SMTP_FROM_DISPLAY_NAME="Real Estate OS",
            SMTP_TLS_MODE="implicit_tls",
            SMTP_CONNECTION_TIMEOUT_SECONDS=5,
            SMTP_SEND_TIMEOUT_SECONDS=20,
            SMTP_EHLO_HOSTNAME="worker-1",
            SMTP_MESSAGE_ID_DOMAIN="mail.example.com",
            SMTP_ALLOW_INSECURE_DEV_ONLY=False,
        )
        config = SMTPProviderConfig.from_settings(settings)
        assert config.host == "smtp.example.com"
        assert config.port == 465
        assert config.username == "robot"
        assert config.password == "s3cret"
        assert config.effective_tls_mode is SMTPTLSMode.IMPLICIT_TLS
        assert config.effective_message_id_domain == "mail.example.com"
        assert config.validation_errors() == []

    def test_from_settings_empty_defaults_collapse_to_none(self):
        config = SMTPProviderConfig.from_settings(SimpleNamespace())
        assert config.host == ""
        assert config.username is None
        assert config.password is None
        assert config.effective_tls_mode is SMTPTLSMode.STARTTLS

    def test_provider_construction_raises_on_invalid_config(self):
        with pytest.raises(SMTPProviderConfigError):
            SMTPNotificationProvider(make_config(host=""))
        with pytest.raises(SMTPProviderConfigError):
            SMTPNotificationProvider(
                make_config(
                    tls_mode=SMTPTLSMode.INSECURE_EXPLICIT_DEV_ONLY,
                    allow_insecure_dev_only=False,
                )
            )
        # The error carries the stable error strings.
        with pytest.raises(SMTPProviderConfigError) as excinfo:
            SMTPNotificationProvider(make_config(host="", from_address=""))
        assert excinfo.value.errors

    def test_production_ready_marker(self):
        assert make_config().is_production_ready is True
        provider = SMTPNotificationProvider(make_config())
        assert provider.is_production_ready is True
        assert provider.config_errors == ()
        # Not configured / invalid → not production ready, no raise.
        assert make_config(host="").is_production_ready is False
        assert make_config(from_address="").is_production_ready is False

    def test_settings_class_exposes_smtp_fields(self):
        from backend.config import Settings

        # pydantic v2 exposes declared fields via model_fields (class-level
        # hasattr is False by design).
        assert "SMTP_HOST" in Settings.model_fields
        assert "SMTP_PASSWORD" in Settings.model_fields
        assert "SMTP_TLS_MODE" in Settings.model_fields
        assert "SMTP_ALLOW_INSECURE_DEV_ONLY" in Settings.model_fields

    def test_build_from_settings_not_configured_returns_none(self):
        assert build_smtp_provider_from_settings(SimpleNamespace(SMTP_HOST="")) is None

    def test_build_from_settings_invalid_raises(self):
        with pytest.raises(SMTPProviderConfigError):
            build_smtp_provider_from_settings(
                SimpleNamespace(SMTP_HOST="smtp.example.com", SMTP_FROM_ADDRESS="")
            )

    def test_build_from_settings_valid(self):
        provider = build_smtp_provider_from_settings(
            SimpleNamespace(
                SMTP_HOST="smtp.example.com",
                SMTP_FROM_ADDRESS="no-reply@example.com",
                SMTP_TLS_MODE="starttls",
            )
        )
        assert provider is not None
        assert provider.provider_type == "smtp"
        assert provider.is_production_ready is True

    def test_password_never_in_repr(self):
        config = make_config(username="robot", password="s3cret-password")
        assert "s3cret-password" not in repr(config)
        assert "s3cret-password" not in str(config)

    def test_log_safe_has_no_credentials(self):
        config = make_config(username="robot", password="s3cret-password")
        safe = config.log_safe()
        assert "password" not in safe
        assert "s3cret-password" not in str(safe)
        assert "robot" not in str(safe)
        assert safe["auth_configured"] is True
        assert safe["production_ready"] is True


# --------------------------------------------------------------------------- #
# Deterministic Message-ID                                                    #
# --------------------------------------------------------------------------- #


class TestMessageId:
    def test_deterministic_per_notification(self):
        assert build_message_id(NID, DOMAIN) == build_message_id(NID, DOMAIN)

    def test_same_retry_same_message_id(self):
        # Same notification id + domain → identical Message-ID across attempts.
        assert build_message_id(NID, DOMAIN) == f"notification-{NID}@{DOMAIN}"

    def test_different_notification_different_message_id(self):
        assert build_message_id(NID, DOMAIN) != build_message_id(uuid4(), DOMAIN)

    def test_no_header_injection_possible(self):
        mid = build_message_id(NID, DOMAIN)
        assert "\r" not in mid and "\n" not in mid
        assert re.match(r"^notification-[0-9a-f-]+@example\.test$", mid)


# --------------------------------------------------------------------------- #
# Recipient / subject hygiene                                                 #
# --------------------------------------------------------------------------- #


class TestRecipientValidation:
    def test_empty_rejected(self):
        assert validate_smtp_recipient("") is not None
        assert validate_smtp_recipient("   ") is not None

    def test_header_injection_rejected(self):
        assert validate_smtp_recipient("victim@example.test\r\nBcc: evil@example.test") is not None
        assert validate_smtp_recipient("victim@example.test\nBcc: evil@example.test") is not None

    def test_malformed_rejected(self):
        assert validate_smtp_recipient("not-an-email") is not None
        assert validate_smtp_recipient("a@b@c.test") is not None

    def test_valid_accepted(self):
        assert validate_smtp_recipient("agent@example.test") is None

    def test_subject_normalization_blocks_injection(self):
        assert normalize_email_subject(None) == ""
        assert normalize_email_subject("Hi\r\nBcc: evil@example.test") == "Hi  Bcc: evil@example.test"
        assert "\r" not in normalize_email_subject("a\rb\nc")
        assert "\n" not in normalize_email_subject("a\rb\nc")


# --------------------------------------------------------------------------- #
# Centralized error classification                                            #
# --------------------------------------------------------------------------- #


class TestClassification:
    def test_4xx_statuses_retryable(self):
        for code in (421, 429, 450, 451, 452, 499):
            retryable, classification, _ = classify_smtp_status(code)
            assert retryable is True, code
            assert classification != DeliveryFailureClassification.PERMANENT_DEPENDENCY_REJECTION.value

    def test_429_is_rate_limited(self):
        _, classification, code = classify_smtp_status(429)
        assert classification == DeliveryFailureClassification.RATE_LIMITED.value
        assert code == "rate_limited"

    def test_450_452_are_temporary_mailbox(self):
        for code in (450, 451, 452):
            _, classification, code_name = classify_smtp_status(code)
            assert classification == DeliveryFailureClassification.TRANSIENT_DEPENDENCY.value
            assert code_name == "temporary_mailbox"

    def test_5xx_statuses_permanent(self):
        for code in (500, 501, 503, 554):
            retryable, classification, _ = classify_smtp_status(code)
            assert retryable is False
            assert classification == DeliveryFailureClassification.PERMANENT_DEPENDENCY_REJECTION.value

    def test_550_recipient_permanent_invalid_destination(self):
        for code in (550, 551, 553):
            retryable, classification, code_name = classify_smtp_status(code)
            assert retryable is False
            assert classification == DeliveryFailureClassification.INVALID_DESTINATION.value
            assert code_name == "recipient_rejected"

    def test_timeout_retryable(self):
        retryable, classification, code, summary = classify_smtp_exception(socket.timeout("t"))
        assert retryable is True
        assert classification == DeliveryFailureClassification.TIMEOUT.value
        assert code == "timeout"
        retryable, classification, _, _ = classify_smtp_exception(TimeoutError())
        assert retryable is True
        assert classification == DeliveryFailureClassification.TIMEOUT.value

    def test_connection_refused_retryable(self):
        retryable, classification, code, _ = classify_smtp_exception(ConnectionRefusedError())
        assert retryable is True
        assert classification == DeliveryFailureClassification.TRANSIENT_DEPENDENCY.value
        assert code == "connection_refused"

    def test_dns_failure_retryable(self):
        retryable, classification, code, _ = classify_smtp_exception(socket.gaierror())
        assert retryable is True
        assert code == "dns_resolution_failed"

    def test_ssl_error_retryable_transient_tls(self):
        retryable, classification, code, _ = classify_smtp_exception(
            ssl.SSLError("tls handshake failed")
        )
        assert retryable is True
        assert code == "tls_error"

    def test_auth_failure_permanent(self):
        exc = smtplib.SMTPAuthenticationError(535, b"5.7.8 credentials invalid")
        retryable, classification, code, summary = classify_smtp_exception(exc)
        assert retryable is False
        assert classification == DeliveryFailureClassification.PERMANENT_DEPENDENCY_REJECTION.value
        assert code == "auth_failed"
        assert "credentials" not in summary  # no raw server text

    def test_server_disconnected_retryable(self):
        retryable, _, code, _ = classify_smtp_exception(smtplib.SMTPServerDisconnected())
        assert retryable is True
        assert code == "server_unreachable"

    def test_recipients_refused_4xx_retryable(self):
        exc = smtplib.SMTPRecipientsRefused({"a@b.test": (450, b"try later")})
        retryable, classification, code, _ = classify_smtp_exception(exc)
        assert retryable is True
        assert code == "temporary_mailbox"

    def test_recipients_refused_5xx_permanent(self):
        exc = smtplib.SMTPRecipientsRefused({"a@b.test": (550, b"no such user")})
        retryable, classification, code, _ = classify_smtp_exception(exc)
        assert retryable is False
        assert classification == DeliveryFailureClassification.INVALID_DESTINATION.value
        assert code == "recipient_rejected"

    def test_data_error_5xx_permanent(self):
        retryable, classification, _, _ = classify_smtp_exception(
            smtplib.SMTPDataError(554, b"message rejected")
        )
        assert retryable is False
        assert classification == DeliveryFailureClassification.PERMANENT_DEPENDENCY_REJECTION.value

    def test_helo_rejected_permanent_config(self):
        retryable, _, code, _ = classify_smtp_exception(smtplib.SMTPHeloError(500, b"no"))
        assert retryable is False
        assert code == "helo_rejected"

    def test_not_supported_permanent_config(self):
        retryable, _, code, _ = classify_smtp_exception(
            smtplib.SMTPNotSupportedError("no AUTH")
        )
        assert retryable is False
        assert code == "not_supported"

    def test_summaries_never_carry_exception_text(self):
        _, _, _, summary = classify_smtp_exception(
            smtplib.SMTPResponseException(550, b"blocked user secret@example.com")
        )
        assert "secret@example.com" not in summary


# --------------------------------------------------------------------------- #
# Send — real smtplib against the in-process fake server                      #
# --------------------------------------------------------------------------- #


class TestSendSuccess:
    @pytest.mark.asyncio
    async def test_success_accepted_sent_not_delivered(self, smtp_server):
        provider = make_dev_provider(smtp_server.port)
        result = await provider.send(make_message(), make_context())
        assert result.accepted is True
        assert result.sent is True
        assert result.delivered is False  # SMTP accept never proves delivery
        assert result.provider_message_id == f"notification-{NID}@{DOMAIN}"
        assert result.retryable_failure is False
        assert result.permanent_failure is False

    @pytest.mark.asyncio
    async def test_server_received_exactly_one_message(self, smtp_server):
        provider = make_dev_provider(smtp_server.port)
        await provider.send(make_message(), make_context())
        assert len(smtp_server.messages) == 1
        assert len(smtp_server.recipients) == 1
        assert "agent@example.test" in smtp_server.recipients[0]

    @pytest.mark.asyncio
    async def test_envelope_headers_correct(self, smtp_server):
        provider = make_dev_provider(smtp_server.port)
        await provider.send(
            make_message(subject="Hello", body="plain body"), make_context()
        )
        payload = smtp_server.messages[0]
        assert f"To: agent@example.test" in payload
        assert "From: no-reply@example.test" in payload
        assert "Subject: Hello" in payload
        assert f"Message-ID: <notification-{NID}@{DOMAIN}>" in payload
        assert "plain body" in payload

    @pytest.mark.asyncio
    async def test_subject_injection_never_reaches_payload(self, smtp_server):
        provider = make_dev_provider(smtp_server.port)
        await provider.send(
            make_message(subject="Hi\r\nBcc: evil@example.test"), make_context()
        )
        payload = smtp_server.messages[0]
        assert not any(line.startswith("Bcc:") for line in payload.splitlines())
        assert "Subject: Hi  Bcc: evil@example.test" in payload

    @pytest.mark.asyncio
    async def test_retry_same_notification_same_message_id(self, smtp_server):
        provider = make_dev_provider(smtp_server.port)
        first = await provider.send(make_message(), make_context(attempt_number=1))
        second = await provider.send(make_message(), make_context(attempt_number=2))
        # Same notification → same deterministic Message-ID (at-least-once:
        # SMTP has no provider-side dedup, so two attempts = two sends).
        assert first.provider_message_id == second.provider_message_id
        assert len(smtp_server.messages) == 2
        for payload in smtp_server.messages:
            assert f"Message-ID: <notification-{NID}@{DOMAIN}>" in payload

    @pytest.mark.asyncio
    async def test_different_notification_different_message_id(self, smtp_server):
        provider = make_dev_provider(smtp_server.port)
        other = uuid4()
        first = await provider.send(make_message(), make_context())
        second = await provider.send(make_message(notification_id=other), make_context())
        assert first.provider_message_id != second.provider_message_id


class TestSendFailures:
    @pytest.mark.asyncio
    async def test_4xx_recipient_retryable(self, smtp_server):
        smtp_server.recipient_response = 450
        provider = make_dev_provider(smtp_server.port)
        result = await provider.send(make_message(), make_context())
        assert result.accepted is False
        assert result.retryable_failure is True
        assert result.permanent_failure is False
        assert result.failure_classification == DeliveryFailureClassification.TRANSIENT_DEPENDENCY.value
        assert result.error_code == "temporary_mailbox"

    @pytest.mark.asyncio
    async def test_5xx_recipient_permanent(self, smtp_server):
        smtp_server.recipient_response = 550
        provider = make_dev_provider(smtp_server.port)
        result = await provider.send(make_message(), make_context())
        assert result.retryable_failure is False
        assert result.permanent_failure is True
        assert result.failure_classification == DeliveryFailureClassification.INVALID_DESTINATION.value
        assert result.error_code == "recipient_rejected"

    @pytest.mark.asyncio
    async def test_data_5xx_permanent(self, smtp_server):
        smtp_server.data_response = 554
        provider = make_dev_provider(smtp_server.port)
        result = await provider.send(make_message(), make_context())
        assert result.permanent_failure is True
        assert result.failure_classification == DeliveryFailureClassification.PERMANENT_DEPENDENCY_REJECTION.value
        assert result.error_code == "smtp_5xx"

    @pytest.mark.asyncio
    async def test_timeout_retryable(self, smtp_server):
        smtp_server.helo_delay = 3.0
        provider = make_dev_provider(
            smtp_server.port, send_timeout_seconds=0.3, connection_timeout_seconds=1.0
        )
        result = await provider.send(make_message(), make_context())
        assert result.accepted is False
        assert result.retryable_failure is True
        # smtplib wraps a read timeout in SMTPServerDisconnected → transient;
        # the pure classification maps raw timeouts to the TIMEOUT class.
        assert result.failure_classification in {
            DeliveryFailureClassification.TIMEOUT.value,
            DeliveryFailureClassification.TRANSIENT_DEPENDENCY.value,
        }

    @pytest.mark.asyncio
    async def test_connection_refused_retryable(self):
        server = FakeSMTPServer()
        await server.start()
        port = server.port
        await server.stop()
        provider = make_dev_provider(port)
        result = await provider.send(make_message(), make_context())
        assert result.retryable_failure is True
        assert result.failure_classification == DeliveryFailureClassification.TRANSIENT_DEPENDENCY.value
        assert result.error_code == "connection_refused"

    @pytest.mark.asyncio
    async def test_server_disconnected_retryable(self, smtp_server):
        # The server answers the banner then drops the connection.
        smtp_server.drop_after_banner = True
        provider = make_dev_provider(smtp_server.port)
        result = await provider.send(make_message(), make_context())
        assert result.retryable_failure is True
        assert result.failure_classification == DeliveryFailureClassification.TRANSIENT_DEPENDENCY.value
        assert result.error_code == "server_unreachable"

    @pytest.mark.asyncio
    async def test_reconnect_on_next_retry_after_failure(self, smtp_server):
        smtp_server.recipient_response = 450
        provider = make_dev_provider(smtp_server.port)
        failed = await provider.send(make_message(), make_context())
        assert failed.retryable_failure is True
        # Healthy again → the next attempt reconnects fresh (option A).
        smtp_server.recipient_response = 250
        ok = await provider.send(make_message(), make_context(attempt_number=2))
        assert ok.accepted is True and ok.sent is True
        assert smtp_server.connections == 2


class TestSendRejects:
    @pytest.mark.asyncio
    async def test_unsupported_channel_explicit_reject(self, smtp_server):
        provider = make_dev_provider(smtp_server.port)
        for channel in (CHANNEL_SMS, CHANNEL_PUSH, "fax"):
            result = await provider.send(make_message(channel=channel), make_context())
            assert result.permanent_failure is True
            assert (
                result.failure_classification
                == DeliveryFailureClassification.UNSUPPORTED_CHANNEL.value
            )
            assert result.error_code == "unsupported_channel"
        assert smtp_server.connections == 0  # never reached the network

    @pytest.mark.asyncio
    async def test_invalid_recipient_permanent_no_network(self, smtp_server):
        provider = make_dev_provider(smtp_server.port)
        for bad in ("", "not-an-email", "a@b\r\nBcc: evil@example.test"):
            result = await provider.send(make_message(destination=bad), make_context())
            assert result.permanent_failure is True
            assert (
                result.failure_classification
                == DeliveryFailureClassification.INVALID_DESTINATION.value
            )
            assert result.error_code == "invalid_recipient"
        assert smtp_server.connections == 0

    @pytest.mark.asyncio
    async def test_invalid_message_never_raises(self, smtp_server):
        provider = make_dev_provider(smtp_server.port)
        result = await provider.send(
            make_message(destination=""), make_context()
        )
        # The frozen contract: ProviderResult is the ONLY boundary.
        assert isinstance(result.permanent_failure, bool)
        assert result.error_summary is not None


# --------------------------------------------------------------------------- #
# TLS policy (mock protocol boundary)                                          #
# --------------------------------------------------------------------------- #


class TestTlsPolicy:
    def test_starttls_uses_certificate_verified_context(self):
        fake = FakeSMTPClient()
        provider = SMTPNotificationProvider(
            make_config(tls_mode=SMTPTLSMode.STARTTLS),
            smtp_client_factory=lambda: fake,
        )
        result = asyncio.run(provider.send(make_message(), make_context()))
        assert result.accepted is True and result.sent is True
        # ehlo → starttls → ehlo → sendmail → close
        assert ("starttls",) in fake.calls
        assert fake.starttls_context is not None
        assert fake.starttls_context.verify_mode == ssl.CERT_REQUIRED
        assert fake.starttls_context.check_hostname is True

    def test_implicit_tls_client_is_smtp_ssl_with_verified_context(self, monkeypatch):
        captured: dict = {}
        class FakeSMTP_SSL:
            def __init__(self, host, port, timeout=None, context=None):
                captured["host"] = host
                captured["port"] = port
                captured["context"] = context

        class FakeSMTP:
            def __init__(self, *args, **kwargs):
                captured["plain_smtp_used"] = True

        monkeypatch.setattr(smtp_module.smtplib, "SMTP_SSL", FakeSMTP_SSL)
        monkeypatch.setattr(smtp_module.smtplib, "SMTP", FakeSMTP)
        provider = SMTPNotificationProvider(
            make_config(tls_mode=SMTPTLSMode.IMPLICIT_TLS, port=465)
        )
        client = provider._new_client()
        assert captured["host"] == "127.0.0.1"
        assert captured["port"] == 465
        assert captured["context"].verify_mode == ssl.CERT_REQUIRED
        assert captured["context"].check_hostname is True
        assert "plain_smtp_used" not in captured
        assert client is not None

    def test_starttls_client_is_plain_smtp_not_smtp_ssl(self, monkeypatch):
        captured: dict = {}
        class FakeSMTP:
            def __init__(self, host, port, timeout=None):
                captured["host"] = host
                captured["port"] = port

        class FakeSMTP_SSL:
            def __init__(self, *args, **kwargs):
                captured["ssl_used"] = True

        monkeypatch.setattr(smtp_module.smtplib, "SMTP", FakeSMTP)
        monkeypatch.setattr(smtp_module.smtplib, "SMTP_SSL", FakeSMTP_SSL)
        provider = SMTPNotificationProvider(make_config(tls_mode=SMTPTLSMode.STARTTLS))
        provider._new_client()
        assert captured["host"] == "127.0.0.1"
        assert "ssl_used" not in captured

    def test_insecure_mode_never_calls_starttls(self):
        fake = FakeSMTPClient()
        provider = SMTPNotificationProvider(
            make_config(
                tls_mode=SMTPTLSMode.INSECURE_EXPLICIT_DEV_ONLY,
                allow_insecure_dev_only=True,
            ),
            smtp_client_factory=lambda: fake,
        )
        result = asyncio.run(provider.send(make_message(), make_context()))
        assert result.accepted is True
        assert ("starttls",) not in fake.calls
        assert ("ehlo", "") in fake.calls

    def test_auth_failure_permanent_and_connection_closed(self):
        fake = FakeSMTPClient(
            login_error=smtplib.SMTPAuthenticationError(535, b"bad credentials")
        )
        provider = SMTPNotificationProvider(
            make_config(
                username="robot",
                password="s3cret-password",
                tls_mode=SMTPTLSMode.INSECURE_EXPLICIT_DEV_ONLY,
                allow_insecure_dev_only=True,
            ),
            smtp_client_factory=lambda: fake,
        )
        result = asyncio.run(provider.send(make_message(), make_context()))
        assert result.accepted is False
        assert result.retryable_failure is False
        assert result.permanent_failure is True
        assert result.failure_classification == DeliveryFailureClassification.PERMANENT_DEPENDENCY_REJECTION.value
        assert result.error_code == "auth_failed"
        assert ("login", "robot") in fake.calls
        assert ("close",) in fake.calls  # connection closed after failure

    def test_connection_closed_after_5xx_failure(self):
        fake = FakeSMTPClient(
            sendmail_error=smtplib.SMTPRecipientsRefused({"a@b.test": (550, b"no")})
        )
        provider = SMTPNotificationProvider(
            make_config(
                tls_mode=SMTPTLSMode.INSECURE_EXPLICIT_DEV_ONLY,
                allow_insecure_dev_only=True,
            ),
            smtp_client_factory=lambda: fake,
        )
        result = asyncio.run(provider.send(make_message(), make_context()))
        assert result.permanent_failure is True
        assert ("close",) in fake.calls

    def test_login_never_receives_credentials_in_logs(self, caplog):
        fake = FakeSMTPClient()
        provider = SMTPNotificationProvider(
            make_config(
                username="robot",
                password="s3cret-password",
                tls_mode=SMTPTLSMode.INSECURE_EXPLICIT_DEV_ONLY,
                allow_insecure_dev_only=True,
            ),
            smtp_client_factory=lambda: fake,
        )
        import logging

        with caplog.at_level(logging.DEBUG, logger="automation.smtp_notification_provider"):
            asyncio.run(provider.send(make_message(), make_context()))
        for record in caplog.records:
            assert "s3cret-password" not in record.getMessage()
            assert "robot" not in record.getMessage()
            assert "agent@example.test" not in record.getMessage()  # recipient not logged
