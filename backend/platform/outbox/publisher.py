"""Outbox publisher daemon with exponential backoff, jitter & DLQ triage."""
import random
from typing import List, Callable, Awaitable, Optional
from datetime import datetime, timezone, timedelta
from backend.platform.outbox.models import OutboxEvent, DeadLetterEvent


class OutboxPublisher:
    """Outbox publisher daemon operating under dedicated tenant-free publisher role.
    
    Implements truncated exponential backoff with full jitter (C08 §6.5):
    delay = min(M, B * 2^(failed_attempts)) +- jitter
    where B = 1.0s, M = 300.0s, jitter in [0, 0.5 * delay]
    """

    BASE_BACKOFF_SECONDS = 1.0
    MAX_BACKOFF_SECONDS = 300.0
    MAX_FAILED_ATTEMPTS = 5

    def __init__(self, event_sink: Optional[Callable[[OutboxEvent], Awaitable[bool]]] = None):
        self._event_sink = event_sink
        self._published_events: List[OutboxEvent] = []
        self._dead_letters: List[DeadLetterEvent] = []

    def calculate_backoff(self, failed_attempts: int) -> float:
        """Calculate truncated exponential backoff with full jitter per C08 §6.5."""
        nominal_delay = min(self.MAX_BACKOFF_SECONDS, self.BASE_BACKOFF_SECONDS * (2 ** failed_attempts))
        jitter = random.uniform(0, 0.5 * nominal_delay)
        return nominal_delay + jitter

    async def publish_batch(self, events: List[OutboxEvent]) -> List[OutboxEvent]:
        """Process batch of events, updating retry schedule or archiving dead letters."""
        processed = []
        for ev in events:
            success = True
            if self._event_sink:
                try:
                    success = await self._event_sink(ev)
                except Exception:
                    success = False

            if success:
                published = OutboxEvent(
                    event_id=ev.event_id,
                    occurred_at=ev.occurred_at,
                    tenant_id=ev.tenant_id,
                    aggregate_type=ev.aggregate_type,
                    aggregate_id=ev.aggregate_id,
                    aggregate_seq=ev.aggregate_seq,
                    event_type=ev.event_type,
                    payload=ev.payload,
                    status="PUBLISHED",
                    failed_attempts=ev.failed_attempts,
                )
                self._published_events.append(published)
                processed.append(published)
            else:
                attempts = ev.failed_attempts + 1
                if attempts >= self.MAX_FAILED_ATTEMPTS:
                    dl = DeadLetterEvent(
                        event_id=ev.event_id,
                        tenant_id=ev.tenant_id,
                        aggregate_type=ev.aggregate_type,
                        aggregate_id=ev.aggregate_id,
                        failed_attempts=attempts,
                        last_error="Exceeded maximum delivery attempts",
                    )
                    self._dead_letters.append(dl)
                else:
                    delay = self.calculate_backoff(attempts)
                    next_try = datetime.now(timezone.utc) + timedelta(seconds=delay)
                    retried = OutboxEvent(
                        event_id=ev.event_id,
                        occurred_at=ev.occurred_at,
                        tenant_id=ev.tenant_id,
                        aggregate_type=ev.aggregate_type,
                        aggregate_id=ev.aggregate_id,
                        aggregate_seq=ev.aggregate_seq,
                        event_type=ev.event_type,
                        payload=ev.payload,
                        status="CLAIMED",
                        failed_attempts=attempts,
                        next_attempt_at=next_try,
                    )
                    processed.append(retried)

        return processed

    def get_published(self) -> List[OutboxEvent]:
        return list(self._published_events)

    def get_dead_letters(self) -> List[DeadLetterEvent]:
        return list(self._dead_letters)
