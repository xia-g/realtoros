"""Idempotency cache store and payload verification."""
import hashlib
from typing import Dict, Any, Optional
from datetime import datetime, timezone


class IdempotencyRecord:
    def __init__(self, key: str, payload_hash: str, status: str = "IN_FLIGHT"):
        self.key = key
        self.payload_hash = payload_hash
        self.status = status  # 'IN_FLIGHT' | 'COMPLETED'
        self.response_status: Optional[int] = None
        self.response_body: Optional[Any] = None
        self.created_at: datetime = datetime.now(timezone.utc)


class IdempotencyStore:
    """Store for tracking idempotency keys, detecting payload conflicts, and caching responses."""

    def __init__(self):
        self._records: Dict[str, IdempotencyRecord] = {}

    @staticmethod
    def hash_payload(payload: Any) -> str:
        data = str(payload).encode("utf-8")
        return hashlib.sha256(data).hexdigest()

    def check_or_reserve(self, key: str, payload_hash: str) -> Optional[IdempotencyRecord]:
        """Check key status.
        
        Returns:
        - None if key is new (reserves it as IN_FLIGHT)
        - record if key exists
        Raises:
        - ValueError (422) if payload hash does not match previous request
        """
        if key in self._records:
            rec = self._records[key]
            if rec.payload_hash != payload_hash:
                raise ValueError("Idempotency key reused with different request payload.")
            return rec

        # Reserve new key
        self._records[key] = IdempotencyRecord(key=key, payload_hash=payload_hash, status="IN_FLIGHT")
        return None

    def complete(self, key: str, response_status: int, response_body: Any) -> None:
        """Mark idempotency record completed with cached response."""
        if key in self._records:
            rec = self._records[key]
            rec.status = "COMPLETED"
            rec.response_status = response_status
            rec.response_body = response_body
