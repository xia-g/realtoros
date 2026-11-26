"""Shared UUID validation utilities for canary batch identifiers."""

from __future__ import annotations

import uuid
from typing import Optional


def validate_canary_batch_id(value: Optional[str]) -> Optional[uuid.UUID]:
    """
    Validate and convert a canary batch ID string to UUID.
    
    Args:
        value: String representation of UUID or None
        
    Returns:
        UUID object if valid, None if input is None/empty
        
    Raises:
        ValueError: If value is provided but not a valid UUID format
    """
    if value is None or value == "":
        return None
    
    try:
        return uuid.UUID(value)
    except ValueError:
        raise ValueError(
            f"Invalid canary_batch_id format: '{value}'. "
            f"Must be a valid UUID (e.g., '123e4567-e89b-12d3-a456-426614174000'). "
            f"Legacy formats like 'canary-20261119-001' are not accepted."
        )


def validate_canary_batch_id_str(value: Optional[str]) -> Optional[str]:
    """
    Validate a canary batch ID and return its canonical string representation.
    
    Args:
        value: String representation of UUID or None
        
    Returns:
        Canonical UUID string (lowercase with hyphens) if valid, None if input is None/empty
        
    Raises:
        ValueError: If value is provided but not a valid UUID format
    """
    uuid_obj = validate_canary_batch_id(value)
    return str(uuid_obj) if uuid_obj is not None else None


class CanaryBatchID:
    """
    Typed wrapper for canary batch identifiers.
    
    Ensures UUID validation at construction time and provides
    safe database parameter binding.
    """
    
    def __init__(self, value: Optional[str]) -> None:
        self._uuid = validate_canary_batch_id(value)
    
    @property
    def uuid(self) -> Optional[uuid.UUID]:
        """Return the validated UUID object."""
        return self._uuid
    
    @property
    def str(self) -> Optional[str]:
        """Return canonical string representation for DB parameters."""
        return str(self._uuid) if self._uuid is not None else None
    
    @property
    def is_set(self) -> bool:
        """Check if a batch ID was provided."""
        return self._uuid is not None
    
    def __eq__(self, other: object) -> bool:
        if isinstance(other, CanaryBatchID):
            return self._uuid == other._uuid
        if isinstance(other, uuid.UUID):
            return self._uuid == other
        if isinstance(other, str):
            try:
                return self._uuid == uuid.UUID(other)
            except ValueError:
                return False
        return False
    
    def __hash__(self) -> int:
        return hash(self._uuid)
    
    def __bool__(self) -> bool:
        return self.is_set
    
    def __repr__(self) -> str:
        return f"CanaryBatchID({self.str})"