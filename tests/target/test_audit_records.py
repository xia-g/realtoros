"""Automated tests for audit trail schema, quarterly partitioning, constraints and immutability."""
import pytest
from uuid import uuid4
from datetime import datetime, timezone
from backend.platform.audit.models import AuditRecordEntry
from backend.platform.audit.recorder import AuditRecorder
from backend.platform.session.context import TenantContext


def test_audit_record_quarterly_partitioning():
    """Verify canonical quarterly partition name formatting per C09 §4.2."""
    dates_and_expected = [
        (datetime(2026, 1, 15, tzinfo=timezone.utc), "audit.audit_records_y2026_q1"),
        (datetime(2026, 3, 31, tzinfo=timezone.utc), "audit.audit_records_y2026_q1"),
        (datetime(2026, 4, 1, tzinfo=timezone.utc), "audit.audit_records_y2026_q2"),
        (datetime(2026, 7, 20, tzinfo=timezone.utc), "audit.audit_records_y2026_q3"),
        (datetime(2026, 11, 22, tzinfo=timezone.utc), "audit.audit_records_y2026_q4"),
        (datetime(2026, 12, 31, tzinfo=timezone.utc), "audit.audit_records_y2026_q4"),
    ]
    for dt, expected_partition in dates_and_expected:
        entry = AuditRecordEntry(
            tenant_id=uuid4(),
            recorded_at=dt,
            table_name="deals",
            action="INSERT",
            actor_type="USER",
            actor_user_id=uuid4(),
        )
        assert entry.partition_name == expected_partition


def test_ck_audit_action_type_constraint():
    """Verify ck_audit_action_type allows ONLY 'INSERT', 'UPDATE', 'DELETE'."""
    tid = uuid4()
    uid = uuid4()

    # Valid actions
    for action in ("INSERT", "UPDATE", "DELETE"):
        entry = AuditRecordEntry(
            tenant_id=tid,
            table_name="deals",
            action=action,
            actor_type="USER",
            actor_user_id=uid,
        )
        entry.validate_constraints()  # Must not raise

    # Invalid actions must raise
    for bad_action in ("SELECT", "TRUNCATE", "DROP", "ALTER", "CREATE"):
        bad_entry = AuditRecordEntry(
            tenant_id=tid,
            table_name="deals",
            action=bad_action,
            actor_type="USER",
            actor_user_id=uid,
        )
        with pytest.raises(ValueError, match="Invalid audit action"):
            bad_entry.validate_constraints()


def test_ck_audit_actor_attribution_constraint():
    """Verify ck_audit_actor_attribution enforces USER vs SERVICE attribution rules."""
    tid = uuid4()
    uid = uuid4()

    # Valid USER attribution
    user_entry = AuditRecordEntry(
        tenant_id=tid,
        table_name="clients",
        action="INSERT",
        actor_type="USER",
        actor_user_id=uid,
        actor_service_id=None,
    )
    user_entry.validate_constraints()

    # Invalid USER: missing actor_user_id
    bad_user = AuditRecordEntry(
        tenant_id=tid,
        table_name="clients",
        action="INSERT",
        actor_type="USER",
        actor_user_id=None,
        actor_service_id=None,
    )
    with pytest.raises(ValueError, match="requires actor_user_id"):
        bad_user.validate_constraints()

    # Invalid USER: has actor_service_id
    bad_user_service = AuditRecordEntry(
        tenant_id=tid,
        table_name="clients",
        action="INSERT",
        actor_type="USER",
        actor_user_id=uid,
        actor_service_id="crm-sync",
    )
    with pytest.raises(ValueError, match="NULL actor_service_id"):
        bad_user_service.validate_constraints()

    # Valid SERVICE attribution
    service_entry = AuditRecordEntry(
        tenant_id=tid,
        table_name="deals",
        action="UPDATE",
        actor_type="SERVICE",
        actor_user_id=None,
        actor_service_id="workflow-engine",
    )
    service_entry.validate_constraints()

    # Invalid SERVICE: has actor_user_id
    bad_service = AuditRecordEntry(
        tenant_id=tid,
        table_name="deals",
        action="UPDATE",
        actor_type="SERVICE",
        actor_user_id=uid,
        actor_service_id="workflow-engine",
    )
    with pytest.raises(ValueError, match="NULL actor_user_id"):
        bad_service.validate_constraints()


@pytest.mark.asyncio
async def test_audit_recorder_and_context_recording():
    """Verify structured audit logging from active context."""
    recorder = AuditRecorder()
    tid = uuid4()
    uid = uuid4()
    ctx = TenantContext(tenant_id=tid, user_id=uid, actor_type="USER")

    entry = await recorder.record_from_context(
        ctx=ctx,
        table_name="properties",
        record_id=uuid4(),
        action="INSERT",
        after_state={"address": "ул. Тверская, д. 1"},
    )
    assert entry.action == "INSERT"
    assert entry.actor_type == "USER"
    assert entry.actor_user_id == uid
    assert len(recorder._records) == 1
