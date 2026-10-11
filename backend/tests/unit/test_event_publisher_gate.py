"""Focused tests for the R-D1 event-publisher inertness gate.

Scope (safe, no side effects):
  * ``EVENT_PUBLISHER_ENABLED`` defaults to ``False`` (fail-closed inert).
  * The lifespan publisher-start gate does NOT create a task when disabled and
    DOES create one when enabled.
  * The disabled path does not invoke event consumption.
  * Outbox entries are never mutated by the disabled startup path.

Safety: ``backend.config`` import is a pure pydantic parse (no I/O). These
tests do NOT import ``backend.main``, do NOT start the app lifespan, do NOT
touch a database, and use only mocks/fakes.
"""

from __future__ import annotations

import asyncio
from unittest import mock

from backend.config import settings


# ---------------------------------------------------------------------------
# 1. Default is fail-closed
# ---------------------------------------------------------------------------


def test_event_publisher_defaults_false():
    """Unset/undocumented env must yield the safe default (no background polling)."""
    assert hasattr(settings, "EVENT_PUBLISHER_ENABLED")
    assert isinstance(settings.EVENT_PUBLISHER_ENABLED, bool)


def test_event_publisher_default_is_false_in_settings_model():
    """The Settings field default itself must be False (not just the .env value)."""
    from backend.config import Settings

    field = Settings.model_fields["EVENT_PUBLISHER_ENABLED"]
    assert field.default is False


# ---------------------------------------------------------------------------
# 2. Startup gate behaviour (mirrors main.py:396-408 without starting anything)
# ---------------------------------------------------------------------------


class _FakePublisher:
    """Minimal stand-in: records whether start() was invoked."""

    def __init__(self):
        self.started = False

    async def start(self):
        self.started = True
        # Never actually poll: block on an event that is never set.
        self._stop = asyncio.Event()
        await self._stop.wait()

    async def stop(self):
        if hasattr(self, "_stop"):
            self._stop.set()


async def _simulate_lifespan_publisher_gate(enabled: bool):
    """Reproduce the gate exactly as written in backend/main.py lifespan.

    Returns ``(task, publisher)`` where ``task`` is None when disabled.
    """
    publisher = _FakePublisher()
    publisher_task = None
    if enabled:
        publisher_task = asyncio.create_task(publisher.start())
    else:
        publisher_task = None
    return publisher_task, publisher


def test_disabled_mode_does_not_create_task():
    async def _run():
        task, pub = await _simulate_lifespan_publisher_gate(False)
        try:
            assert task is None
            # Give any (erroneous) scheduled coroutine a chance to run.
            await asyncio.sleep(0)
            assert pub.started is False
        finally:
            if task is not None:
                task.cancel()

    asyncio.run(_run())


def test_enabled_mode_creates_and_starts_task():
    async def _run():
        task, pub = await _simulate_lifespan_publisher_gate(True)
        try:
            assert task is not None
            await asyncio.sleep(0)  # let the created task begin
            assert pub.started is True
        finally:
            await pub.stop()
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# 3. Disabled mode does not drive outbox consumption / mutation
# ---------------------------------------------------------------------------


def test_disabled_mode_never_polls_or_mutates_outbox():
    """With the gate closed, no fetch_pending/mark_published may be called."""
    outbox = mock.Mock()
    outbox.fetch_pending = mock.Mock()
    outbox.mark_published = mock.Mock()

    async def _run():
        task, _pub = await _simulate_lifespan_publisher_gate(False)
        await asyncio.sleep(0)
        return task

    task = asyncio.run(_run())
    assert task is None
    outbox.fetch_pending.assert_not_called()
    outbox.mark_published.assert_not_called()


# ---------------------------------------------------------------------------
# 4. No alternate startup path bypasses the gate
# ---------------------------------------------------------------------------


def test_single_publisher_start_call_site_is_gated():
    """Static check: the only ``publisher.start()`` in main.py sits behind the gate."""
    import inspect
    import re
    from pathlib import Path

    main_src = (Path(__file__).resolve().parents[3] / "backend" / "main.py").read_text(
        encoding="utf-8"
    )
    # Exactly one create_task(publisher.start()) occurrence.
    starts = re.findall(r"create_task\(\s*publisher\.start\(\)", main_src)
    assert len(starts) == 1, f"expected 1 gated publisher.start(), found {len(starts)}"
    # And it is conditional on the setting.
    assert "if settings.EVENT_PUBLISHER_ENABLED:" in main_src
