"""Access log: who did what, through which channel.

Two writers feed ``audit.access_log``:

* :class:`AccessLogMiddleware` — one row per HTTP request (method, path, status,
  duration, actor, tenant), recorded for every route including reads and
  rejections. This is the "API calls" half.
* ``POST /api/v1/activity/events`` — panel navigation and in-page actions sent by
  the web client, and the future channel hooks (telegram, email, MCP, workers)
  that call :func:`record_access` with their own ``channel``.

The writer is deliberately fire-and-forget: it enqueues into a bounded queue and a
background task flushes batches over its own small asyncpg pool. A logging failure
is logged once and dropped — it never fails or slows a user request.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Mapping

import asyncpg

from backend.core.logging import get_logger

logger = get_logger("access_log")

#: Bounded queue: under sustained overload we drop log rows, never requests.
QUEUE_MAX = 10_000
BATCH_MAX = 200
FLUSH_INTERVAL_S = 1.0
#: ``detail`` is capped both in Python and by the table CHECK.
DETAIL_MAX_CHARS = 8_000
#: Paths that say nothing about user behaviour and would only add noise.
SKIP_PREFIXES: tuple[str, ...] = ("/health", "/healthz", "/metrics", "/favicon.ico")


@dataclass(slots=True)
class AccessEvent:
    """One row of ``audit.access_log``."""

    channel: str
    event_type: str
    actor_type: str = "ANONYMOUS"
    actor_user_id: str | None = None
    actor_ref: str | None = None
    tenant_id: str | None = None
    http_method: str | None = None
    path: str | None = None
    http_status: int | None = None
    duration_ms: int | None = None
    request_id: str | None = None
    correlation_id: str | None = None
    ip_address: str | None = None
    user_agent: str | None = None
    entity_type: str | None = None
    entity_id: str | None = None
    outcome: str = "ok"
    detail: dict[str, Any] | None = field(default=None)
    occurred_at: float = field(default_factory=time.time)


def _dsn() -> str | None:
    raw = os.getenv("ACCESS_LOG_DATABASE_URL") or os.getenv("DATABASE_URL")
    if not raw:
        return None
    return raw.replace("postgresql+asyncpg://", "postgresql://").replace(
        "postgresql+psycopg://", "postgresql://"
    )


_INSERT_SQL = """
INSERT INTO audit.access_log (
    occurred_at, tenant_id, actor_user_id, actor_type, actor_ref, channel,
    event_type, http_method, path, http_status, duration_ms, request_id,
    correlation_id, ip_address, user_agent, entity_type, entity_id, outcome, detail
) VALUES (
    to_timestamp($1), $2::uuid, $3::uuid, $4, $5, $6, $7, $8, $9, $10, $11,
    $12, $13, $14::inet, $15, $16, $17::uuid, $18, $19::jsonb
)
"""


def _clean_detail(detail: Mapping[str, Any] | None) -> str | None:
    if not detail:
        return None
    try:
        text = json.dumps(detail, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return None
    if len(text) > DETAIL_MAX_CHARS:
        text = json.dumps(
            {"truncated": True, "preview": text[: DETAIL_MAX_CHARS - 64]},
            ensure_ascii=False,
        )
    return text


class AccessLogWriter:
    """Queue every event and flush it in batches out of band."""

    def __init__(self) -> None:
        self._queue: asyncio.Queue[AccessEvent] = asyncio.Queue(maxsize=QUEUE_MAX)
        self._task: asyncio.Task[None] | None = None
        self._pool: asyncpg.Pool | None = None
        self._dropped = 0
        self._warned = False
        self._disabled = not _dsn()

    def enqueue(self, event: AccessEvent) -> None:
        if self._disabled:
            return
        try:
            self._queue.put_nowait(event)
        except asyncio.QueueFull:
            self._dropped += 1
        self._ensure_task()

    def _ensure_task(self) -> None:
        if self._task is not None and not self._task.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._task = loop.create_task(self._run(), name="access-log-flusher")

    async def _run(self) -> None:
        while True:
            try:
                batch = [await self._queue.get()]
                deadline = time.monotonic() + FLUSH_INTERVAL_S
                while len(batch) < BATCH_MAX:
                    timeout = deadline - time.monotonic()
                    if timeout <= 0:
                        break
                    try:
                        batch.append(await asyncio.wait_for(self._queue.get(), timeout))
                    except asyncio.TimeoutError:
                        break
                await self._flush(batch)
            except asyncio.CancelledError:
                await self._drain()
                raise
            except Exception as exc:  # noqa: BLE001 — logging must never crash the loop
                self._warn_once(exc)

    async def _flush(self, batch: list[AccessEvent]) -> None:
        rows = [
            (
                event.occurred_at,
                event.tenant_id,
                event.actor_user_id,
                event.actor_type,
                event.actor_ref,
                event.channel,
                event.event_type,
                event.http_method,
                event.path,
                event.http_status,
                event.duration_ms,
                event.request_id,
                event.correlation_id,
                event.ip_address,
                event.user_agent,
                event.entity_type,
                event.entity_id,
                event.outcome,
                _clean_detail(event.detail),
            )
            for event in batch
        ]
        pool = await self._get_pool()
        if pool is None:
            return
        for attempt in (1, 2):
            try:
                await pool.executemany(_INSERT_SQL, rows)
                return
            except (asyncpg.PostgresError, OSError) as exc:
                if attempt == 2:
                    self._warn_once(exc)
                else:
                    await asyncio.sleep(0.25)

    async def _get_pool(self) -> asyncpg.Pool | None:
        if self._pool is not None:
            return self._pool
        dsn = _dsn()
        if not dsn:
            return None
        try:
            self._pool = await asyncpg.create_pool(dsn, min_size=0, max_size=2, timeout=5)
        except (asyncpg.PostgresError, OSError) as exc:
            self._warn_once(exc)
            return None
        return self._pool

    def _warn_once(self, exc: BaseException) -> None:
        if self._warned:
            return
        self._warned = True
        logger.warning("access_log_write_failed", error=str(exc))

    async def _drain(self) -> None:
        pending: list[AccessEvent] = []
        while not self._queue.empty() and len(pending) < QUEUE_MAX:
            pending.append(self._queue.get_nowait())
        for start in range(0, len(pending), BATCH_MAX):
            try:
                await self._flush(pending[start : start + BATCH_MAX])
            except Exception:  # noqa: BLE001 — shutdown must not raise
                break

    async def shutdown(self) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        if self._pool is not None:
            await self._pool.close()
            self._pool = None

    @property
    def dropped(self) -> int:
        return self._dropped


_writer = AccessLogWriter()


def record_access(
    *,
    channel: str,
    event_type: str,
    actor_type: str = "ANONYMOUS",
    actor_user_id: str | uuid.UUID | None = None,
    actor_ref: str | None = None,
    tenant_id: str | uuid.UUID | None = None,
    http_method: str | None = None,
    path: str | None = None,
    http_status: int | None = None,
    duration_ms: int | None = None,
    request_id: str | None = None,
    correlation_id: str | None = None,
    ip_address: str | None = None,
    user_agent: str | None = None,
    entity_type: str | None = None,
    entity_id: str | uuid.UUID | None = None,
    outcome: str = "ok",
    detail: Mapping[str, Any] | None = None,
) -> None:
    """Queue one access event. Safe to call from sync code inside a request."""

    def _id(value: str | uuid.UUID | None) -> str | None:
        return str(value) if value else None

    _writer.enqueue(
        AccessEvent(
            channel=channel,
            event_type=event_type,
            actor_type=actor_type,
            actor_user_id=_id(actor_user_id),
            actor_ref=actor_ref,
            tenant_id=_id(tenant_id),
            http_method=http_method,
            path=path,
            http_status=http_status,
            duration_ms=duration_ms,
            request_id=request_id,
            correlation_id=correlation_id,
            ip_address=ip_address,
            user_agent=(user_agent or None) and user_agent[:512],
            entity_type=entity_type,
            entity_id=_id(entity_id),
            outcome=outcome,
            detail=dict(detail) if detail else None,
        )
    )


async def shutdown_access_log() -> None:
    await _writer.shutdown()


__all__ = ["ACCESS_LOG_WRITER", "AccessEvent", "record_access", "shutdown_access_log"]

ACCESS_LOG_WRITER = _writer
