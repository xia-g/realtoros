"""
Tests — v2.4 Incremental Projection Materialization (Program C Wave C, C4).

Covers:
- ProjectionDigest.from_revision(): детерминированный digest из
  (revision_id, revision_number) — баг-фикс: раньше использовался
  str(hash(graph)) (нестабилен между процессами / TypeError на dict).
- materialize_incremental: первый проход строит всё (MISSING).
- materialize_incremental: та же revision → второй проход пропускает (FRESH).
- materialize_incremental: новая revision → перестроение (STALE).
- P9: инкрементальная материализация с пустым store == полная materialize().
- Изоляция ошибок: сломанный builder не роняет остальные проекции.
- _projection_id: детерминированный id (revision_id; fallback — revision_number).

DDD-паттерн: реальные Domain-объекты (KnowledgeRevision) + MemoryProjectionStore,
как в test_v2_1_5_materialization.py.
"""
from __future__ import annotations

from domain.business_relationship.knowledge_revision import KnowledgeRevision
from domain.business_relationship.knowledge_revision_id import KnowledgeRevisionId
from domain.business_relationship.knowledge_revision_number import KnowledgeRevisionNumber
from domain.business_relationship.knowledge_snapshot import KnowledgeSnapshot
from domain.business_relationship.knowledge_graph import KnowledgeGraph
from domain.business_relationship.kg_provenance import KnowledgeProvenance, ProvenanceChain
from domain.business_relationship.kg_provenance_source import ProvenanceSourceType
from domain.business_relationship.kg_provenance_link import ProvenanceLink
from domain.business_relationship.ke_explanation import GraphExplanation
from domain.business_relationship.ke_explanation_id import ExplanationId
from domain.business_relationship.kg_provenance_id import ProvenanceId

from projection.projection import ProjectionType
from projection.projection_registry import ProjectionRegistry
from projection.projection_digest import ProjectionDigest
from projection.build_plan import BuildPlan, BuildStep

from infrastructure.memory_store import MemoryProjectionStore

from application.knowledge_persistence.materialization import (
    materialize,
    MaterializedEntityBuilder,
    MaterializedAgreementBuilder,
    MaterializedGraphBuilder,
    MaterializedProvenanceBuilder,
)
from application.knowledge_persistence.incremental_materialization import (
    materialize_incremental,
    _projection_id,
)


def _make_graph() -> KnowledgeGraph:
    return KnowledgeGraph()


def _make_provenance() -> KnowledgeProvenance:
    link = ProvenanceLink(
        graph_node_id="n1", source=ProvenanceSourceType.DOCUMENT, confidence=1.0,
    )
    return KnowledgeProvenance(
        provenance_id=ProvenanceId(value="p1"),
        chain=ProvenanceChain(links=[link]),
    )


def _make_revision(rid: str = "mat-test-001", rn: int = 42) -> KnowledgeRevision:
    snapshot = KnowledgeSnapshot(
        graph=_make_graph(),
        provenance=_make_provenance(),
        explanation=GraphExplanation(
            explanation_id=ExplanationId(value="e1"),
            graph_node_id="n1",
            steps=(),
            overall_confidence=0.95,
            metadata={},
        ),
    )
    return KnowledgeRevision(
        revision_id=KnowledgeRevisionId(value=rid),
        revision_number=KnowledgeRevisionNumber(number=rn),
        snapshot=snapshot,
        metadata={"source": "test", "entity_count": 2},
    )


def _make_registry() -> ProjectionRegistry:
    reg = ProjectionRegistry()
    reg.register(MaterializedEntityBuilder())
    reg.register(MaterializedAgreementBuilder())
    reg.register(MaterializedGraphBuilder())
    reg.register(MaterializedProvenanceBuilder())
    return reg


def _make_store() -> MemoryProjectionStore:
    return MemoryProjectionStore()


# ── ProjectionDigest (баг-фикс C4) ──

def test_digest_from_revision_is_deterministic():
    """Digest не падает на dict-метаданных и детерминирован от revision."""
    rev = _make_revision(rid="digest-001", rn=7)
    d1 = ProjectionDigest.from_revision(rev)
    d2 = ProjectionDigest.from_revision(rev)

    assert d1 == d2
    assert d1.revision_id == "digest-001"
    assert d1.revision_number == 7
    # graph_hash строится из (revision_id, revision_number), а не hash(graph)
    assert d1.graph_hash == "digest-001:7"
    # metadata_hash — детерминированная сериализация (json sort_keys)
    assert d1.metadata_hash == '{"entity_count": 2, "source": "test"}'


def test_digest_differs_across_revisions():
    """Разные revision → разные digest (STALE-детекция)."""
    rev1 = _make_revision(rid="digest-001", rn=1)
    rev2 = _make_revision(rid="digest-002", rn=1)  # другой id, тот же номер
    rev3 = _make_revision(rid="digest-001", rn=2)  # тот же id, другой номер

    d1 = ProjectionDigest.from_revision(rev1)
    assert d1 != ProjectionDigest.from_revision(rev2)
    assert d1 != ProjectionDigest.from_revision(rev3)


def test_digest_from_revision_no_hash_crash():
    """Регрессия бага: hash(graph) кидал TypeError (dict unhashable).

    Граф/метаданные содержат dict/list — digest строится без hash().
    """
    rev = _make_revision()
    digest = ProjectionDigest.from_revision(rev)
    assert digest.graph_hash
    assert digest.metadata_hash


def test_digest_empty():
    d = ProjectionDigest.empty()
    assert d.is_empty
    assert d.revision_number == -1


# ── materialize_incremental ──

def test_first_pass_builds_all():
    """Пустой store → все проекции построены (MISSING), digest сохранены."""
    rev = _make_revision()
    reg = _make_registry()
    store = _make_store()

    result = materialize_incremental(rev, reg, store)

    assert len(result.errors) == 0, f"Errors: {result.errors}"
    assert result.rebuilt_count >= 4, f"Expected >=4, got {result.rebuilt_count}"
    types = {p.projection_type for p in result.built}
    assert ProjectionType.ENTITY in types
    assert ProjectionType.GRAPH in types
    assert ProjectionType.PROVENANCE in types
    # Digest сохранены для будущих проверок
    for p in result.built:
        assert store.get_digest(p.projection_id) is not None


def test_second_pass_skips_fresh():
    """Та же revision → второй проход пропускает всё (FRESH)."""
    rev = _make_revision()
    reg = _make_registry()
    store = _make_store()

    first = materialize_incremental(rev, reg, store)
    second = materialize_incremental(rev, reg, store)

    assert first.rebuilt_count >= 4
    assert second.rebuilt_count == 0, f"Expected 0 rebuilds, got {second.rebuilt_count}"
    assert second.skipped_count >= 4
    assert len(second.errors) == 0


def test_new_revision_rebuilds_stale():
    """Новая revision → проекции перестраиваются (digest не совпал)."""
    rev1 = _make_revision(rid="stale-001", rn=1)
    rev2 = _make_revision(rid="stale-002", rn=2)
    reg = _make_registry()
    store = _make_store()

    materialize_incremental(rev1, reg, store)
    second = materialize_incremental(rev2, reg, store)

    assert second.rebuilt_count >= 4, f"Expected rebuild, got {second.rebuilt_count}"
    assert len(second.errors) == 0


def test_incremental_equals_full_on_empty_store():
    """P9: инкрементальная материализация на пустом store эквивалентна materialize()."""
    rev = _make_revision()
    reg = _make_registry()

    full_store = _make_store()
    inc_store = _make_store()

    full = materialize(rev, reg, full_store)
    inc = materialize_incremental(rev, reg, inc_store)

    assert len(inc.errors) == 0
    full_types = {p.projection_type for p in full.built}
    inc_types = {p.projection_type for p in inc.built}
    assert full_types == inc_types
    assert full_store.count == inc_store.count


def test_error_isolation():
    """Сломанный builder не роняет остальные проекции; ошибка записывается."""
    rev = _make_revision()
    reg = _make_registry()
    store = _make_store()
    reg._builders.pop(ProjectionType.AGREEMENT, None)

    result = materialize_incremental(rev, reg, store)

    assert len(result.errors) >= 1
    assert result.rebuilt_count >= 3
    types = {p.projection_type for p in result.built}
    assert ProjectionType.ENTITY in types
    assert ProjectionType.GRAPH in types


def test_custom_plan_respected():
    """Кастомный BuildPlan (только ENTITY) строится, остальное — нет."""
    rev = _make_revision()
    reg = _make_registry()
    store = _make_store()
    plan = BuildPlan.custom(
        steps=(BuildStep(projection_type=ProjectionType.ENTITY, depends_on=()),)
    )

    result = materialize_incremental(rev, reg, store, plan=plan)

    assert len(result.errors) == 0
    assert result.rebuilt_count == 1
    assert result.built[0].projection_type == ProjectionType.ENTITY


def test_projection_id_deterministic():
    """_projection_id: revision_id; fallback — revision_number (без hash())."""
    rev = _make_revision(rid="pid-abc123", rn=5)
    pid = _projection_id(ProjectionType.ENTITY, rev)
    assert pid.value == "entity-pid-abc123"
    assert _projection_id(ProjectionType.ENTITY, rev) == pid

    # Fallback: объект без revision_id, но с revision_number
    class BareRevision:
        revision_number = KnowledgeRevisionNumber(number=9)

    pid2 = _projection_id(ProjectionType.GRAPH, BareRevision())
    assert pid2.value == "graph-rev9"
