"""B5 ND3 — notification template registry contract (nd1-delivery-audit.md §7.3).

Template OWNERSHIP is the Notification runtime (NOT Automation): Automation
passes only a ``template_key`` hint + the request ``payload``; lookup,
locale and parameter rendering belong here.

Contract invariants (frozen, ND1 §7.3):

- **Allowlist**: a configured registry knows exactly which ``template_key``
  values it can render; an unknown key → the delivery runtime fails the
  attempt with the permanent ``template_missing`` classification BEFORE any
  provider call (permanent config failure — never a retry loop).
- **Deterministic render**: same input (key + payload + locale) → same
  output. NO ``eval`` / no dynamic code execution, ever.
- **Payload validated** before rendering (schema/types) by the registry.
- **Sensitive never logged**: rendered content/addresses stay inside
  ``RenderedTemplate`` → ``ProviderMessage``; they never reach logs/metrics/
  events (plan §11.2, %s-only logging).

v1 status (documented per ND1 §7.3): **there is NO template system in the
repository** — the registry shipped here is ``EmptyTemplateRegistry``
(NON-PRODUCTION): allowlist EMPTY, ``configured=False``. In that mode
``template_key`` remains a hint and the delivery runtime uses the plain
request body verbatim (**rendering deferred**). ``template_missing`` only
fires once a CONFIGURED registry (allowlist non-empty) is wired and the key
is unknown — a future production registry implements this Protocol.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable


@dataclass(frozen=True, slots=True)
class RenderedTemplate:
    """Deterministic render output (privacy: stays inside ProviderMessage)."""

    subject: str | None
    body: str


@dataclass(frozen=True, slots=True)
class TemplateRenderResult:
    """One render call outcome.

    - ``known=False`` → the key is NOT on the allowlist → permanent
      ``template_missing`` (config failure, before the provider call).
    - ``known=True`` → ``rendered`` carries the deterministic output.
    """

    known: bool
    rendered: RenderedTemplate | None = None


@runtime_checkable
class NotificationTemplateRegistry(Protocol):
    """Template lookup + deterministic rendering port (Notification-owned).

    ``configured`` distinguishes the two v1 modes:
    - ``False`` (v1 ``EmptyTemplateRegistry``) → rendering DEFERRED; the
      runtime passes the plain request body through and ``template_key`` is
      only a hint (ND1 §7.3);
    - ``True`` (future production registry) → strict allowlist: an unknown
      ``template_key`` is a permanent ``template_missing`` config failure.
    """

    configured: bool

    async def render(
        self,
        template_key: str,
        payload: dict | None,
        *,
        locale: str | None = None,
    ) -> TemplateRenderResult:
        """Render the template for the key+payload, or ``known=False``."""
        ...


class EmptyTemplateRegistry:
    """v1 NON-PRODUCTION registry — empty allowlist, rendering DEFERRED.

    There is no template system in the repository (ND1 §6/§7.3): the
    allowlist is empty and ``configured=False``, so every ``template_key``
    is treated as a hint and the delivery runtime uses the plain request
    body from the payload. A future production registry implements
    ``NotificationTemplateRegistry`` with ``configured=True`` (allowlist,
    deterministic render, NO eval, payload validation).

    Never wire this in production as a rendering engine — it renders
    nothing by design.
    """

    configured: bool = False

    async def render(
        self,
        template_key: str,
        payload: dict | None,
        *,
        locale: str | None = None,
    ) -> TemplateRenderResult:
        """Always ``known=False`` — the v1 allowlist is empty (hint mode)."""
        return TemplateRenderResult(known=False)
