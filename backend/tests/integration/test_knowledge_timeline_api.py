"""D2.5 — Knowledge timeline API: integration smoke (реальный PostgreSQL).

Полный production-путь: route (backend/api/routes/knowledge_query.py) →
KnowledgeReadService.timeline (D2.3) → PostgreSQLKnowledgeRevisionRepository
(D2.5) → реальная таблица knowledge_revisions.

Требует PostgreSQL (как test_knowledge_search_api.py). Прогон:

    PYTHONPATH=/home/xiag/real-estate-os:/home/xiag/real-estate-os/backend \
    python -m pytest backend/tests/integration/test_knowledge_timeline_api.py -q

Acceptance (D2.5): endpoint отвечает 200 с событиями (или 404 NOT_FOUND при
пустых events), но НЕ RuntimeError. Тестовая строка удаляется после прогона.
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


def _admin_dsn() -> str:
    admin_dsn = settings.DATABASE_ADMIN_URL
    if not admin_dsn:
        raise RuntimeError(
            "DATABASE_ADMIN_URL is required: fixtures seed and clean "
            "knowledge_revisions as the admin role (runtime has no DELETE and "
            "writes must carry a tenant)"
        )
    return admin_dsn


def _seed_revision(engine, *, revision_id: str, doc_id: str, org_id,
                   created_at: datetime | None = None) -> None:
    """Insert a test revision as the admin role (tenant = org scope)."""
    ts = created_at or datetime(2026, 8, 1, 10, 0, 0)
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO knowledge_revisions
                    (tenant_id, revision_id, revision_number,
                     source_document_id, created_at,
                     snapshot_graph, metadata)
                SELECT :tenant_id, :revision_id,
                       COALESCE(MAX(revision_number), 0) + 1,
                       :doc_id, :created_at, '{}'::jsonb,
                       CAST(:metadata AS jsonb)
                  FROM knowledge_revisions
                 WHERE tenant_id = :tenant_id
                   AND source_document_id = :doc_id
                """
            ),
            {
                "tenant_id": str(org_id),
                "revision_id": revision_id,
                "doc_id": doc_id,
                "created_at": ts,
                "metadata": f'{{"organization_id": "{org_id}"}}',
            },
        )


def _cleanup_revision(engine, revision_id: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            text("DELETE FROM knowledge_revisions WHERE revision_id = :rid"),
            {"rid": revision_id},
        )


@pytest.fixture(scope="module")
def engine():
    return create_engine(_admin_dsn())


@pytest.fixture(scope="module")
def client():
    """TestClient в ``with``-блоке: один event loop на весь модуль.

    Без ``with`` starlette создаёт НОВЫЙ event loop на каждый запрос, а пул
    async-движка (backend.database.engine) переиспользует соединения между
    loop'ами → RuntimeError "attached to a different loop". ``with``-блок
    держит один portal/loop на все запросы модуля (конвенция как в
    compliance/tests/test_api.py).
    """
    with TestClient(create_app()) as c:
        yield c


def test_timeline_200_with_real_reader(engine, client):
    """Seeded ревизия видна: 200 + событие (не мок, реальный SQL)."""
    entity_id = uuid4()
    org_id = uuid4()
    revision_id = f"d25-{uuid4()}"

    _seed_revision(engine, revision_id=revision_id, doc_id=str(entity_id), org_id=org_id)
    try:
        resp = client.get(
            f"/api/v1/knowledge/timeline/deal/{entity_id}?organization_id={org_id}"
        )
    finally:
        _cleanup_revision(engine, revision_id)

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total"] == 1
    assert body["items"][0]["revision_id"] == revision_id
    assert body["items"][0]["type"] == "knowledge.revision"
    assert body["items"][0]["source_document_id"] == str(entity_id)


def test_timeline_org_scope_no_leak(engine, client):
    """Ревизия другой организации невидима: 404, а не RuntimeError (D2.5)."""
    entity_id = uuid4()
    visible_org = uuid4()
    other_org = uuid4()
    revision_id = f"d25-{uuid4()}"

    _seed_revision(engine, revision_id=revision_id, doc_id=str(entity_id), org_id=visible_org)
    try:
        resp = client.get(
            f"/api/v1/knowledge/timeline/deal/{entity_id}?organization_id={other_org}"
        )
    finally:
        _cleanup_revision(engine, revision_id)

    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "NOT_FOUND"


def test_timeline_empty_db_correct_error_not_runtime_error(client):
    """Пустая БД: 404 NOT_FOUND (пустые events), НЕ RuntimeError (D2.5 smoke)."""
    resp = client.get(
        f"/api/v1/knowledge/timeline/deal/{uuid4()}?organization_id={uuid4()}"
    )
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "NOT_FOUND"


def test_timeline_422_invalid_limit(client):
    """422 QUERY_VALIDATION_ERROR: limit вне границ (MIN_RESULT_LIMIT=1)."""
    resp = client.get(
        f"/api/v1/knowledge/timeline/deal/{uuid4()}?organization_id={uuid4()}&limit=0"
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "QUERY_VALIDATION_ERROR"


def test_timeline_422_inverted_time_range(client):
    """422 QUERY_VALIDATION_ERROR: date_from после date_to (TemporalRange)."""
    resp = client.get(
        f"/api/v1/knowledge/timeline/deal/{uuid4()}?organization_id={uuid4()}"
        "&date_from=2026-08-10T00:00:00Z&date_to=2026-08-01T00:00:00Z"
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "QUERY_VALIDATION_ERROR"


def test_timeline_event_types_and_date_filter(engine, client):
    """event_types/date-фильтры: режут события (D2.6 расширение D2.5 smoke).

    Две ревизии одной сущности с разными created_at. event_types=
    knowledge.revision проходит (все ревизии — события этого типа);
    иной event_type → пусто → 404; date_from/date_to режут по created_at.
    """
    entity_id = uuid4()
    org_id = uuid4()
    rev_old = f"d26-{uuid4()}"
    rev_new = f"d26-{uuid4()}"

    _seed_revision(engine, revision_id=rev_old, doc_id=str(entity_id),
                   org_id=org_id, created_at=datetime(2026, 8, 1, 10, 0, 0))
    _seed_revision(engine, revision_id=rev_new, doc_id=str(entity_id),
                   org_id=org_id, created_at=datetime(2026, 8, 10, 10, 0, 0))
    try:
        # event_types=knowledge.revision → обе ревизии (хронологический порядок).
        resp = client.get(
            f"/api/v1/knowledge/timeline/deal/{entity_id}?organization_id={org_id}"
            "&event_types=knowledge.revision"
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["total"] == 2
        assert [e["revision_id"] for e in body["items"]] == [rev_old, rev_new]

        # event_types другого типа → событий нет → 404 NOT_FOUND.
        resp_other = client.get(
            f"/api/v1/knowledge/timeline/deal/{entity_id}?organization_id={org_id}"
            "&event_types=compliance.check_passed"
        )
        assert resp_other.status_code == 404
        assert resp_other.json()["error"]["code"] == "NOT_FOUND"

        # date-фильтр: только ревизия после 2026-08-05.
        resp_dated = client.get(
            f"/api/v1/knowledge/timeline/deal/{entity_id}?organization_id={org_id}"
            "&date_from=2026-08-05T00:00:00Z"
        )
        assert resp_dated.status_code == 200, resp_dated.text
        body_dated = resp_dated.json()
        assert body_dated["total"] == 1
        assert body_dated["items"][0]["revision_id"] == rev_new
    finally:
        _cleanup_revision(engine, rev_old)
        _cleanup_revision(engine, rev_new)
