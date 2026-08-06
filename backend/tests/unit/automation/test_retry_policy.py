"""Unit tests — RetryPolicy + policy registry (S6 part 2, freeze R1 / plan §7.3).

Covers:
- should_retry: attempts-left gate AND classification allowlist (NOT every
  failure is retryable — invalid_payload is never retried).
- retry_delay / next_retry_at: frozen 60 → 300 → 900 s (capped) sequence,
  UTC requirement (I18).
- deterministic jitter: same execution_key seed → same delay; offset bounded.
- resolve_retry_policy: None/unknown keys degrade to the DEFAULT policy
  (never a hard failure); registry keys resolve.
- policy construction validation.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from backend.services.automation.domain.failure import FailureClassification
from backend.services.automation.domain.primitives import UtcValidationError
from backend.services.automation.domain.retry_policy import (
    DEFAULT_MAX_ATTEMPTS,
    RETRY_POLICIES,
    RetryPolicy,
    default_retry_policy,
    resolve_retry_policy,
)

NOW = datetime(2026, 8, 6, 12, 0, 0, tzinfo=timezone.utc)


class TestShouldRetry:
    def test_retryable_classification_with_attempts_left(self) -> None:
        policy = default_retry_policy()
        assert policy.should_retry(1, FailureClassification.TRANSIENT_DATABASE) is True
        assert policy.should_retry(2, FailureClassification.TIMEOUT) is True
        assert policy.should_retry(1, FailureClassification.RATE_LIMITED) is True

    def test_non_retryable_classification_never_retried(self) -> None:
        """Allowlist backstop (R2): poison classes are NOT retried even with attempts left."""
        policy = default_retry_policy()
        assert policy.should_retry(1, FailureClassification.INVALID_PAYLOAD) is False
        assert policy.should_retry(1, FailureClassification.ORGANIZATION_MISMATCH) is False
        assert policy.should_retry(1, FailureClassification.UNKNOWN) is False

    def test_attempts_exhausted_not_retried(self) -> None:
        """R1: max 3 → the 3rd failure is exhausted (no 4th attempt)."""
        policy = default_retry_policy()
        assert policy.should_retry(3, FailureClassification.TRANSIENT_DATABASE) is False
        assert policy.has_attempts_left(3) is False
        assert policy.has_attempts_left(1) is True
        assert policy.has_attempts_left(2) is True

    def test_none_classification_not_retried(self) -> None:
        assert default_retry_policy().should_retry(1, None) is False

    def test_str_classification_accepted(self) -> None:
        assert default_retry_policy().should_retry(1, "transient_database") is True
        assert default_retry_policy().should_retry(1, "invalid_payload") is False

    def test_max_attempts_default_is_three(self) -> None:
        assert DEFAULT_MAX_ATTEMPTS == 3
        assert default_retry_policy().max_attempts == 3


class TestBackoffMath:
    def test_frozen_sequence_60_300_900(self) -> None:
        """R1 table: 1 min → 5 min → 15 min (capped at max_delay)."""
        policy = default_retry_policy()
        assert policy.retry_delay(1) == timedelta(seconds=60)
        assert policy.retry_delay(2) == timedelta(seconds=300)
        assert policy.retry_delay(3) == timedelta(seconds=900)
        assert policy.retry_delay(4) == timedelta(seconds=900)  # capped

    def test_next_retry_at_is_failed_at_plus_delay(self) -> None:
        policy = default_retry_policy()
        assert policy.next_retry_at(NOW, 1) == NOW + timedelta(seconds=60)
        assert policy.next_retry_at(NOW, 2) == NOW + timedelta(seconds=300)

    def test_naive_failed_at_rejected(self) -> None:
        with pytest.raises(UtcValidationError):
            default_retry_policy().next_retry_at(datetime(2026, 8, 6, 12, 0), 1)

    def test_attempt_below_one_rejected(self) -> None:
        with pytest.raises(ValueError):
            default_retry_policy().retry_delay(0)

    def test_custom_policy_math(self) -> None:
        policy = RetryPolicy(
            max_attempts=5,
            base_delay_seconds=10.0,
            backoff_multiplier=2.0,
            max_delay_seconds=100.0,
        )
        assert policy.retry_delay(1) == timedelta(seconds=10)
        assert policy.retry_delay(2) == timedelta(seconds=20)
        assert policy.retry_delay(3) == timedelta(seconds=40)
        assert policy.retry_delay(4) == timedelta(seconds=80)
        assert policy.retry_delay(5) == timedelta(seconds=100)  # capped


class TestDeterministicJitter:
    def test_same_seed_same_delay(self) -> None:
        policy = RetryPolicy(jitter_seconds=30.0)
        a = policy.next_retry_at(NOW, 1, jitter_seed="reminder:send:abc#1")
        b = policy.next_retry_at(NOW, 1, jitter_seed="reminder:send:abc#1")
        assert a == b  # deterministic across calls (T5)

    def test_jitter_bounded_within_window(self) -> None:
        policy = RetryPolicy(jitter_seconds=30.0)
        for attempt in (1, 2, 3):
            retry_at = policy.next_retry_at(NOW, attempt, jitter_seed=f"job:key#{attempt}")
            delta = retry_at - (NOW + policy.retry_delay(attempt, jitter_seed=None))
            assert timedelta(0) <= delta < timedelta(seconds=30)

    def test_no_jitter_by_default(self) -> None:
        """Default policy has jitter_seconds=0 → delay is exactly the backoff."""
        policy = default_retry_policy()
        assert policy.jitter_seconds == 0
        assert policy.next_retry_at(NOW, 1, jitter_seed="k#1") == NOW + timedelta(seconds=60)

    def test_stable_across_processes_fnv(self) -> None:
        """The jitter is FNV-1a over the seed — NOT Python's randomized hash."""
        policy = RetryPolicy(jitter_seconds=100.0)
        seed = "escalation:deal-1:stage:2:evt-9"
        v1 = policy._deterministic_jitter(seed)
        v2 = policy._deterministic_jitter(seed)
        assert v1 == v2
        assert 0.0 <= v1 < 100.0


class TestPolicyRegistry:
    def test_default_resolved_for_none(self) -> None:
        assert resolve_retry_policy(None) is RETRY_POLICIES["default"]

    def test_unknown_key_falls_back_to_default(self) -> None:
        """A typo'd key must not kill the execution path — default is the safe baseline."""
        assert resolve_retry_policy("typo_key") is RETRY_POLICIES["default"]

    def test_registered_keys_resolve(self) -> None:
        fast = resolve_retry_policy("fast")
        assert fast.key == "fast"
        assert fast is RETRY_POLICIES["fast"]
        assert resolve_retry_policy("default").key == "default"

    def test_fast_policy_shape(self) -> None:
        fast = RETRY_POLICIES["fast"]
        assert fast.max_attempts == 3
        assert fast.retry_delay(1) == timedelta(seconds=10)
        assert fast.retry_delay(2) == timedelta(seconds=60)
        assert fast.retry_delay(3) == timedelta(seconds=360)
        assert fast.retry_delay(4) == timedelta(seconds=600)  # capped


class TestPolicyValidation:
    def test_max_attempts_below_one_rejected(self) -> None:
        with pytest.raises(ValueError):
            RetryPolicy(max_attempts=0)

    def test_multiplier_not_above_one_rejected(self) -> None:
        with pytest.raises(ValueError):
            RetryPolicy(backoff_multiplier=1.0)
        with pytest.raises(ValueError):
            RetryPolicy(backoff_multiplier=0.5)

    def test_negative_jitter_rejected(self) -> None:
        with pytest.raises(ValueError):
            RetryPolicy(jitter_seconds=-1.0)
