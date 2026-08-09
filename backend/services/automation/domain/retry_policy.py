"""Retry policy value object (S6 part 2, freeze R1 / plan §7.3, §8).

Stdlib-only. Implements the frozen backoff contract:

- max 3 attempts (R1); backoff 1 min → 5 min → 15 min (R1 table, plan §8);
  the default policy is ``base_delay=60s, multiplier=5, max_delay=900s`` —
  60 → 300 → 900 (capped), exactly the frozen 1/5/15 sequence.
- retryable classification allowlist (``RETRYABLE_FAILURE_CLASSIFICATIONS``,
  failure.py) — a retryable_failure outcome whose classification is NOT on
  the allowlist is escalated to the permanent path (R2 poison).
- ``next_retry_at`` — deterministic backoff from the failure time; optional
  deterministic jitter keyed by a seed (the execution_key), so repeated
  computations for the same attempt produce the SAME delay (testable, and
  avoids a thundering herd without randomness).
- per-work-type policies: ``RETRY_POLICIES`` registry + ``resolve_retry_policy``
  (``ExecutionWork.retry_policy_key`` selects; None → the default policy).

The policy is a pure value object — it never touches the DB. Persisted retry
scheduling (``next_attempt_at`` on the attempt+1 row) is the execution
service's job.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from backend.services.automation.domain.failure import (
    FailureClassification,
    RETRYABLE_FAILURE_CLASSIFICATIONS,
    is_retryable_classification,
)
from backend.services.automation.domain.primitives import require_utc_aware

#: Registry key of the default policy (``ExecutionWork.retry_policy_key=None``).
DEFAULT_RETRY_POLICY_KEY = "default"

#: Frozen default backoff (R1): 60s → 300s → 900s (capped at max_delay).
DEFAULT_MAX_ATTEMPTS: int = 3
DEFAULT_BASE_DELAY_SECONDS: float = 60.0
DEFAULT_BACKOFF_MULTIPLIER: float = 5.0
DEFAULT_MAX_DELAY_SECONDS: float = 900.0


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    """Backoff/retry policy value object (freeze R1, plan §7.3).

    Fields:
        max_attempts: total attempts allowed for a job (R1: 3). Attempt N is
            retried only while ``N < max_attempts`` — the 3rd attempt that
            fails is exhausted (no 4th).
        base_delay_seconds: delay before the FIRST retry (R1: 60 s).
        backoff_multiplier: exponential factor (R1: ×5).
        max_delay_seconds: backoff cap (R1: 900 s → 1/5/15 sequence).
        jitter_seconds: deterministic jitter window [0, jitter); 0 = no jitter.
        retryable_classifications: allowlist — only these classes may retry.
        key: registry key (``ExecutionWork.retry_policy_key`` selects).
    """

    max_attempts: int = DEFAULT_MAX_ATTEMPTS
    base_delay_seconds: float = DEFAULT_BASE_DELAY_SECONDS
    backoff_multiplier: float = DEFAULT_BACKOFF_MULTIPLIER
    max_delay_seconds: float = DEFAULT_MAX_DELAY_SECONDS
    jitter_seconds: float = 0.0
    retryable_classifications: frozenset[FailureClassification] = RETRYABLE_FAILURE_CLASSIFICATIONS
    key: str = DEFAULT_RETRY_POLICY_KEY

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise ValueError(f"RetryPolicy.max_attempts must be >= 1, got {self.max_attempts}")
        if self.base_delay_seconds < 0 or self.backoff_multiplier <= 1 or self.max_delay_seconds < 0:
            raise ValueError(
                "RetryPolicy requires base_delay_seconds >= 0, backoff_multiplier > 1, "
                f"max_delay_seconds >= 0 (got {self.base_delay_seconds}, "
                f"{self.backoff_multiplier}, {self.max_delay_seconds})"
            )
        if self.jitter_seconds < 0:
            raise ValueError(f"RetryPolicy.jitter_seconds must be >= 0, got {self.jitter_seconds}")

    # ------------------------------------------------------------------ #
    # Retry decisions                                                    #
    # ------------------------------------------------------------------ #

    def is_retryable(self, classification: FailureClassification | str | None) -> bool:
        """Allowlist check (R1): may this classification be retried at all?"""
        return is_retryable_classification(classification) and (
            classification in self.retryable_classifications
            if isinstance(classification, FailureClassification)
            else FailureClassification(classification) in self.retryable_classifications
        )

    def has_attempts_left(self, attempt_number: int) -> bool:
        """True when attempt ``attempt_number`` failing may schedule attempt+1.

        ``attempt_number < max_attempts`` — the last allowed attempt is never
        retried (R1: max 3 → 3rd failure is exhausted → R2 poison path).
        """
        return attempt_number < self.max_attempts

    def should_retry(self, attempt_number: int, classification: FailureClassification | str | None) -> bool:
        """Combined R1 gate: classification retryable AND attempts left."""
        return self.has_attempts_left(attempt_number) and self.is_retryable(classification)

    # ------------------------------------------------------------------ #
    # Backoff math                                                       #
    # ------------------------------------------------------------------ #

    def retry_delay(self, attempt_number: int, *, jitter_seed: str | None = None) -> timedelta:
        """Deterministic delay before attempt ``attempt_number + 1``.

        ``delay = min(base * multiplier**(attempt-1), max_delay) + jitter``,
        where jitter is deterministic in ``jitter_seed`` (same seed → same
        delay). Attempt 1 → 60 s, attempt 2 → 300 s, attempt 3 → 900 s (capped).
        """
        if attempt_number < 1:
            raise ValueError(f"attempt_number must be >= 1, got {attempt_number}")
        exponent = attempt_number - 1
        base = self.base_delay_seconds * (self.backoff_multiplier**exponent)
        delay = min(base, self.max_delay_seconds)
        if self.jitter_seconds > 0 and jitter_seed is not None:
            delay += self._deterministic_jitter(jitter_seed)
        return timedelta(seconds=delay)

    def next_retry_at(
        self,
        failed_at: datetime,
        attempt_number: int,
        *,
        jitter_seed: str | None = None,
    ) -> datetime:
        """UTC retry time: ``failed_at + retry_delay(attempt)`` (I18)."""
        failed_at = require_utc_aware(failed_at, what="failed_at")
        return failed_at + self.retry_delay(attempt_number, jitter_seed=jitter_seed)

    def _deterministic_jitter(self, seed: str) -> float:
        """Stable pseudo-random offset in [0, jitter_seconds) derived from seed.

        ``hash`` is randomized per process (PYTHONHASHSEED) — this uses a
        fixed FNV-1a over the seed bytes so the value is stable across runs
        and processes (deterministic jitter, T5-friendly tests).
        """
        h = 2166136261
        for byte in seed.encode("utf-8"):
            h = ((h ^ byte) * 16777619) & 0xFFFFFFFF
        fraction = (h % 1_000_000) / 1_000_000  # [0, 1)
        return fraction * self.jitter_seconds


#: Per-work-type policy registry (plan §8, R1). ``ExecutionWork.retry_policy_key``
#: selects; unknown keys fall back to the default (documented in
#: ``resolve_retry_policy`` — never a hard failure for an unknown key).
RETRY_POLICIES: dict[str, RetryPolicy] = {
    DEFAULT_RETRY_POLICY_KEY: RetryPolicy(),
    #: Aggressive policy example for time-sensitive work (v1 reserves the key;
    #: nothing schedules with it yet).
    "fast": RetryPolicy(
        max_attempts=3,
        base_delay_seconds=10.0,
        backoff_multiplier=6.0,
        max_delay_seconds=600.0,
        key="fast",
    ),
}


def resolve_retry_policy(policy_key: str | None) -> RetryPolicy:
    """Resolve a policy by registry key; ``None``/unknown → the default policy.

    Unknown keys degrade to the DEFAULT policy (never a hard failure): a
    typo'd key must not kill the execution path — the default (1/5/15, max 3)
    is the frozen safe baseline.
    """
    if policy_key is None:
        return RETRY_POLICIES[DEFAULT_RETRY_POLICY_KEY]
    return RETRY_POLICIES.get(policy_key, RETRY_POLICIES[DEFAULT_RETRY_POLICY_KEY])


def default_retry_policy() -> RetryPolicy:
    """The frozen default policy (R1: 1/5/15 min, max 3 attempts)."""
    return RETRY_POLICIES[DEFAULT_RETRY_POLICY_KEY]
