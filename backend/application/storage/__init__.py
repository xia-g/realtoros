"""Application/infrastructure storage boundary (S3-01).

This package defines the *contract-only* storage layer:

- ``StorageReference`` — frozen value object describing where a binary object
  lives (provider/bucket/key/version/checksum/size/mime), per FD-01.
- ``ObjectStoragePort`` — provider-neutral async Protocol, per FD-07 (no authz
  in the adapter; org_id is passed but not validated here).
- ``StorageError`` hierarchy — application-level storage errors (FD-05/03/04).

This module introduces **NO runtime behavior**: no adapters, no MinIO/boto3,
no credentials, no filesystem access, no DI wiring, no migrations. It is the
app/infra boundary value model + port, not a domain entity (FD-09).
"""

from backend.application.storage.errors import (
    IntegrityError,
    InvalidStorageReference,
    ObjectNotFound,
    StorageError,
    StorageUnavailable,
    UploadFailed,
)
from backend.application.storage.port import ObjectStoragePort
from backend.application.storage.reference import (
    StorageObjectSummary,
    StorageReference,
)

__all__ = [
    # Value objects
    "StorageReference",
    "StorageObjectSummary",
    # Port
    "ObjectStoragePort",
    # Errors
    "StorageError",
    "StorageUnavailable",
    "UploadFailed",
    "ObjectNotFound",
    "IntegrityError",
    "InvalidStorageReference",
]
