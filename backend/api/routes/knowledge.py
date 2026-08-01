"""Knowledge API — semantic search, graph queries, pipeline management."""

from __future__ import annotations

from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from backend.api.dependencies import get_session
from backend.ai.search import KnowledgeSearchService
from backend.models.graph_node import GraphNode
from backend.models.graph_edge import GraphEdge
from backend.models.document import Document

router = APIRouter()


def _parse_org_scope(organization_id: str | None) -> set[UUID] | None:
    """Parse comma-separated organization_id query param into a UUID scope set.

    Multi-tenant boundary (ADR-005 / B2): при переданном scope сервисы видят
    только узлы с meta.organization_id из набора. None — без org-scope.
    """
    if not organization_id:
        return None
    orgs: set[UUID] = set()
    for token in organization_id.split(","):
        token = token.strip()
        if not token:
            continue
        try:
            orgs.add(UUID(token))
        except ValueError:
            raise HTTPException(
                status_code=422,
                detail=f"Invalid organization_id in scope: {token!r}",
            )
    return orgs or None


def _iso(value) -> str | None:
    return value.isoformat() if value is not None else None


@router.post("/search")
async def search_knowledge(
    query: str = Query(..., min_length=1),
    entity_type: str | None = Query(None),
    limit: int = Query(20, le=100),
    session: AsyncSession = Depends(get_session),
):
    svc = KnowledgeSearchService(session)
    if entity_type == "documents":
        results = await svc.search_documents(query, limit)
    elif entity_type == "clients":
        results = await svc.search_clients(query, limit)
    elif entity_type == "properties":
        results = await svc.search_properties(query, limit)
    else:
        results = await svc.search_everything(query, limit)

    return [
        {
            "entity_type": r.entity_type,
            "entity_id": r.entity_id,
            "title": r.title,
            "snippet": r.snippet,
            "score": round(r.score, 4),
            "source": r.source,
        }
        for r in results
    ]


@router.get("/document/{document_id}")
async def get_document_knowledge(
    document_id: UUID,
    session: AsyncSession = Depends(get_session),
):
    from backend.repositories import DocumentRepository
    repo = DocumentRepository(session)
    doc = await repo.get(document_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found")
    return doc


@router.get("/graph/entity/{entity_id}")
async def get_entity_graph(
    entity_id: UUID,
    session: AsyncSession = Depends(get_session),
):
    # Find node by entity_id
    result = await session.execute(
        select(GraphNode).where(GraphNode.entity_id == entity_id)
    )
    node = result.scalar_one_or_none()
    if node is None:
        raise HTTPException(status_code=404, detail="Entity not found in graph")

    # Get edges
    edge_result = await session.execute(
        select(GraphEdge).where(
            (GraphEdge.source_node_id == node.id) | (GraphEdge.target_node_id == node.id)
        )
    )
    edges = edge_result.scalars().all()

    # Get connected nodes
    connected_ids = set()
    for e in edges:
        connected_ids.add(str(e.source_node_id))
        connected_ids.add(str(e.target_node_id))

    return {
        "node": {
            "id": str(node.id),
            "type": node.node_type,
            "entity_id": str(node.entity_id),
            "title": node.title,
        },
        "edges": [
            {
                "id": str(e.id),
                "type": e.edge_type,
                "source": str(e.source_node_id),
                "target": str(e.target_node_id),
                "confidence": e.confidence,
            }
            for e in edges
        ],
    }


@router.post("/rebuild")
async def rebuild_knowledge_graph(session: AsyncSession = Depends(get_session)):
    from backend.ai.graph import KnowledgeGraphBuilder
    builder = KnowledgeGraphBuilder(session)
    result = await builder.build_full()
    return {"status": "ok", "nodes": result["nodes"], "edges": result["edges"]}


@router.get("/stats")
async def knowledge_stats(session: AsyncSession = Depends(get_session)):
    from sqlalchemy import func, text
    nodes = 0; edges = 0; embeddings = 0; chunks = 0
    
    result = await session.execute(select(func.count(GraphNode.id)))
    nodes = result.scalar() or 0
    result = await session.execute(select(func.count(GraphEdge.id)))
    edges = result.scalar() or 0
    
    try:
        from backend.models.embedding import Embedding
        result = await session.execute(select(func.count(Embedding.id)))
        embeddings = result.scalar() or 0
    except Exception:
        embeddings = -1
        
    try:
        from backend.models.document_chunk import DocumentChunk
        result = await session.execute(select(func.count(DocumentChunk.id)))
        chunks = result.scalar() or 0
    except Exception:
        chunks = -1

    return {
        "graph_nodes": nodes,
        "graph_edges": edges,
        "embeddings": embeddings,
        "document_chunks": chunks,
        "embedding_dim": 384,
        "model": "multilingual-e5-small",
    }


# ── Wave C: Cross-document intelligence (C1) ──────────────────────


@router.get("/related")
async def related_documents(
    entity_id: UUID = Query(..., description="Document ID to find related documents for"),
    entity_type: str | None = Query(None, description="Optional entity type for related_deals (client/property/organization)"),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0, description="Pagination offset (Wave D)"),
    session: AsyncSession = Depends(get_session),
):
    """Cross-document intelligence (C1).

    - entity_id = document_id → related documents + duplicates
    - entity_type in (client, property, organization) → related deals

    Wave D: pagination — offset/limit срезают каждый список, total содержит
    полное число найденного (до среза).
    """
    from backend.services.knowledge.cross_document_intelligence import (
        CrossDocumentIntelligenceService,
    )

    svc = CrossDocumentIntelligenceService(session)

    if entity_type in ("client", "property", "organization"):
        deals = await svc.related_deals(entity_type, entity_id, limit + offset)
        total = len(deals)
        page = deals[offset : offset + limit]
        return {
            "entity_type": entity_type,
            "entity_id": str(entity_id),
            "related_deals": [
                {
                    "deal_id": str(d.deal_id),
                    "title": d.title,
                    "shared_via": list(d.shared_via),
                    "strength": d.strength,
                }
                for d in page
            ],
            "total": total,
            "limit": limit,
            "offset": offset,
        }

    related = await svc.related_documents(entity_id, limit + offset)
    duplicates = await svc.duplicate_documents(entity_id, limit + offset)
    related_page = related[offset : offset + limit]
    duplicates_page = duplicates[offset : offset + limit]
    return {
        "document_id": str(entity_id),
        "related_documents": [
            {
                "document_id": str(r.document_id),
                "title": r.title,
                "document_type": r.document_type,
                "shared_via": list(r.shared_via),
                "strength": r.strength,
            }
            for r in related_page
        ],
        "duplicates": [
            {
                "document_id": str(d.document_id),
                "title": d.title,
                "document_type": d.document_type,
                "match_type": d.match_type,
                "confidence": d.confidence,
            }
            for d in duplicates_page
        ],
        "total": max(len(related), len(duplicates)),
        "related_total": len(related),
        "duplicates_total": len(duplicates),
        "limit": limit,
        "offset": offset,
    }


# ── Wave C: Graph traversal (C3) ──────────────────────────────────


@router.get("/traverse/neighbors")
async def traverse_neighbors(
    entity_id: UUID = Query(..., description="Entity ID (CRM entity or graph node)"),
    depth: int = Query(1, ge=1, le=6),
    entity_type: str | None = Query(None, description="Optional entity type disambiguation"),
    edge_types: str | None = Query(None, description="Comma-separated edge types filter, e.g. SAME_AS,REFERENCES"),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0, description="Pagination offset (Wave D)"),
    organization_id: str | None = Query(None, description="Comma-separated organization UUIDs (multi-tenant scope, ADR-005)"),
    session: AsyncSession = Depends(get_session),
):
    """Neighbors of an entity in the live knowledge graph (C3, Wave D pagination)."""
    from backend.services.knowledge.graph_traversal import GraphTraversalService

    svc = GraphTraversalService(session)
    edge_filter = None
    if edge_types:
        edge_filter = {t.strip() for t in edge_types.split(",") if t.strip()}

    neighbors = await svc.neighbors(
        entity_id, depth,
        entity_type=entity_type,
        edge_types=edge_filter,
        organization_ids=_parse_org_scope(organization_id),
    )
    page = neighbors[offset : offset + limit]
    return {
        "entity_id": str(entity_id),
        "depth": depth,
        "total": len(neighbors),
        "limit": limit,
        "offset": offset,
        "neighbors": [
            {
                "node_id": str(n.node_id),
                "entity_type": n.entity_type,
                "entity_id": str(n.entity_id),
                "title": n.title,
                "edge_type": n.edge_type,
                "direction": n.direction,
                "confidence": n.confidence,
                "depth": n.depth,
            }
            for n in page
        ],
    }


@router.get("/traverse/paths")
async def traverse_paths(
    source: UUID = Query(..., description="Source entity ID"),
    target: UUID = Query(..., description="Target entity ID"),
    max_depth: int = Query(6, ge=1, le=6),
    source_type: str | None = Query(None, description="Optional source entity type"),
    target_type: str | None = Query(None, description="Optional target entity type"),
    limit: int = Query(10, ge=1, le=100, description="Max paths returned (Wave D)"),
    offset: int = Query(0, ge=0, description="Pagination offset (Wave D)"),
    organization_id: str | None = Query(None, description="Comma-separated organization UUIDs (multi-tenant scope, ADR-005)"),
    session: AsyncSession = Depends(get_session),
):
    """Shortest paths between two entities in the live knowledge graph (C3, Wave D pagination)."""
    from backend.services.knowledge.graph_traversal import GraphTraversalService

    svc = GraphTraversalService(session)
    paths = await svc.paths(
        source, target, max_depth,
        source_type=source_type, target_type=target_type,
        organization_ids=_parse_org_scope(organization_id),
    )
    page = paths[offset : offset + limit]
    return {
        "source": str(source),
        "target": str(target),
        "total": len(paths),
        "limit": limit,
        "offset": offset,
        "paths": [
            {
                "node_ids": [str(n) for n in p.node_ids],
                "entity_ids": [str(e) for e in p.entity_ids],
                "edge_types": list(p.edge_types),
                "length": p.length,
            }
            for p in page
        ],
    }


# ── Wave D: Knowledge Query API (D1/D2/D3) ─────────────────────


@router.get("/entities/{entity_id}")
async def get_entity_detail(
    entity_id: UUID,
    entity_type: str | None = Query(None, description="Optional entity type disambiguation"),
    organization_id: str | None = Query(None, description="Comma-separated organization UUIDs (multi-tenant scope, ADR-005)"),
    session: AsyncSession = Depends(get_session),
):
    """Entity detail with confidence and provenance (D1).

    confidence = max confidence инцидентных рёбер (1.0 для изолированного
    узла); provenance — по одному EdgeProvenance на ребро.
    """
    from backend.services.knowledge.knowledge_query import KnowledgeQueryService

    svc = KnowledgeQueryService(session)
    detail = await svc.get_entity(
        entity_id,
        entity_type=entity_type,
        organization_ids=_parse_org_scope(organization_id),
    )
    if detail is None:
        raise HTTPException(status_code=404, detail="Entity not found in knowledge graph")
    return {
        "node_id": str(detail.node_id),
        "entity_type": detail.entity_type,
        "entity_id": str(detail.entity_id),
        "title": detail.title,
        "confidence": detail.confidence,
        "edge_count": detail.edge_count,
        "created_at": _iso(detail.created_at),
        "provenance": [
            {
                "edge_type": p.edge_type,
                "confidence": p.confidence,
                "strategy": p.strategy,
                "source_event": p.source_event,
                "source_document_id": p.source_document_id,
                "evidence": p.evidence,
            }
            for p in detail.provenance
        ],
    }


@router.get("/search")
async def search_graph(
    q: str | None = Query(None, description="Free-text query (title ILIKE)"),
    type: str | None = Query(None, alias="type", description="Entity type filter (node_type)"),
    min_confidence: float | None = Query(None, ge=0, le=1, description="Min confidence of an incident edge"),
    organization_id: str | None = Query(None, description="Comma-separated organization UUIDs (multi-tenant scope, ADR-005)"),
    date_from: date | None = Query(None, description="Created-at lower bound (ISO date)"),
    date_to: date | None = Query(None, description="Created-at upper bound (ISO date)"),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    sort: str = Query("relevance", pattern="^(relevance|created_at|title)$"),
    session: AsyncSession = Depends(get_session),
):
    """Search the knowledge graph (D2) — paginated, B4 items/total/limit/offset format."""
    from backend.services.knowledge.knowledge_query import KnowledgeQueryService

    svc = KnowledgeQueryService(session)
    page = await svc.search(
        q or "",
        entity_type=type,
        min_confidence=min_confidence,
        organization_ids=_parse_org_scope(organization_id),
        date_from=date_from,
        date_to=date_to,
        limit=limit,
        offset=offset,
        sort=sort,
    )
    return {
        "items": [
            {
                "node_id": str(hit.node_id),
                "entity_type": hit.entity_type,
                "entity_id": str(hit.entity_id),
                "title": hit.title,
                "confidence": hit.confidence,
                "created_at": _iso(hit.created_at),
            }
            for hit in page.items
        ],
        "total": page.total,
        "limit": page.limit,
        "offset": page.offset,
    }


@router.get("/explain")
async def explain_relationship(
    source: UUID = Query(..., description="Source entity ID"),
    target: UUID = Query(..., description="Target entity ID"),
    max_depth: int = Query(6, ge=1, le=6),
    source_type: str | None = Query(None, description="Optional source entity type"),
    target_type: str | None = Query(None, description="Optional target entity type"),
    organization_id: str | None = Query(None, description="Comma-separated organization UUIDs (multi-tenant scope, ADR-005)"),
    session: AsyncSession = Depends(get_session),
):
    """Why two entities are connected (D3) — shortest path + edge confidence/provenance."""
    from backend.services.knowledge.knowledge_query import KnowledgeQueryService

    svc = KnowledgeQueryService(session)
    result = await svc.explain(
        source,
        target,
        max_depth=max_depth,
        source_type=source_type,
        target_type=target_type,
        organization_ids=_parse_org_scope(organization_id),
    )
    if result is None:
        raise HTTPException(
            status_code=404,
            detail="No path between entities (or entity missing from graph)",
        )
    return {
        "source": str(result.source),
        "target": str(result.target),
        "length": result.length,
        "overall_confidence": result.overall_confidence,
        "path": {
            "node_ids": list(result.path[0]),
            "entity_ids": list(result.path[1]),
            "edge_types": list(result.path[2]),
        },
        "edges": [
            {
                "source_node_id": str(e.source_node_id),
                "target_node_id": str(e.target_node_id),
                "edge_type": e.edge_type,
                "confidence": e.confidence,
                "provenance": e.provenance,
            }
            for e in result.edges
        ],
        "nodes": [
            {
                "node_id": str(n.node_id),
                "entity_type": n.entity_type,
                "entity_id": str(n.entity_id),
                "title": n.title,
            }
            for n in result.nodes
        ],
    }