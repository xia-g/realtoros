"""Unit tests for Accounting Worker Configuration and Hardening (Phase 4 / P4-04)."""

import pytest
from unittest.mock import AsyncMock, patch

from backend.config import Settings


def test_accounting_worker_config_defaults():
    """Verify default values for accounting worker subsystem including pool configuration."""
    cfg = Settings()
    assert cfg.ACCOUNTING_WORKERS_ENABLED is False
    assert cfg.ACCOUNTING_WORKERS_ROLE == "competing"
    assert cfg.ACCOUNTING_WORKERS_POLL_INTERVAL_SEC == 5.0
    assert cfg.ACCOUNTING_WORKERS_RETRY_INTERVAL_SEC == 30.0
    assert cfg.ACCOUNTING_WORKERS_STALE_LEASE_INTERVAL_SEC == 60.0
    assert cfg.ACCOUNTING_WORKERS_BATCH_SIZE == 50
    assert cfg.ACCOUNTING_WORKERS_DRAIN_ENABLED is True
    assert cfg.ACCOUNTING_WORKERS_MAX_DRAIN_CYCLES == 10
    assert cfg.ACCOUNTING_WORKERS_SHUTDOWN_TIMEOUT_SEC == 10.0
    assert cfg.ACCOUNTING_WORKERS_MAX_CRASH_RESTARTS == 5
    assert cfg.ACCOUNTING_WORKERS_CRASH_WINDOW_SEC == 300.0
    assert cfg.ACCOUNTING_WORKERS_DB_POOL_MIN_SIZE == 2
    assert cfg.ACCOUNTING_WORKERS_DB_POOL_MAX_SIZE == 10

    # Default configuration must validate cleanly
    cfg.validate_accounting_worker_config()


def test_accounting_runtime_surface_off_by_default():
    """Owner decision D-1..D-7 (2026-12-02): accounting stays inactive.

    The HTTP routers are mounted, but nothing may run them: no worker, no
    event bridge, and no runtime grants. Turning either flag on is a separate
    Owner-approved change together with the grants.
    """
    cfg = Settings()
    assert cfg.ACCOUNTING_WORKERS_ENABLED is False
    assert cfg.ACCOUNTING_EVENT_INTEGRATION_ENABLED is False


def test_accounting_worker_config_retry_bounds():
    """Verify validation boundaries for ACCOUNTING_WORKERS_RETRY_INTERVAL_SEC (1.0s to 300.0s)."""
    with pytest.raises(ValueError, match="ACCOUNTING_WORKERS_RETRY_INTERVAL_SEC must be between 1.0s and 300.0s"):
        Settings(ACCOUNTING_WORKERS_RETRY_INTERVAL_SEC=0.9).validate_accounting_worker_config()

    with pytest.raises(ValueError, match="ACCOUNTING_WORKERS_RETRY_INTERVAL_SEC must be between 1.0s and 300.0s"):
        Settings(ACCOUNTING_WORKERS_RETRY_INTERVAL_SEC=300.1).validate_accounting_worker_config()

    # Valid boundaries
    Settings(ACCOUNTING_WORKERS_RETRY_INTERVAL_SEC=1.0).validate_accounting_worker_config()
    Settings(ACCOUNTING_WORKERS_RETRY_INTERVAL_SEC=300.0).validate_accounting_worker_config()


def test_accounting_worker_config_stale_lease_bounds():
    """Verify validation boundaries for ACCOUNTING_WORKERS_STALE_LEASE_INTERVAL_SEC."""
    with pytest.raises(ValueError, match="ACCOUNTING_WORKERS_STALE_LEASE_INTERVAL_SEC must be between 5.0s and 600.0s"):
        Settings(ACCOUNTING_WORKERS_STALE_LEASE_INTERVAL_SEC=4.9).validate_accounting_worker_config()

    with pytest.raises(ValueError, match="ACCOUNTING_WORKERS_STALE_LEASE_INTERVAL_SEC must not exceed default lease duration"):
        Settings(ACCOUNTING_WORKERS_STALE_LEASE_INTERVAL_SEC=300.1).validate_accounting_worker_config()

    # Valid boundaries
    Settings(ACCOUNTING_WORKERS_STALE_LEASE_INTERVAL_SEC=5.0).validate_accounting_worker_config()
    Settings(ACCOUNTING_WORKERS_STALE_LEASE_INTERVAL_SEC=300.0).validate_accounting_worker_config()


def test_accounting_worker_config_db_pool_bounds():
    """Verify validation boundaries for worker DB pool sizing."""
    # Min size bounds (1 to 10)
    with pytest.raises(ValueError, match="ACCOUNTING_WORKERS_DB_POOL_MIN_SIZE must be between 1 and 10"):
        Settings(ACCOUNTING_WORKERS_DB_POOL_MIN_SIZE=0).validate_accounting_worker_config()

    with pytest.raises(ValueError, match="ACCOUNTING_WORKERS_DB_POOL_MIN_SIZE must be between 1 and 10"):
        Settings(ACCOUNTING_WORKERS_DB_POOL_MIN_SIZE=11).validate_accounting_worker_config()

    # Max size bounds (2 to 50)
    with pytest.raises(ValueError, match="ACCOUNTING_WORKERS_DB_POOL_MAX_SIZE must be between 2 and 50"):
        Settings(ACCOUNTING_WORKERS_DB_POOL_MAX_SIZE=1).validate_accounting_worker_config()

    with pytest.raises(ValueError, match="ACCOUNTING_WORKERS_DB_POOL_MAX_SIZE must be between 2 and 50"):
        Settings(ACCOUNTING_WORKERS_DB_POOL_MAX_SIZE=51).validate_accounting_worker_config()

    # Min size cannot exceed max size
    with pytest.raises(ValueError, match="must not exceed ACCOUNTING_WORKERS_DB_POOL_MAX_SIZE"):
        Settings(
            ACCOUNTING_WORKERS_DB_POOL_MIN_SIZE=8,
            ACCOUNTING_WORKERS_DB_POOL_MAX_SIZE=5,
        ).validate_accounting_worker_config()


@pytest.mark.asyncio
async def test_reprocess_manually_resets_attempts():
    """Verify dead_letter.reprocess_manually passes reset_attempts=True to transition_state."""
    from backend.accounting.orchestrator.dead_letter import reprocess_manually
    from backend.accounting.models.enums import ProcessingState
    from unittest.mock import AsyncMock, patch, MagicMock

    # Mock the entire pool and connection chain
    mock_conn = AsyncMock()
    mock_conn.fetchrow.return_value = {"id": "event-test-123"}  # Event exists and matches scope
    mock_pool = MagicMock()
    mock_pool.acquire.return_value.__aenter__.return_value = mock_conn

    with patch("backend.accounting.orchestrator.dead_letter.get_pool", return_value=mock_pool):
        with patch("backend.accounting.orchestrator.event_dispatcher.transition_state", new_callable=AsyncMock) as mock_ts:
            mock_ts.return_value = True
            result = await reprocess_manually("event-test-123")
            assert result is True
            mock_ts.assert_awaited_once_with(
                "event-test-123",
                ProcessingState.NEW,
                clear_decision=True,
                reset_attempts=True,
            )
