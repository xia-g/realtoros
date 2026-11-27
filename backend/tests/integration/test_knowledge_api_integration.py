"""D2.6 — Knowledge API integration coverage: реальный PostgreSQL.

Полный production-путь для search / relations / explain / provenance:

    Route (backend/api/routes/knowledge_query.py, D2.4)
      → KnowledgeReadService (D2.3, read-only оркестратор)
      → KnowledgeQueryService / GraphTraversalService (Program C, read-only)
      → реальные таблицы graph_nodes / graph_edges (живой граф backend)

Требует PostgreSQL (как test_knowledge_timeline_api.py, D2.5). Прогон:

    PYTHONPATH=/home/xiag/real-estate-os:/home/xiag/real-estate-os/backend \
    python -m pytest backend/tests/integration/test_knowledge_api_integration.py -q

Покрытие (D2.6):
- search: 200 с фильтрами (date_from/date_to), B4-пагинация
  {items, total, limit, offset}, org isolation (нет cross-org leakage, строгий
  ADR-005: узел без organization_id в meta невидим);
- relations: 200, depth-границы, невалидный edge_types → 422;
- explain: 200 на seeded графовых рёбрах (graph_nodes/graph_edges seed),
  confidence/provenance из edge.meta;
- provenance: 200 на seeded edge.meta, 404;
- error-контракт B4: 404 NOT_FOUND / 422 QUERY_VALIDATION_ERROR на каждом
  endpoint'е.

Правила (Freeze v4, D2.1): read-only (I15) — тесты только читают граф;
write-side (KnowledgeEdgeWriter, ADR-043/052) не задействован.
"""
from __future__ import annotations

from datetime import datetime
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from backend.config import settings
from backend.main import create_app

DSN = settings.DATABASE_SYNC_URL


# ── Seed-хелперы (реальные таблицы knowledge.graph_nodes / graph_edges) ─


# Tenant для узлов без organization_id — RLS требует tenant_id NOT NULL.
_NO_ORG_TENANT = "00000000-0000-0000-0000-0000000000ff"


def _bind_tenant(conn, tenant_id: str) -> None:
    """Bind RLS tenant for this transaction (``knowledge.*`` is RLS-forced)."""
    conn.execute(
        text(
            "SELECT app.bind_session(CAST(:tenant_id AS uuid), NULL, "
            "'SERVICE', 'realtoros-tests')"
        ),
        {"tenant_id": tenant_id},
    )


def _seed_node(
    engine,
    *,
    node_id: str,
    entity_id: str,
    title: str,
    org_id: str | None,
    node_type: str = "entity",
    created_at: datetime | None = None,
) -> None:
    """Вставить узел графа (metadata.organization_id — org scope, ADR-005)."""
    ts = created_at or datetime(2026, 7, 1, 10, 0, 0)
    tenant_id = org_id or _NO_ORG_TENANT
    meta = f'{{"organization_id": "{org_id}"}}' if org_id else "{}"
    with engine.begin() as conn:
        _bind_tenant(conn, tenant_id)
        conn.execute(
            text(
                """
                INSERT INTO knowledge.graph_nodes
                    (id, tenant_id, node_type, entity_id, title, metadata,
                     created_at, updated_at)
                VALUES (CAST(:id AS uuid), CAST(:tenant_id AS uuid), :node_type,
                        CAST(:entity_id AS uuid), :title,
                        CAST(:metadata AS jsonb), :created_at, :created_at)
                """
            ),
            {
                "id": node_id,
                "tenant_id": tenant_id,
                "node_type": node_type,
                "entity_id": entity_id,
                "title": title,
                "metadata": meta,
                "created_at": ts,
            },
        )


def _seed_edge(
    engine,
    *,
    edge_id: str,
    source_node_id: str,
    target_node_id: str,
    org_id: str,
    edge_type: str = "REFERENCES",
    confidence: float = 1.0,
    meta: dict | None = None,
) -> None:
    """Вставить ребро графа (edge.meta — strategy/source_event/... provenance)."""
    import json

    with engine.begin() as conn:
        _bind_tenant(conn, org_id)
        conn.execute(
            text(
                """
                INSERT INTO knowledge.graph_edges
                    (id, tenant_id, source_node_id, target_node_id, edge_type,
                     confidence, metadata, created_at)
                VALUES (CAST(:id AS uuid), CAST(:tenant_id AS uuid),
                        CAST(:source AS uuid), CAST(:target AS uuid),
                        :edge_type, :confidence, CAST(:metadata AS jsonb),
                        :created_at)
                """
            ),
            {
                "id": edge_id,
                "tenant_id": org_id,
                "source": source_node_id,
                "target": target_node_id,
                "edge_type": edge_type,
                "confidence": confidence,
                "metadata": json.dumps(meta) if meta else "{}",
                "created_at": datetime(2026, 7, 1, 10, 0, 0),
            },
        )


def _cleanup_edges(engine, *edge_ids: str, tenants=()) -> None:
    if not edge_ids:
        return
    with engine.begin() as conn:
        for tenant_id in tenants or (_NO_ORG_TENANT,):
            _bind_tenant(conn, tenant_id)
            conn.execute(
                text(
                    "DELETE FROM knowledge.graph_edges "
                    "WHERE id = ANY(CAST(:ids AS uuid[]))"
                ),
                {"ids": list(edge_ids)},
            )


def _cleanup_nodes(engine, *node_ids: str, tenants=()) -> None:
    if not node_ids:
        return
    with engine.begin() as conn:
        for tenant_id in tenants or (_NO_ORG_TENANT,):
            _bind_tenant(conn, tenant_id)
            conn.execute(
                text(
                    "DELETE FROM knowledge.graph_nodes "
                    "WHERE id = ANY(CAST(:ids AS uuid[]))"
                ),
                {"ids": list(node_ids)},
            )


# ── Fixtures ──────────────────────────────────────────────────────────


@pytest.fixture(scope="module")
def engine():
    return create_engine(DSN)


@pytest.fixture(scope="module")
def client():
    """TestClient в ``with``-блоке: один event loop на весь модуль.

    Без ``with`` starlette создаёт НОВЫЙ event loop на каждый запрос, а пул
    async-движка (backend.database.engine) переиспользует соединения между
    loop'ами → RuntimeError "attached to a different loop" (D2.5-конвенция,
    test_knowledge_timeline_api.py). Второй TestClient в модуле НЕ создаём.
    """
    with TestClient(create_app()) as c:
        yield c


# ═══════════════════════════════════════════════════════════════════════
# Search — GET /api/v1/knowledge/search
# ═══════════════════════════════════════════════════════════════════════


def test_search_200_b4_pagination_filters_and_org_isolation(engine, client):
    """200: B4-пагинация {items,total,limit,offset}, date-фильтры, org scope.

    Три узла org X + узел org Y + узел БЕЗ org в meta (строгий ADR-005 —
    невидим) с одинаковым поисковым текстом. Поиск по org X видит только
    свои узлы; date_from/date_to режут по created_at.
    """
    token = uuid4().hex[:8]
    org_x = uuid4()
    org_y = uuid4()

    node_a = str(uuid4())
    node_b = str(uuid4())
    node_c = str(uuid4())
    node_d = str(uuid4())  # org Y
    node_e = str(uuid4())  # без org в meta

    ent_a, ent_b, ent_c = str(uuid4()), str(uuid4()), str(uuid4())
    ent_d, ent_e = str(uuid4()), str(uuid4())

    q = f"иванов {token}"
    _seed_node(engine, node_id=node_a, entity_id=ent_a, title=f"{q} продавец",
               org_id=org_x, created_at=datetime(2026, 7, 1, 10, 0, 0))
    _seed_node(engine, node_id=node_b, entity_id=ent_b, title=f"{q} покупатель",
               org_id=org_x, created_at=datetime(2026, 7, 15, 10, 0, 0))
    _seed_node(engine, node_id=node_c, entity_id=ent_c, title=f"{q} агент",
               org_id=org_x, created_at=datetime(2026, 7, 20, 10, 0, 0))
    _seed_node(engine, node_id=node_d, entity_id=ent_d, title=f"{q} из другой компании",
               org_id=org_y, created_at=datetime(2026, 7, 10, 10, 0, 0))
    _seed_node(engine, node_id=node_e, entity_id=ent_e, title=f"{q} без организации",
               org_id=None, created_at=datetime(2026, 7, 25, 10, 0, 0))
    try:
        # B4-пагинация: page=1 → offset 0; top hit = самый свежий (relevance).
        resp = client.get(
            "/api/v1/knowledge/search",
            params={"q": q, "subject_id": str(uuid4()),
                    "organization_id": str(org_x), "page_size": 2, "page": 1},
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert set(body) == {"items", "total", "limit", "offset"}
        assert body["total"] == 3          # org Y + без-org узлы исключены
        assert body["limit"] == 2
        assert body["offset"] == 0
        assert len(body["items"]) == 1     # лучший хит (детерминированный)
        assert body["items"][0]["entity_id"] == ent_c  # newest (07-20)
        assert body["items"][0]["metadata"]["total_count"] == 3

        # page=2 → offset = (page-1)*page_size
        resp2 = client.get(
            "/api/v1/knowledge/search",
            params={"q": q, "subject_id": str(uuid4()),
                    "organization_id": str(org_x), "page_size": 2, "page": 2},
        )
        assert resp2.status_code == 200, resp2.text
        assert resp2.json()["offset"] == 2

        # date-фильтры: 2026-07-10..2026-07-18 → только узел B (07-15).
        resp3 = client.get(
            "/api/v1/knowledge/search",
            params={"q": q, "subject_id": str(uuid4()),
                    "organization_id": str(org_x),
                    "date_from": "2026-07-10", "date_to": "2026-07-18"},
        )
        assert resp3.status_code == 200, resp3.text
        body3 = resp3.json()
        assert body3["total"] == 1
        assert body3["items"][0]["entity_id"] == ent_b

        # org isolation: поиск под org Y видит ТОЛЬКО свой узел.
        resp4 = client.get(
            "/api/v1/knowledge/search",
            params={"q": q, "subject_id": str(uuid4()),
                    "organization_id": str(org_y)},
        )
        assert resp4.status_code == 200, resp4.text
        assert resp4.json()["total"] == 1
        assert resp4.json()["items"][0]["entity_id"] == ent_d
    finally:
        _cleanup_edges(engine, tenants=(org_x, org_y))
        _cleanup_nodes(engine, node_a, node_b, node_c, node_d, node_e,
                       tenants=(org_x, org_y, _NO_ORG_TENANT))


def test_search_404_no_matches(engine, client):
    """404 NOT_FOUND: нет совпадений в org-scope."""
    org_x = uuid4()
    _seed_node(engine, node_id=str(uuid4()), entity_id=str(uuid4()),
               title=f"смирнов {uuid4().hex[:8]}", org_id=org_x)
    try:
        resp = client.get(
            "/api/v1/knowledge/search",
            params={"q": f"петров {uuid4().hex[:8]}", "subject_id": str(uuid4()),
                    "organization_id": str(org_x)},
        )
    finally:
        _cleanup_nodes(engine, tenants=(org_x,))

    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "NOT_FOUND"


def test_search_422_missing_organization_id(client):
    """422 QUERY_VALIDATION_ERROR: org scope обязателен (ADR-005)."""
    resp = client.get(
        "/api/v1/knowledge/search",
        params={"q": "иванов", "subject_id": str(uuid4())},
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "QUERY_VALIDATION_ERROR"


def test_search_422_unknown_sort_field(client):
    """422 QUERY_VALIDATION_ERROR: sort-поле вне whitelist'а."""
    resp = client.get(
        "/api/v1/knowledge/search",
        params={"q": "иванов", "subject_id": str(uuid4()),
                "organization_id": str(uuid4()), "sort": "bogus_field"},
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "QUERY_VALIDATION_ERROR"


# ═══════════════════════════════════════════════════════════════════════
# Relations — GET /api/v1/knowledge/relations
# ═══════════════════════════════════════════════════════════════════════


def test_relations_200_with_org_isolation(engine, client):
    """200: связь source→target с confidence; cross-org сосед не виден.

    A (org X) → B (org X, REFERENCES 0.9) и A → C (org Y, REFERENCES 0.7).
    Под scope org X возвращается только B — C вне org-scope (ADR-005 strict).
    """
    org_x = uuid4()
    org_y = uuid4()
    node_a = str(uuid4())
    node_b = str(uuid4())
    node_c = str(uuid4())
    ent_a, ent_b, ent_c = str(uuid4()), str(uuid4()), str(uuid4())

    _seed_node(engine, node_id=node_a, entity_id=ent_a, title="источник",
               org_id=org_x)
    _seed_node(engine, node_id=node_b, entity_id=ent_b, title="цель в org X",
               org_id=org_x)
    _seed_node(engine, node_id=node_c, entity_id=ent_c, title="цель в org Y",
               org_id=org_y)
    _seed_edge(engine, edge_id=str(uuid4()), source_node_id=node_a,
               target_node_id=node_b, org_id=org_x,
               edge_type="REFERENCES", confidence=0.9)
    _seed_edge(engine, edge_id=str(uuid4()), source_node_id=node_a,
               target_node_id=node_c, org_id=org_x,
               edge_type="REFERENCES", confidence=0.7)
    try:
        resp = client.get(
            "/api/v1/knowledge/relations",
            params={"source_id": ent_a, "organization_id": str(org_x)},
        )
    finally:
        _cleanup_edges(engine, tenants=(org_x,))
        _cleanup_nodes(engine, node_a, node_b, node_c,
                       tenants=(org_x, org_y))

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert set(body) == {"items", "total", "limit", "offset"}
    assert body["total"] == 1                 # C исключён (org Y)
    assert body["limit"] == 100
    assert body["offset"] == 0
    item = body["items"][0]
    assert item["edge_type"] == "REFERENCES"
    assert item["confidence"] == 0.9
    assert item["target"]["entity_id"] == ent_b


def test_relations_422_depth_out_of_bounds(client):
    """422 QUERY_VALIDATION_ERROR: depth > MAX_TRAVERSAL_DEPTH (6)."""
    resp = client.get(
        "/api/v1/knowledge/relations",
        params={"source_id": str(uuid4()), "organization_id": str(uuid4()),
                "depth": 7},
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "QUERY_VALIDATION_ERROR"


def test_relations_422_unsupported_edge_type(client):
    """422 QUERY_VALIDATION_ERROR: edge_types вне KNOWN_EDGE_TYPES."""
    resp = client.get(
        "/api/v1/knowledge/relations",
        params={"source_id": str(uuid4()), "organization_id": str(uuid4()),
                "edge_types": "FOO"},
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "QUERY_VALIDATION_ERROR"


def test_relations_404_source_not_found(client):
    """404 NOT_FOUND: источник не найден в org-scope → связей нет."""
    resp = client.get(
        "/api/v1/knowledge/relations",
        params={"source_id": str(uuid4()), "organization_id": str(uuid4())},
    )
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "NOT_FOUND"


# ═══════════════════════════════════════════════════════════════════════
# Explain — GET /api/v1/knowledge/explain
# ═══════════════════════════════════════════════════════════════════════


def test_explain_200_on_seeded_graph_edge(engine, client):
    """200: кратчайший путь source→target по seeded ребру + provenance.

    Ребро S→T (REFERENCES, confidence 0.8, edge.meta со strategy/
    source_event/source_document_id). overall_confidence = слабейшее звено.
    """
    org_x = uuid4()
    node_s = str(uuid4())
    node_t = str(uuid4())
    ent_s, ent_t = str(uuid4()), str(uuid4())
    doc_id = str(uuid4())

    _seed_node(engine, node_id=node_s, entity_id=ent_s, title="источник",
               org_id=org_x)
    _seed_node(engine, node_id=node_t, entity_id=ent_t, title="цель",
               org_id=org_x)
    _seed_edge(
        engine, edge_id=str(uuid4()), source_node_id=node_s,
        target_node_id=node_t, org_id=org_x,
        edge_type="REFERENCES", confidence=0.8,
        meta={"strategy": "builder", "source_event": "document.ready",
              "source_document_id": doc_id, "evidence": {"page": 3}},
    )
    try:
        resp = client.get(
            "/api/v1/knowledge/explain",
            params={"source": ent_s, "target": ent_t,
                    "organization_id": str(org_x)},
        )
    finally:
        _cleanup_edges(engine, tenants=(org_x,))
        _cleanup_nodes(engine, node_s, node_t, tenants=(org_x,))

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["source"]["entity_id"] == ent_s
    assert body["target"]["entity_id"] == ent_t
    assert body["confidence"] == 0.8
    assert len(body["reasoning_steps"]) == 1
    step = body["reasoning_steps"][0]
    assert step["edge_type"] == "REFERENCES"
    assert step["confidence"] == 0.8
    assert step["strategy"] == "builder"
    assert step["source_event"] == "document.ready"
    assert step["source_document_id"] == doc_id
    assert step["evidence"] == {"page": 3}
    assert body["metadata"]["deterministic_ordering_key"] == "length:1"


def test_explain_404_no_path(engine, client):
    """404 NOT_FOUND: узлы есть, но пути между ними нет."""
    org_x = uuid4()
    node_s = str(uuid4())
    node_t = str(uuid4())
    ent_s, ent_t = str(uuid4()), str(uuid4())
    _seed_node(engine, node_id=node_s, entity_id=ent_s, title="источник",
               org_id=org_x)
    _seed_node(engine, node_id=node_t, entity_id=ent_t, title="цель",
               org_id=org_x)
    try:
        resp = client.get(
            "/api/v1/knowledge/explain",
            params={"source": ent_s, "target": ent_t,
                    "organization_id": str(org_x)},
        )
    finally:
        _cleanup_nodes(engine, node_s, node_t, tenants=(org_x,))

    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "NOT_FOUND"


def test_explain_404_cross_org_target_invisible(engine, client):
    """404: target в другой org — узел невидим (нет cross-org leakage)."""
    org_x = uuid4()
    org_y = uuid4()
    node_s = str(uuid4())
    node_t = str(uuid4())
    ent_s, ent_t = str(uuid4()), str(uuid4())
    _seed_node(engine, node_id=node_s, entity_id=ent_s, title="источник",
               org_id=org_x)
    _seed_node(engine, node_id=node_t, entity_id=ent_t, title="цель",
               org_id=org_y)
    _seed_edge(engine, edge_id=str(uuid4()), source_node_id=node_s,
               target_node_id=node_t, org_id=org_x,
               edge_type="REFERENCES", confidence=0.8)
    try:
        resp = client.get(
            "/api/v1/knowledge/explain",
            params={"source": ent_s, "target": ent_t,
                    "organization_id": str(org_x)},
        )
    finally:
        _cleanup_edges(engine, tenants=(org_x,))
        _cleanup_nodes(engine, node_s, node_t, tenants=(org_x, org_y))

    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "NOT_FOUND"


def test_explain_422_missing_target(client):
    """422 QUERY_VALIDATION_ERROR: target обязателен (entity_id не может быть None)."""
    resp = client.get(
        "/api/v1/knowledge/explain",
        params={"source": str(uuid4()), "organization_id": str(uuid4())},
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "QUERY_VALIDATION_ERROR"


def test_explain_422_max_depth_out_of_bounds(client):
    """422 QUERY_VALIDATION_ERROR: max_depth > MAX_TRAVERSAL_DEPTH (6)."""
    resp = client.get(
        "/api/v1/knowledge/explain",
        params={"source": str(uuid4()), "target": str(uuid4()),
                "organization_id": str(uuid4()), "max_depth": 7},
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "QUERY_VALIDATION_ERROR"


# ═══════════════════════════════════════════════════════════════════════
# Provenance — GET /api/v1/knowledge/provenance/{entity_id}
# ═══════════════════════════════════════════════════════════════════════


def test_provenance_200_on_seeded_edge_meta(engine, client):
    """200: provenance из edge.meta инцидентного ребра (strategy/event/doc)."""
    org_x = uuid4()
    node_a = str(uuid4())
    node_b = str(uuid4())
    ent_a, ent_b = str(uuid4()), str(uuid4())
    doc_id = str(uuid4())

    _seed_node(engine, node_id=node_a, entity_id=ent_a, title="сущность",
               org_id=org_x)
    _seed_node(engine, node_id=node_b, entity_id=ent_b, title="источник факта",
               org_id=org_x)
    _seed_edge(
        engine, edge_id=str(uuid4()), source_node_id=node_b,
        target_node_id=node_a, org_id=org_x,
        edge_type="REFERENCES", confidence=0.75,
        meta={"strategy": "enrichment", "source_event": "entity.merged",
              "source_document_id": doc_id, "evidence": {"rule": "inn"}},
    )
    try:
        resp = client.get(
            f"/api/v1/knowledge/provenance/{ent_a}",
            params={"organization_id": str(org_x)},
        )
    finally:
        _cleanup_edges(engine, tenants=(org_x,))
        _cleanup_nodes(engine, node_a, node_b, tenants=(org_x,))

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["entity_id"] == ent_a
    assert len(body["events"]) == 1
    event = body["events"][0]
    assert event["edge_type"] == "REFERENCES"
    assert event["confidence"] == 0.75
    assert event["strategy"] == "enrichment"
    assert event["source_event"] == "entity.merged"
    assert event["source_document_id"] == doc_id
    assert event["evidence"] == {"rule": "inn"}


def test_provenance_404_entity_invisible_in_org_scope(engine, client):
    """404 NOT_FOUND: узел в чужой org — невидим (ADR-005 strict)."""
    org_x = uuid4()
    org_y = uuid4()
    node_a = str(uuid4())
    ent_a = str(uuid4())
    _seed_node(engine, node_id=node_a, entity_id=ent_a, title="сущность",
               org_id=org_y)
    try:
        resp = client.get(
            f"/api/v1/knowledge/provenance/{ent_a}",
            params={"organization_id": str(org_x)},
        )
    finally:
        _cleanup_nodes(engine, node_a, tenants=(org_y,))

    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "NOT_FOUND"


def test_provenance_404_no_incident_edges(engine, client):
    """404 NOT_FOUND: узел есть, но рёбер (источников фактов) нет."""
    org_x = uuid4()
    node_a = str(uuid4())
    ent_a = str(uuid4())
    _seed_node(engine, node_id=node_a, entity_id=ent_a, title="изолированный узел",
               org_id=org_x)
    try:
        resp = client.get(
            f"/api/v1/knowledge/provenance/{ent_a}",
            params={"organization_id": str(org_x)},
        )
    finally:
        _cleanup_nodes(engine, node_a, tenants=(org_x,))

    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "NOT_FOUND"


def test_provenance_422_missing_organization_id(client):
    """422 QUERY_VALIDATION_ERROR: org scope обязателен (ADR-005)."""
    resp = client.get(
        f"/api/v1/knowledge/provenance/{uuid4()}",
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "QUERY_VALIDATION_ERROR"
