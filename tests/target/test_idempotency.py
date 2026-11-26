"""Automated tests for request idempotency store and middleware verification."""
import pytest
from backend.platform.idempotency.store import IdempotencyStore


def test_idempotency_store_reservation_and_completion():
    """Verify idempotency key reservation, replay caching, and completion lifecycle."""
    store = IdempotencyStore()
    key = "idem-key-001"
    payload = {"deal_id": "123", "amount": 500000.0}
    payload_hash = store.hash_payload(payload)

    # 1. First request: key is new, reserves it as IN_FLIGHT
    rec = store.check_or_reserve(key, payload_hash)
    assert rec is None  # Reserved successfully

    # 2. Concurrent/duplicate in-flight check with same payload
    in_flight = store.check_or_reserve(key, payload_hash)
    assert in_flight is not None
    assert in_flight.status == "IN_FLIGHT"

    # 3. Complete request with response
    store.complete(key, 201, {"status": "created", "id": "123"})

    # 4. Subsequent replay check returns completed response
    completed = store.check_or_reserve(key, payload_hash)
    assert completed is not None
    assert completed.status == "COMPLETED"
    assert completed.response_status == 201
    assert completed.response_body == {"status": "created", "id": "123"}


def test_idempotency_payload_hash_conflict():
    """Verify reuse of idempotency key with conflicting payload raises 422 ValueError."""
    store = IdempotencyStore()
    key = "idem-key-conflict"
    payload1 = {"client_name": "Иван"}
    payload2 = {"client_name": "Петр"}  # Changed payload

    hash1 = store.hash_payload(payload1)
    hash2 = store.hash_payload(payload2)

    # Reserve with payload 1
    assert store.check_or_reserve(key, hash1) is None

    # Attempt with payload 2 must be rejected
    with pytest.raises(ValueError, match="Idempotency key reused with different request payload"):
        store.check_or_reserve(key, hash2)
