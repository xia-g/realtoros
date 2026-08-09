"""B5 ND2 — notification delivery persistence: parent delivery columns +
child `notification_delivery_attempts` table (additive, Notification-owned).

Revision ID: 057_notification_delivery
Revises: 056_notification_request_fields
Create Date: 2026-08-07

Why this migration exists (ND1 decision A2/B, docs/epics/program-b/
b5-business-automation/nd1-delivery-audit.md §3/§4): the delivery runtime
contract needs (a) minimal delivery state on the durable request row and
(b) a one-row-per-attempt delivery ledger. Architecture decision **B** —
child table `notification_delivery_attempts` (public schema, Notification
domain, NOT automation) mirroring the S6 claiming pattern (055):
`automation_job_executions` proved claim_token UNIQUE + lease fields +
partial indexes; the delivery attempt is the same pattern applied to
notification delivery.

Parent `notifications` (+4 additive NULLABLE columns — legacy writers
(3 consumers + NotificationService + E11) only touch pre-057 columns, so
additive NULLABLE does not break them; existing rows stay NULL):

- `next_attempt_at TIMESTAMPTZ NULL` — due-delivery scan (pending = due
  now; retryable_failed = due when next_attempt_at <= now) (ND1 §4.1 #1).
- `delivered_at TIMESTAMPTZ NULL` — confirmed delivery (sync only; legacy
  `sent_at` stays overloaded and untouched) (ND1 §4.1 #2).
- `failure_classification VARCHAR(40) NULL` + `last_error VARCHAR(500) NULL`
  — sanitized mirror of the last attempt (ops visibility without a join,
  055 error_summary pattern) (ND1 §4.1 #3).
- partial index `ix_notifications_due_delivery ON notifications
  (organization_id, next_attempt_at) WHERE status IN ('pending',
  'retryable_failed') AND next_attempt_at IS NOT NULL` — due-delivery scan
  backstop; legacy rows (status outside the set) invisible (ND1 §4.1 #4).
  `AND next_attempt_at IS NOT NULL` keeps never-attempted pending rows out
  of the index (they are due immediately by the NULL semantics).

Child `notification_delivery_attempts` (one row per delivery attempt):
- `id` uuid PK `gen_random_uuid()`; `notification_id` FK → notifications.id
  ON DELETE CASCADE; `organization_id` uuid NULL — org snapshot mirror of
  the parent (org-scoped scans, I28; legacy non-org rows never claimed).
- `attempt_number` int NOT NULL — 1-based; UNIQUE(notification_id,
  attempt_number) is the idempotent-claim backstop (ND1 §3.3 #3, mirror
  UNIQUE(job_key, attempt) ID2).
- `status` varchar(20) NOT NULL — CLAIMED/SENDING/SENT/DELIVERED/
  RETRYABLE_FAILED/PERMANENTLY_FAILED/CANCELLED (ND1 §4.1; NO CHECK —
  canonical set documented, legacy compat as on the parent).
- claim lease: `claim_token` varchar(36) NULL + partial UNIQUE WHERE
  NOT NULL (055 pattern), `claimed_by` varchar(64), `claimed_at`,
  `claim_expires_at` timestamptz.
- provider/metadata: `provider_type` varchar(30), `provider_message_id`
  varchar(255) (safe idempotent key), `failure_classification` varchar(40),
  `last_error` varchar(500) (sanitized).
- lifecycle: `attempted_at`, `completed_at` timestamptz (I18 UTC),
  `causation_id`/`correlation_id` varchar(255) (I4 traceability snapshot).
- indexes: `(notification_id)`; org-scoped `(organization_id, status)`;
  partial `(claim_expires_at) WHERE status IN ('CLAIMED','SENDING')`
  (recovery scan, 055 mirror).

Deliberately NOT added (ND1 §4.1): `recipient_type` (v1 single form
`user_id`), parent claim_* (claim is per-attempt), parent `attempt_count`
(derivable from the child), parent `provider_message_id` (per-attempt),
status CHECK (canonical set documented; CHECK comes with an enum later).

Compatibility: 052/056 are NOT rewritten — their columns/indexes/FK stay
as applied. Downgrade (057 → 056) drops the added surface GUARDED: it
refuses when the child table holds rows (documented data-loss caveat,
ND1 §4.2).

Idempotent (remediation pattern 044/048/052): column/index/table creation
is guarded by inspector checks — safe to re-run on partially-applied
databases.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "057_notification_delivery"
down_revision: Union[str, Sequence[str], None] = "056_notification_request_fields"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

#: The 4 additive parent delivery columns (ND1 §4.1 #1–#3) — name → type.
#: All NULLABLE; legacy rows keep NULL; legacy writers unaffected.
NOTIFICATION_DELIVERY_COLUMNS: dict[str, sa.types.TypeEngine] = {
    "next_attempt_at": sa.DateTime(timezone=True),
    "delivered_at": sa.DateTime(timezone=True),
    "failure_classification": sa.String(40),
    "last_error": sa.String(500),
}

#: Partial due-delivery index predicate (ND1 §4.1 #4): physical status
#: values (``pending`` = requested, legacy E11 canonical) + non-NULL
#: next_attempt_at (never-attempted pending rows are due by NULL semantics
#: and stay out of the index).
DUE_DELIVERY_INDEX = "ix_notifications_due_delivery"
DUE_DELIVERY_WHERE = "status IN ('pending', 'retryable_failed') AND next_attempt_at IS NOT NULL"

#: Child table (ND1 §4.1 — decision B).
ATTEMPTS_TABLE = "notification_delivery_attempts"

#: Child-table statuses that hold an active claim (recovery scan target).
ACTIVE_CLAIM_STATUSES = ("CLAIMED", "SENDING")

#: Constraint/index names (stable — referenced by downgrade + tests).
UQ_ATTEMPT = "uq_notification_delivery_attempts_notification_attempt"
UQ_CLAIM_TOKEN = "uq_notification_delivery_attempts_claim_token"
IX_ATTEMPT_NOTIFICATION = "ix_notification_delivery_attempts_notification_id"
IX_ATTEMPT_ORG_STATUS = "ix_notification_delivery_attempts_org_status"
IX_ATTEMPT_CLAIM_EXPIRES = "ix_notification_delivery_attempts_claim_expires_at"


def _column_names(bind) -> set[str]:
    return {c["name"] for c in sa.inspect(bind).get_columns("notifications")}


def _index_names(bind) -> set[str]:
    return {i["name"] for i in sa.inspect(bind).get_indexes("notifications")}


def _table_names(bind) -> set[str]:
    return set(sa.inspect(bind).get_table_names())


def upgrade() -> None:
    bind = op.get_bind()

    # 1. Additive parent delivery columns (all NULLABLE — legacy rows NULL).
    existing = _column_names(bind)
    for name, col_type in NOTIFICATION_DELIVERY_COLUMNS.items():
        if name not in existing:
            op.add_column("notifications", sa.Column(name, col_type, nullable=True))

    # 2. Partial due-delivery index (ND1 §4.1 #4).
    if DUE_DELIVERY_INDEX not in _index_names(bind):
        op.create_index(
            DUE_DELIVERY_INDEX,
            "notifications",
            ["organization_id", "next_attempt_at"],
            postgresql_where=sa.text(DUE_DELIVERY_WHERE),
        )

    # 3. Child table (ND1 §4.1, decision B).
    tables = _table_names(bind)
    if ATTEMPTS_TABLE not in tables:
        op.create_table(
            ATTEMPTS_TABLE,
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
            sa.Column(
                "notification_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("notifications.id", ondelete="CASCADE"),
                nullable=False,
            ),
            # Org snapshot mirror of the parent (ND1 §4.1): org-scoped
            # scans (I28); legacy non-org rows are never claimed.
            sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column("attempt_number", sa.Integer(), nullable=False),
            sa.Column("status", sa.String(20), nullable=False),
            # Claim lease (055 pattern): uuid4 token + partial UNIQUE.
            sa.Column("claim_token", sa.String(36), nullable=True),
            sa.Column("claimed_by", sa.String(64), nullable=True),
            sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("claim_expires_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("provider_type", sa.String(30), nullable=True),
            sa.Column("provider_message_id", sa.String(255), nullable=True),
            sa.Column("failure_classification", sa.String(40), nullable=True),
            sa.Column("last_error", sa.String(500), nullable=True),
            sa.Column("attempted_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("causation_id", sa.String(255), nullable=True),
            sa.Column("correlation_id", sa.String(255), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.UniqueConstraint(
                "notification_id",
                "attempt_number",
                name=UQ_ATTEMPT,
            ),
            # uuid4 claim tokens are statistically unique; NULLs never
            # conflict (PG and SQLite both allow multiple NULLs in UNIQUE).
            sa.UniqueConstraint("claim_token", name=UQ_CLAIM_TOKEN),
            sa.Index(IX_ATTEMPT_NOTIFICATION, "notification_id"),
            sa.Index(IX_ATTEMPT_ORG_STATUS, "organization_id", "status"),
            sa.Index(
                IX_ATTEMPT_CLAIM_EXPIRES,
                "claim_expires_at",
                postgresql_where=sa.text("status IN ('CLAIMED', 'SENDING')"),
            ),
        )


def downgrade() -> None:
    bind = op.get_bind()

    # GUARDED (ND1 §4.2, documented data-loss caveat): refuse when the child
    # table holds worker rows — dropping the table would silently destroy
    # the delivery-attempt ledger.
    tables = _table_names(bind)
    if ATTEMPTS_TABLE in tables:
        attempt_rows = bind.execute(
            sa.text(f"SELECT count(*) FROM {ATTEMPTS_TABLE}")
        ).scalar_one()
        if attempt_rows > 0:
            raise RuntimeError(
                "Cannot downgrade 057 → 056: notification_delivery_attempts "
                f"has {attempt_rows} row(s); deliver/cancel or delete them "
                "first (ND1 §4.2 documented data-loss caveat)."
            )
        op.drop_table(ATTEMPTS_TABLE)

    indexes = _index_names(bind)
    if DUE_DELIVERY_INDEX in indexes:
        op.drop_index(DUE_DELIVERY_INDEX, table_name="notifications")

    columns = _column_names(bind)
    for name in NOTIFICATION_DELIVERY_COLUMNS:
        if name in columns:
            op.drop_column("notifications", name)
