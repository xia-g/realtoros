"""Failure classification for execution attempts (S6 part 2, plan §7 / freeze R1–R2).

Stdlib-only, no ORM/infra imports. Defines:

- ``FailureClassification`` — the CLOSED set of stable failure classes an
  execution handler (or the execution service) can attribute to a failed
  attempt. Persisted as ``automation_job_executions.error_type`` (migration
  055 maps ``failure_classification`` → ``error_type``) and carried on the
  ``execution.retry_scheduled`` / ``execution.permanently_failed`` events.
- ``RETRYABLE_FAILURE_CLASSIFICATIONS`` — the allowlist of classes that MAY
  be retried (freeze R1: backoff 1/5/15 min, max 3). NOT every failure is
  retryable: payload/data/authorization failures cannot fix themselves and
  must go straight to the poison path (R2 → DLQ). The retry policy also
  enforces this allowlist as a backstop (``RetryPolicy.is_retryable``).
- ``HandlerFailure`` — the exception handlers raise to attribute a failure:
  classification + stable error code + SANITIZED summary (no secrets /
  sensitive payload in error fields — see ``sanitize_error_summary``).
- ``sanitize_error_summary`` — truncation/normalization applied to every
  error field the execution service persists or emits.

Mapping (stable, NOT everything retryable):

- retryable:    transient_database, transient_dependency, timeout,
                rate_limited, concurrency_conflict
- permanent:    invalid_payload, invariant_violation, missing_source,
                organization_mismatch, unauthorized_or_ineligible,
                permanent_dependency_rejection, unknown (poison, R2)
"""

from __future__ import annotations

from enum import StrEnum


class FailureClassification(StrEnum):
    """Stable failure classes for execution attempts (S6 part 2).

    Values are persisted verbatim (``error_type``) — treat as frozen.
    """

    #: Transient database failure (lock contention, deadlock victim,
    #: connection drop, …) — retryable.
    TRANSIENT_DATABASE = "transient_database"
    #: Transient dependency failure (notification writer down, outbox
    #: unavailable, …) — retryable.
    TRANSIENT_DEPENDENCY = "transient_dependency"
    #: Operation exceeded its time budget — retryable.
    TIMEOUT = "timeout"
    #: Dependency rate-limited / throttled — retryable (backoff helps).
    RATE_LIMITED = "rate_limited"
    #: Optimistic-concurrency conflict (CAS lost) — retryable.
    CONCURRENCY_CONFLICT = "concurrency_conflict"
    #: The work payload / descriptor is malformed or unparseable — permanent.
    INVALID_PAYLOAD = "invalid_payload"
    #: A domain invariant was violated (state machine contradiction) — permanent.
    INVARIANT_VIOLATION = "invariant_violation"
    #: The source aggregate (reminder/escalation) no longer exists — permanent.
    MISSING_SOURCE = "missing_source"
    #: Org snapshot mismatch / org-less work for an org-scoped action — permanent.
    ORGANIZATION_MISMATCH = "organization_mismatch"
    #: Actor/recipient ineligible or unauthorized — permanent.
    UNAUTHORIZED_OR_INELIGIBLE = "unauthorized_or_ineligible"
    #: Dependency rejected the call permanently (4xx-class business rejection) — permanent.
    PERMANENT_DEPENDENCY_REJECTION = "permanent_dependency_rejection"
    #: Unclassified failure (unexpected exception) — poison (R2), NOT retried.
    UNKNOWN = "unknown"


#: The retryable allowlist (freeze R1). A retryable_failure outcome whose
#: classification is NOT in this set is escalated to the permanent path.
RETRYABLE_FAILURE_CLASSIFICATIONS: frozenset[FailureClassification] = frozenset(
    {
        FailureClassification.TRANSIENT_DATABASE,
        FailureClassification.TRANSIENT_DEPENDENCY,
        FailureClassification.TIMEOUT,
        FailureClassification.RATE_LIMITED,
        FailureClassification.CONCURRENCY_CONFLICT,
    }
)

#: Permanent (non-retryable) classes — poison → ``permanently_failed`` → DLQ (R2).
PERMANENT_FAILURE_CLASSIFICATIONS: frozenset[FailureClassification] = frozenset(
    set(FailureClassification) - RETRYABLE_FAILURE_CLASSIFICATIONS
)


def is_retryable_classification(classification: FailureClassification | str | None) -> bool:
    """True when the classification is on the retryable allowlist (R1)."""
    if classification is None:
        return False
    if isinstance(classification, str):
        try:
            classification = FailureClassification(classification)
        except ValueError:
            return False
    return classification in RETRYABLE_FAILURE_CLASSIFICATIONS


#: Maximum length of a persisted/summarized error message (Text column; keep
#: summaries bounded and free of payload dumps).
MAX_ERROR_SUMMARY_LENGTH: int = 500


def sanitize_error_summary(summary: str | None, *, limit: int = MAX_ERROR_SUMMARY_LENGTH) -> str | None:
    """Sanitize an error summary before persisting/emitting (S6 part 2).

    - ``None`` stays ``None`` (no error field at all).
    - Empty/whitespace collapses to ``None``.
    - Truncated to ``limit`` chars (no unbounded payload dumps).
    - No secret scrubbing beyond truncation here: handlers MUST pass already
      sanitized summaries (never raw payloads / auth material); the service
      applies this as the final boundary.
    """
    if summary is None:
        return None
    summary = summary.strip()
    if not summary:
        return None
    if len(summary) > limit:
        summary = summary[: limit - 1].rstrip() + "…"
    return summary


class HandlerFailure(Exception):
    """Exception a handler raises to attribute a failed attempt (S6 part 2).

    The execution service converts it into a retryable or permanent outcome
    based on ``classification`` (allowlist, R1). ``summary`` MUST already be
    sanitized by the handler (no secrets / sensitive payloads — the service
    applies ``sanitize_error_summary`` as a final boundary).
    """

    def __init__(
        self,
        *,
        classification: FailureClassification,
        error_code: str | None = None,
        summary: str | None = None,
        error_type: str | None = None,
    ) -> None:
        if not isinstance(classification, FailureClassification):
            raise TypeError(
                f"HandlerFailure.classification must be a FailureClassification, got {classification!r}"
            )
        self.classification = classification
        self.error_code = error_code
        self.summary = sanitize_error_summary(summary)
        self.error_type = error_type or self.__class__.__name__
        message = f"[{classification.value}] {self.error_code or self.error_type}"
        if self.summary:
            message += f": {self.summary}"
        super().__init__(message)

    def to_outcome(self) -> "ExecutionOutcome":
        """Convert into the handler-outcome the service acknowledges with."""
        from backend.services.automation.domain.execution import (  # local import — no cycle at module load
            ExecutionOutcome,
            ExecutionOutcomeStatus,
        )

        status = (
            ExecutionOutcomeStatus.RETRYABLE_FAILURE
            if is_retryable_classification(self.classification)
            else ExecutionOutcomeStatus.PERMANENT_FAILURE
        )
        return ExecutionOutcome(
            status=status,
            failure_classification=self.classification,
            error_code=self.error_code,
            error_summary=self.summary,
            error_type=self.error_type,
        )
