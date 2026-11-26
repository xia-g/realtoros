"""add_graph_edge_constraints: UNIQUE (source,target,edge_type) + edge_type CHECK (ADR-052).

Resolves P1/P3 from ADR-052:
- uq_graph_edges_source_target_type: UNIQUE index for idempotent ON CONFLICT DO NOTHING
  (без него KnowledgeGraphBuilder._upsert_edge() и KnowledgeEdgeWriter падают)
- ck_graph_edges_edge_type: CHECK constraint — канонический словарь edge types
- Legacy edge_type (lowercase, от старого KnowledgeGraphBuilder) маппятся на canonical
- Дубликаты рёбер дедуплицируются перед созданием UNIQUE index

Revision ID: 046
Revises: 045_add_sla_progress_and_breach
"""

from collections.abc import Sequence

from alembic import op

revision: str = "046_add_graph_edge_constraints"
down_revision: str | None = "045_add_sla_progress_and_breach"
branch_labels: str | None = None
depends_on: str | None = None

# ADR-052 §2.2 — канонический набор edge types
CANONICAL_EDGE_TYPES = (
    "BELONGS_TO",
    "REFERENCES",
    "SAME_AS",
    "RELATED_TO",
    "OWNS",
    "PARTICIPATES_IN",
    "GENERATED_FROM",
    "CONVERTS_TO",
    "MENTIONED_IN",
)


def upgrade() -> None:
    # 1. Маппинг legacy edge_type (созданных KnowledgeGraphBuilder до ADR-052).
    #    Каждый UPDATE отдельным op.execute(): asyncpg не поддерживает несколько
    #    команд в одном prepared statement ("cannot insert multiple commands").
    op.execute(
        "UPDATE graph_edges SET edge_type = 'OWNS' WHERE edge_type = 'owns'"
    )
    op.execute(
        "UPDATE graph_edges SET edge_type = 'PARTICIPATES_IN' WHERE edge_type = 'participates_in'"
    )
    op.execute(
        "UPDATE graph_edges SET edge_type = 'REFERENCES' WHERE edge_type IN ('refers_to', 'relates_to')"
    )
    op.execute(
        "UPDATE graph_edges SET edge_type = 'GENERATED_FROM' WHERE edge_type = 'generated_from'"
    )
    op.execute(
        "UPDATE graph_edges SET edge_type = 'CONVERTS_TO' WHERE edge_type = 'converts_to'"
    )
    op.execute(
        "UPDATE graph_edges SET edge_type = 'RELATED_TO' WHERE edge_type = 'related_to'"
    )

    # 2. Дедупликация перед UNIQUE index (защита непустых окружений)
    op.execute("""
    DELETE FROM graph_edges a
    USING graph_edges b
    WHERE a.id > b.id
      AND a.source_node_id = b.source_node_id
      AND a.target_node_id = b.target_node_id
      AND a.edge_type = b.edge_type
      AND a.deleted_at IS NOT DISTINCT FROM b.deleted_at;
    """)

    # 3. UNIQUE index — опора ON CONFLICT DO NOTHING (идемпотентность на уровне БД)
    op.create_index(
        "uq_graph_edges_source_target_type",
        "graph_edges",
        ["source_node_id", "target_node_id", "edge_type"],
        unique=True,
    )

    # 4. CHECK constraint — канонический словарь edge types (ADR-052 §2.2)
    allowed = ", ".join(f"'{t}'" for t in CANONICAL_EDGE_TYPES)
    op.execute(
        f"""
        DO $$
        BEGIN
            BEGIN
                ALTER TABLE graph_edges ADD CONSTRAINT ck_graph_edges_edge_type
                    CHECK (edge_type IN ({allowed}));
            EXCEPTION WHEN duplicate_object THEN NULL;
            END;
        END $$;
        """
    )


def downgrade() -> None:
    op.execute("ALTER TABLE graph_edges DROP CONSTRAINT IF EXISTS ck_graph_edges_edge_type")
    op.drop_index("uq_graph_edges_source_target_type", table_name="graph_edges")
