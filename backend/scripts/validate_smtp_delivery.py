"""B5 GAP3c — SMTP delivery sandbox validation tool (admin-only CLI).

Validates the PRODUCTION SMTP provider configuration WITHOUT starting the
notification delivery runtime (ND4): loads the canonical ``SMTP_*`` settings
(``backend.config.Settings``), reports the sanitized configuration, probes the
SMTP connection/auth (connect → EHLO → STARTTLS → AUTH — NO mail is sent) and
— ONLY when explicitly requested with ``--to`` — sends ONE test email to the
named operator address through the real ``SMTPNotificationProvider`` adapter.

Guarantees (GAP3c §2):

- the delivery runtime is NEVER constructed here — the tool talks to the
  provider adapter directly, so running it cannot claim/ack/send tenant
  notifications or enable the delivery domain globally;
- there is NO public unauthenticated HTTP endpoint for test emails — this is
  a CLI for operators only;
- the printed report is sanitized (``SMTPProviderConfig.log_safe()`` +
  sanitized probe/send results): never the password, never the username
  value, never an SMTP URL, never recipient/body content on failures.

Usage:

    PYTHONPATH=. backend/.venv/bin/python backend/scripts/validate_smtp_delivery.py
    PYTHONPATH=. backend/.venv/bin/python backend/scripts/validate_smtp_delivery.py --to operator@example.com
    PYTHONPATH=. backend/.venv/bin/python backend/scripts/validate_smtp_delivery.py --to operator@example.com --subject "Sandbox check"

Exit codes: 0 = ok; 2 = configuration invalid / SMTP not configured;
3 = connection/auth probe failed; 4 = the test email was rejected.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from uuid import uuid4

from backend.config import settings
from backend.infrastructure.automation.smtp_notification_provider import (
    SMTPProviderConfig,
    SMTPNotificationProvider,
)
from backend.services.automation.notification_provider import (
    CHANNEL_EMAIL,
    DeliveryContext,
    ProviderMessage,
    provider_idempotency_key,
)

EXIT_OK = 0
EXIT_CONFIG_INVALID = 2
EXIT_PROBE_FAILED = 3
EXIT_SEND_FAILED = 4


async def _run(args: argparse.Namespace, settings_obj=None) -> int:
    """Validate the SMTP configuration; optionally send ONE test email.

    ``settings_obj`` is a duck-typed Settings-like object (the canonical
    ``SMTP_*`` attribute conventions) — defaults to ``backend.config.settings``.
    """
    cfg_source = settings_obj or settings
    config = SMTPProviderConfig.from_settings(cfg_source)

    print("SMTP delivery sandbox validation (GAP3c)")
    print("configuration:", json.dumps(config.log_safe(), sort_keys=True))

    if not config.host:
        print("SMTP is not configured (SMTP_HOST empty) — nothing to validate.")
        return EXIT_CONFIG_INVALID
    errors = config.validation_errors()
    if errors:
        print("SMTP configuration INVALID:")
        for error in errors:
            print(f"  - {error}")
        return EXIT_CONFIG_INVALID

    provider = SMTPNotificationProvider(config)
    print(
        f"probing {config.host}:{config.port} "
        f"(tls_mode={config.effective_tls_mode.value}) ..."
    )
    probe = await provider.probe_connection()
    if not probe["ok"]:
        print(
            f"connection/auth probe FAILED: "
            f"error_code={probe['error_code']} summary={probe['error_summary']}"
        )
        return EXIT_PROBE_FAILED
    print(f"connection/auth probe OK (auth_checked={probe['auth_checked']})")

    if args.to:
        # ONE test email to the explicitly named operator address — the
        # delivery runtime is never involved (no claim, no ledger row).
        sandbox_id = uuid4()
        message = ProviderMessage(
            notification_id=sandbox_id,
            channel=CHANNEL_EMAIL,
            destination=args.to,
            subject=args.subject or "B5 SMTP sandbox validation",
            body=args.body
            or (
                "This is a sandbox validation email from the B5 notification "
                "delivery tooling. No action is required."
            ),
            provider_idempotency_key=provider_idempotency_key(sandbox_id),
            metadata={
                "template_key": None,
                "notification_type": "sandbox.validation",
                "organization_id": None,
                "attempt": 1,
            },
        )
        context = DeliveryContext(
            notification_id=sandbox_id,
            organization_id=None,
            attempt_number=1,
        )
        print(f"sending ONE test email to {args.to} ...")
        result = await provider.send(message, context)
        if not result.accepted:
            print(
                f"test email REJECTED: error_code={result.error_code} "
                f"summary={result.error_summary}"
            )
            return EXIT_SEND_FAILED
        print(
            f"test email ACCEPTED (message_id={result.provider_message_id}) — "
            "final recipient delivery is asynchronous (at-least-once)"
        )

    print("OK")
    return EXIT_OK


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Validate the production SMTP delivery configuration and "
            "optionally send ONE test email (admin CLI — no delivery runtime)."
        )
    )
    parser.add_argument(
        "--to",
        metavar="ADDRESS",
        help="operator email address for ONE test email (send path is optional)",
    )
    parser.add_argument("--subject", default=None, help="test email subject")
    parser.add_argument("--body", default=None, help="test email body")
    args = parser.parse_args()
    return asyncio.run(_run(args))


if __name__ == "__main__":
    sys.exit(main())
