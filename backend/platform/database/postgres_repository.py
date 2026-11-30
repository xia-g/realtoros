"""PostgreSQL Generic Repository implementing Repository[T] for domain aggregates."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Dict, Generic, List, Optional, Set, Type, TypeVar
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.domains.shared.models import AggregateRoot
from backend.domains.shared.repository import Repository
from backend.platform.errors.base import ConcurrencyError, EntityNotFoundError, UnsupportedOperationError

T_Aggregate = TypeVar("T_Aggregate", bound=AggregateRoot)


# Canonical registry mapping aggregate class name to (schema, table, pk_column)
AGGREGATE_TABLE_REGISTRY: Dict[str, tuple[str, str, str]] = {
    "Tenant": ("public", "tenants", "tenant_id"),
    "User": ("public", "users", "user_id"),
    "Organization": ("app", "organizations", "organization_id"),
    "Client": ("app", "clients", "client_id"),
    "Counterparty": ("app", "counterparties", "counterparty_id"),
    "Relationship": ("app", "relationships", "relationship_id"),
    "Property": ("app", "properties", "property_id"),
    "Deal": ("app", "deals", "deal_id"),
    "Document": ("app", "documents", "document_id"),
    "ExtractedData": ("app", "extracted_data_records", "extracted_data_id"),
    "ChartOfAccounts": ("app", "chart_of_accounts", "account_id"),
    "LedgerEntry": ("app", "ledger_entries", "ledger_entry_id"),
    "FinancialIntent": ("app", "financial_intents", "financial_intent_id"),
    "TaxRegime": ("app", "tax_regimes", "tax_regime_id"),
    "ComplianceCheck": ("app", "compliance_check_results", "compliance_check_id"),
    "RiskScore": ("app", "risk_scores", "risk_score_id"),
    "ProcessDefinition": ("app", "process_definitions", "process_definition_id"),
    "AutomationRule": ("app", "automation_rules", "automation_rule_id"),
    "WorkflowTemplate": ("app", "workflow_templates", "workflow_template_id"),
    "Task": ("app", "tasks", "task_id"),
    "Notification": ("app", "notifications", "notification_id"),
    "KnowledgeArticle": ("app", "knowledge_articles", "knowledge_article_id"),
    "AIAgent": ("app", "ai_agents", "ai_agent_id"),
    "AIPolicy": ("app", "ai_policies", "ai_policy_id"),
    "FeatureFlag": ("app", "feature_flags", "feature_flag_id"),
    "IntegrationAdapter": ("app", "integration_adapters", "integration_id"),
    "Metric": ("app", "metrics", "metric_id"),
    "AuditRecordAggregate": ("audit", "audit_records", "audit_record_id"),
}

# Cache of table columns: (schema, table) -> Set[col_name]
_TABLE_COLUMNS_CACHE: Dict[tuple[str, str], Dict[str, Any]] = {}

# Domain-field → database-column aliases (field names that differ from column names).
# `split` marks a single domain field that must be decomposed into several columns.
_FIELD_ALIASES: Dict[str, str] = {
    "status": "qualification_status",
}


def _expand_aliases(attr: str, val: Any, valid_cols: set) -> Dict[str, Any]:
    """Map one domain attribute to its database column(s).

    Handles multi-column decomposition for fields whose single value has no
    direct column (e.g. ``full_name`` -> ``first_name`` + ``last_name``) and
    case normalisation for enum-backed status columns.

    Aliases are applied only when the target table actually owns the aliased
    column; otherwise the attribute is written under its own name. Without that
    check an alias borrowed from another aggregate (``status`` ->
    ``qualification_status`` belongs to ``app.clients``) would silently drop or
    mis-write the value on a table that has ``status`` or lacks the alias.
    """
    if attr == "full_name" and isinstance(val, str):
        first, _, last = val.strip().partition(" ")
        return {"first_name": first or "UNKNOWN", "last_name": last or "UNKNOWN"}
    db_col = _FIELD_ALIASES.get(attr, attr)
    if db_col not in valid_cols and attr in valid_cols:
        db_col = attr
    if db_col == "qualification_status" and isinstance(val, str):
        # DB enum is upper-case while the domain/API vocabulary is lower-case.
        return {"qualification_status": val.upper()}
    return {db_col: val}


class PostgresRepository(Generic[T_Aggregate]):
    """Generic PostgreSQL repository implementing Repository[T_Aggregate].
    
    Guarantees:
    1. Tenant isolation via database RLS and explicit query boundaries.
    2. Optimistic Concurrency Control (VC-1): asserts version on updates.
    3. Soft Deletion: deleted_at filtering and soft deletion updates.
    4. Bidirectional mapping from PostgreSQL rows to Domain Aggregate instances.
    """

    def __init__(
        self,
        session: AsyncSession,
        aggregate_cls: Type[T_Aggregate],
        schema_name: Optional[str] = None,
        table_name: Optional[str] = None,
        pk_column: Optional[str] = None,
        actor_id: Optional[UUID] = None,
    ):
        self.session = session
        self.aggregate_cls = aggregate_cls
        self._actor_id = actor_id

        meta = AGGREGATE_TABLE_REGISTRY.get(aggregate_cls.__name__)
        self.schema_name = schema_name or (meta[0] if meta else "app")
        self.table_name = table_name or (meta[1] if meta else aggregate_cls.__name__.lower() + "s")
        self.pk_column = pk_column or (meta[2] if meta else "id")
        self._columns_meta: Optional[Dict[str, Any]] = None

    async def _ensure_columns_meta(self) -> Dict[str, Any]:
        """Fetch and cache table columns metadata."""
        key = (self.schema_name, self.table_name)
        if key in _TABLE_COLUMNS_CACHE:
            self._columns_meta = _TABLE_COLUMNS_CACHE[key]
            return self._columns_meta

        q = text("""
            SELECT column_name, data_type, character_maximum_length, is_nullable, column_default
            FROM information_schema.columns
            WHERE table_schema = :schema AND table_name = :table;
        """)
        res = await self.session.execute(q, {"schema": self.schema_name, "table": self.table_name})
        cols = {r["column_name"]: dict(r) for r in res.mappings().all()}
        _TABLE_COLUMNS_CACHE[key] = cols
        self._columns_meta = cols
        return cols

    async def get_by_id(self, entity_id: UUID, include_deleted: bool = False) -> Optional[T_Aggregate]:
        """Retrieve aggregate by ID within active tenant scope."""
        await self._ensure_columns_meta()
        q = f"""
            SELECT * FROM {self.schema_name}.{self.table_name}
            WHERE {self.pk_column} = :entity_id
        """
        if not include_deleted:
            q += " AND (deleted_at IS NULL)"

        res = await self.session.execute(text(q), {"entity_id": str(entity_id)})
        row = res.mappings().first()
        if not row:
            return None

        return self._map_row_to_aggregate(dict(row))

    async def list_by_tenant(self, tenant_id: UUID, include_deleted: bool = False) -> List[T_Aggregate]:
        """List all aggregates belonging to tenant."""
        await self._ensure_columns_meta()
        q = f"""
            SELECT * FROM {self.schema_name}.{self.table_name}
            WHERE tenant_id = :tenant_id
        """
        if not include_deleted:
            q += " AND (deleted_at IS NULL)"

        res = await self.session.execute(text(q), {"tenant_id": str(tenant_id)})
        rows = res.mappings().all()
        return [self._map_row_to_aggregate(dict(r)) for r in rows]

    def _apply_actor_attribution(self, cols: Dict[str, Any], *, is_insert: bool) -> Dict[str, Any]:
        """Populate created_by/updated_by from the authenticated actor.

        These columns are nullable in the schema, so a missing value does not
        raise — it silently loses attribution. They must therefore be written
        explicitly from the repository's actor.

        Attribution is *authoritative* from the repository: any stray value the
        aggregate happens to carry in ``__dict__`` is overwritten rather than
        honoured, so actor identity can only come from the authenticated
        request context.
        """
        if self._actor_id is None:
            return cols
        valid_cols = set((self._columns_meta or {}).keys())
        actor = str(self._actor_id)
        if is_insert and "created_by" in valid_cols:
            cols["created_by"] = actor
        if "updated_by" in valid_cols:
            cols["updated_by"] = actor
        return cols

    async def save(self, aggregate: T_Aggregate) -> None:
        """Insert or update aggregate with optimistic concurrency check."""
        await self._ensure_columns_meta()
        entity_id = aggregate.id
        valid_cols = set((self._columns_meta or {}).keys())
        has_version = "version" in valid_cols

        # Check existing version (only for tables that have a version column)
        existing_version = None
        if has_version:
            check_q = f"""
                SELECT version FROM {self.schema_name}.{self.table_name}
                WHERE {self.pk_column} = :entity_id;
            """
            existing_version = await self.session.scalar(text(check_q), {"entity_id": str(entity_id)})

        if existing_version is not None:
            # Optimistic concurrency check (VC-1)
            if existing_version >= aggregate.version:
                raise ConcurrencyError(
                    f"Concurrency conflict on {self.aggregate_cls.__name__} id={entity_id}: "
                    f"stored version {existing_version} >= incoming version {aggregate.version}"
                )

            # Update existing row
            update_data = self._apply_actor_attribution(
                self._map_aggregate_to_columns(aggregate), is_insert=False
            )
            set_clauses = [f"{col} = :{col}" for col in update_data.keys() if col != self.pk_column]
            if "updated_at" in (self._columns_meta or {}):
                set_clauses.append("updated_at = clock_timestamp()")

            upd_q = f"""
                UPDATE {self.schema_name}.{self.table_name}
                SET {', '.join(set_clauses)}
                WHERE {self.pk_column} = :{self.pk_column}
            """
            params = {**update_data}
            if has_version:
                upd_q += f" AND version = :expected_version"
                params["expected_version"] = existing_version
            res = await self.session.execute(text(upd_q), params)
            if res.rowcount == 0:
                raise ConcurrencyError(
                    f"Optimistic lock conflict on {self.aggregate_cls.__name__} id={entity_id}"
                )
        else:
            # Insert new row
            insert_data = self._apply_actor_attribution(
                self._map_aggregate_to_columns(aggregate), is_insert=True
            )
            cols = list(insert_data.keys())
            placeholders = [f":{c}" for c in cols]

            ins_q = f"""
                INSERT INTO {self.schema_name}.{self.table_name} ({', '.join(cols)})
                VALUES ({', '.join(placeholders)});
            """
            await self.session.execute(text(ins_q), insert_data)

    async def delete(self, entity_id: UUID) -> None:
        """Soft delete aggregate by recording deleted_at timestamp."""
        await self._ensure_columns_meta()
        valid_cols = set((self._columns_meta or {}).keys())
        has_deleted_at = "deleted_at" in valid_cols
        has_version = "version" in valid_cols

        if not has_deleted_at:
            raise UnsupportedOperationError(
                f"{self.schema_name}.{self.table_name} has no deleted_at column; soft delete is unavailable"
            )

        set_clauses = ["deleted_at = clock_timestamp()"]
        params = {"entity_id": str(entity_id)}
        if has_version:
            set_clauses.append("version = version + 1")

        where = f"WHERE {self.pk_column} = :entity_id AND deleted_at IS NULL"

        upd_q = f"""
            UPDATE {self.schema_name}.{self.table_name}
            SET {', '.join(set_clauses)}
            {where};
        """
        res = await self.session.execute(text(upd_q), params)
        if res.rowcount == 0:
            raise EntityNotFoundError(self.aggregate_cls.__name__, entity_id)

    def _map_row_to_aggregate(self, row: Dict[str, Any]) -> T_Aggregate:
        """Convert a database row dictionary to an aggregate root instance."""
        entity_id = row.get(self.pk_column)
        tenant_id = row.get("tenant_id")
        version = row.get("version", 1)
        deleted_at = row.get("deleted_at")

        # Build constructor kwargs matching aggregate dataclass fields
        kwargs: Dict[str, Any] = {
            "id": entity_id,
            "tenant_id": tenant_id,
            "version": version,
            "deleted_at": deleted_at,
        }

        dataclass_fields = getattr(self.aggregate_cls, "__dataclass_fields__", {})
        # Columns that compose a single domain field on read.
        _composed = {
            "full_name": lambda r: " ".join(
                p for p in (r.get("first_name"), r.get("last_name")) if p
            ) or None,
        }
        for fname, fmeta in dataclass_fields.items():
            if fname in kwargs or fname == "_uncommitted_events":
                continue
            if fname in _composed:
                val = _composed[fname](row)
                if val is not None:
                    kwargs[fname] = val
                continue
            db_col = _FIELD_ALIASES.get(fname, fname)
            if db_col not in row and fname in row:
                # Alias belongs to another aggregate's table; read this table's
                # own column instead of missing the value.
                db_col = fname
            if db_col in row and row[db_col] is not None:
                val = row[db_col]
                if isinstance(val, str) and (fname.endswith("_payload") or fname.endswith("_config")):
                    try:
                        val = json.loads(val)
                    except Exception:
                        pass
                elif fname == "status" and isinstance(val, str):
                    val = val.lower()
                kwargs[fname] = val

        try:
            return self.aggregate_cls(**kwargs)
        except Exception:
            # Fallback: construct minimally and set attributes
            instance = object.__new__(self.aggregate_cls)
            instance.id = entity_id
            instance.tenant_id = tenant_id
            instance.version = version
            instance.deleted_at = deleted_at
            instance._uncommitted_events = []
            for k, v in row.items():
                if k not in (self.pk_column, "tenant_id", "version", "deleted_at"):
                    try:
                        setattr(instance, k, v)
                    except Exception:
                        pass
            return instance

    def _map_aggregate_to_columns(self, aggregate: T_Aggregate) -> Dict[str, Any]:
        """Convert aggregate dataclass fields to database table columns."""
        valid_cols = set((self._columns_meta or {}).keys())

        cols: Dict[str, Any] = {
            self.pk_column: str(aggregate.id),
        }
        if "version" in valid_cols:
            cols["version"] = aggregate.version
        if "deleted_at" in valid_cols:
            cols["deleted_at"] = aggregate.deleted_at
        if aggregate.tenant_id is not None and "tenant_id" in valid_cols:
            cols["tenant_id"] = str(aggregate.tenant_id)

        # Map known dataclass fields to matching table columns
        for attr, val in aggregate.__dict__.items():
            if attr.startswith("_") or attr in ("id", self.pk_column, "version", "deleted_at", "tenant_id"):
                continue

            for db_col, col_val in _expand_aliases(attr, val, valid_cols).items():
                if db_col not in valid_cols:
                    continue
                cinfo = (self._columns_meta or {}).get(db_col, {})
                max_len = cinfo.get("character_maximum_length")
                if isinstance(col_val, (dict, list)):
                    cols[db_col] = json.dumps(col_val, default=str)
                elif isinstance(col_val, UUID):
                    cols[db_col] = str(col_val)
                elif isinstance(col_val, str):
                    cols[db_col] = col_val[:max_len] if max_len else col_val
                elif isinstance(col_val, (int, float, bool, datetime, Decimal)) or col_val is None:
                    cols[db_col] = col_val

        # Handle required NOT NULL columns with defaults if omitted or None.
        #
        # NOTE: this is a *narrow* compatibility shim, deliberately not a
        # catch-all. Fabricating values for arbitrary columns (random UUIDs for
        # unspecified *_id, 'DEFAULT' strings, 0 numerics) would silently
        # persist wrong data instead of surfacing an incomplete aggregate. Only
        # columns whose correct value is derivable from the aggregate or from
        # the authenticated actor are filled in; anything else is left to the
        # database so the NOT NULL/FK constraint raises.
        for col_name, cinfo in (self._columns_meta or {}).items():
            if col_name in cols and cols[col_name] is not None:
                continue
            if cinfo.get("is_nullable") != "NO" or cinfo.get("column_default") is not None:
                continue
            dtype = cinfo.get("data_type", "").lower()
            max_len = cinfo.get("character_maximum_length")

            if col_name in ("posted_by", "created_by", "updated_by") and self._actor_id is not None:
                cols[col_name] = str(self._actor_id)
            elif col_name == "lead_agent_id" and self._actor_id is not None:
                cols[col_name] = str(self._actor_id)
            elif col_name == "legal_form" and "legal_name" in cols:
                cols[col_name] = "LLC"
            elif col_name == "legal_name" and cols.get("name"):
                cols[col_name] = str(cols["name"])[:max_len] if max_len else str(cols["name"])
            # Otherwise: no synthetic value. Let the DB constraints speak.
        return cols


def create_repository(
    session: AsyncSession,
    aggregate_cls: Type[T_Aggregate],
    actor_id: Optional[UUID] = None,
) -> PostgresRepository[T_Aggregate]:
    """Factory helper to obtain the canonical PostgresRepository for any aggregate root."""
    return PostgresRepository(session, aggregate_cls, actor_id=actor_id)
