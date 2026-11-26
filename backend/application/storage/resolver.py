"""Storage reference resolver for S3-05 OCR/read-path integration.

This module resolves StorageReference objects from persisted document metadata,
enforcing the split-column canonical storage identity (FD-01) and legacy
fallback semantics (FD-05, FD-10).

Resolver rules:
- S3 persisted rows: use explicit fields (storage_provider=s3, storage_bucket, 
  storage_key, storage_version_id, checksum_sha256, size_bytes, mime_type)
  — storage_uri is NOT canonical (FD-01)
- Legacy local rows: storage_provider=local + existing storage_uri (legacy 
  fallback only)
- Never parse s3://, file://, or absolute paths in OCR code
- Return InvalidStorageReference for malformed/missing metadata
"""

from __future__ import annotations

from backend.application.storage.reference import StorageReference
from backend.application.storage.errors import InvalidStorageReference
from backend.services.document_lifecycle import Document


def resolve_storage_reference(doc: Document) -> StorageReference:
    """Resolve StorageReference from persisted document metadata.
    
    Args:
        doc: Document with persisted storage metadata
        
    Returns:
        StorageReference for the document's binary object
        
    Raises:
        InvalidStorageReference: For malformed/missing metadata or unknown provider
        
    Rules:
        - S3 rows: use explicit fields, ignore storage_uri (FD-01)
        - Legacy local rows: storage_provider=local + storage_uri (fallback only)
        - Never parse s3://, file://, or absolute paths
        - Legacy fallback based on identity (provider=local), not infrastructure failure
    """
    # Handle S3 persisted objects (canonical identity, FD-01)
    if doc.storage_provider == "s3":
        if not doc.storage_bucket or not doc.storage_key:
            raise InvalidStorageReference(
                "S3 document requires storage_bucket and storage_key",
                reason="missing_s3_fields"
            )
        
        return StorageReference.from_s3(
            bucket=doc.storage_bucket,
            key=doc.storage_key,
            version_id=doc.storage_version_id,
            checksum_sha256=doc.checksum_sha256,
            size_bytes=doc.size_bytes,
            mime_type=doc.mime_type,
        )
    
    # Handle legacy local objects (fallback only, FD-05, FD-10)
    elif doc.storage_provider == "local":
        if not doc.storage_uri:
            raise InvalidStorageReference(
                "Local document requires storage_uri",
                reason="missing_local_uri"
            )
        
        return StorageReference.from_local(
            legacy_uri=doc.storage_uri
        )
    
    # Handle unknown/missing provider
    else:
        # Default to legacy if provider is None (pre-S3 rows)
        if doc.storage_provider is None:
            if doc.storage_uri:
                return StorageReference.from_local(
                    legacy_uri=doc.storage_uri
                )
            else:
                raise InvalidStorageReference(
                    "Document has no storage provider and no storage_uri",
                    reason="no_storage_identity"
                )
        
        # Explicit unknown provider
        raise InvalidStorageReference(
            f"Unknown storage provider: {doc.storage_provider}",
            reason="unknown_provider"
        )


def resolve_storage_reference_with_fallback(
    doc: Document, 
    legacy_fallback_enabled: bool = True
) -> StorageReference:
    """Resolve StorageReference with legacy fallback control (FD-10).
    
    Args:
        doc: Document with persisted storage metadata
        legacy_fallback_enabled: Whether to allow legacy local fallback
        
    Returns:
        StorageReference for the document's binary object
        
    Raises:
        InvalidStorageReference: For malformed/missing metadata, unknown provider,
                               or when legacy fallback is disabled but required
    """
    try:
        # Try to resolve normally
        return resolve_storage_reference(doc)
    except InvalidStorageReference as e:
        # If legacy fallback is enabled and we have a legacy URI, try local
        if (legacy_fallback_enabled and 
            doc.storage_provider is None and 
            doc.storage_uri):
            return StorageReference.from_local(
                legacy_uri=doc.storage_uri
            )
        
        # Re-raise the original error (no fallback applied)
        raise e