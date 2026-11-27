"""GraphEdge — with soft delete."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from backend.database import Base
from backend.models.base import UUIDMixin


class GraphEdge(UUIDMixin, Base):
    __tablename__ = "graph_edges"
    __table_args__ = (
        # ADR-052: идемпотентность рёбер — ON CONFLICT (source, target, edge_type)
        UniqueConstraint(
            "source_node_id", "target_node_id", "edge_type",
            name="uq_graph_edges_source_target_type",
        ),
        # ADR-052 §2.2: канонический словарь edge types
        CheckConstraint(
            "edge_type IN ('BELONGS_TO', 'REFERENCES', 'SAME_AS', 'RELATED_TO', "
            "'OWNS', 'PARTICIPATES_IN', 'GENERATED_FROM', 'CONVERTS_TO', 'MENTIONED_IN')",
            name="ck_graph_edges_edge_type",
        ),
        {"schema": "knowledge"},
    )

    tenant_id: Mapped[UUID] = mapped_column(nullable=False, index=True)
    source_node_id: Mapped[UUID] = mapped_column(ForeignKey("knowledge.graph_nodes.id", ondelete="CASCADE"), nullable=False, index=True)
    target_node_id: Mapped[UUID] = mapped_column(ForeignKey("knowledge.graph_nodes.id", ondelete="CASCADE"), nullable=False, index=True)
    edge_type: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    confidence: Mapped[float] = mapped_column(default=1.0, nullable=False)
    meta: Mapped[dict | None] = mapped_column("metadata", JSONB, nullable=True, default=None)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
