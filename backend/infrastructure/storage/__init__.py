"""Infrastructure storage adapters (S3-02+).

This package holds *implementations* of the application ``ObjectStoragePort``
(see ``backend.application.storage``). It is a pure infrastructure boundary:

- NO domain logic (FD-09).
- NO authorization / tenant resolution — ``org_id`` is treated as
  upstream-trusted context (FD-07).
- NO runtime wiring: adapters defined here are NOT imported by any route,
  handler, ``documents.py``, ``ocr_step.py`` or ``document_lifecycle.py``.
  They are dormant primitives discovered only by unit tests and, eventually,
  a future DI composition root (S3-03+). ZERO production runtime behavior
  change.

S3-02 introduces ``LocalStorageAdapter`` only — a legacy read adapter with
fail-closed path security (allowlisted roots, traversal + symlink-escape
blocked). S3-03 introduces ``S3StorageAdapter`` (private-only generic S3/boto3).
Neither adapter is wired into any running route/handler — they are dormant
primitives discovered only by unit tests and, eventually, a future DI
composition root. ZERO production runtime behavior change.
"""

from backend.infrastructure.storage.local import LocalStorageAdapter
from backend.infrastructure.storage.s3 import S3StorageAdapter

__all__ = ["LocalStorageAdapter", "S3StorageAdapter"]
