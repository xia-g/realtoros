"""
v2.4 — Incremental Projection Materialization (Program C Wave C, C4).

Optimization over `materialize()`: вместо полного rebuild всех проекций
при каждом `integrate()`, `materialize_incremental()` перестраивает только
проекции, чей ProjectionDigest отличается от сохранённого (STALE/MISSING).

Fresh-проекции (digest совпадает с текущей Revision) пропускаются — 
экономия записи и сохранение детерминизма.

Инварианты (Freeze v2, Projection Invariants):
- P1/P2: проекция по-прежнему выводится из Domain state (revision).
- P4: Store replace-only — пропуск fresh-проекции не нарушает:
  store.put() вызывается только для изменившихся проекций (полная замена).
- P8: детерминизм — digest детерминирован от revision; одинаковое состояние
  → одинаковое решение (skip/rebuild).
- P9: полностью перестраиваемо — materialize_incremental() с пустым store
  эквивалентен materialize().
- P10: ProjectionVersion = f(knowledge_revision, schema_version) — digest
  строится из revision (ProjectionDigest.from_revision).

Зависимости BuildPlan соблюдаются: если зависимость (ENTITY) перестроена,
перестраиваются и downstream-проекции (AGREEMENT → GRAPH → PROVENANCE),
потому что их digest зависит от revision целиком (graph_hash).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from projection.projection import Projection, ProjectionId, ProjectionType
from projection.build_plan import BuildPlan, BuildStep
from projection.projection_registry import ProjectionRegistry
from projection.projection_store import ProjectionStore
from projection.projection_digest import ProjectionDigest
from projection.staleness import StalenessService, StalenessState


@dataclass(frozen=True)
class IncrementalMaterializationResult:
    """Результат инкрементальной материализации."""

    built: tuple[Projection, ...] = field(default_factory=tuple)
    skipped_fresh: tuple[str, ...] = field(default_factory=tuple)
    errors: tuple[str, ...] = field(default_factory=tuple)
    digests: dict[str, ProjectionDigest] = field(default_factory=dict)

    @property
    def rebuilt_count(self) -> int:
        return len(self.built)

    @property
    def skipped_count(self) -> int:
        return len(self.skipped_fresh)


def materialize_incremental(
    domain_state: object,
    registry: ProjectionRegistry,
    store: ProjectionStore,
    plan: BuildPlan | None = None,
) -> IncrementalMaterializationResult:
    """Инкрементальная материализация: перестраивает только STALE/MISSING.

    Args:
        domain_state: KnowledgeRevision (или объект с .revision.snapshot)
        registry: реестр ProjectionBuilder'ов
        store: ProjectionStore (digest-aware)
        plan: BuildPlan; если None — стандартный план 4 проекций

    Returns:
        IncrementalMaterializationResult: built (перестроены), skipped_fresh
        (пропущены — digest актуален), errors, digests.
    """
    if plan is None:
        plan = BuildPlan.custom(steps=(
            BuildStep(projection_type=ProjectionType.ENTITY, depends_on=()),
            BuildStep(projection_type=ProjectionType.AGREEMENT, depends_on=(ProjectionType.ENTITY,)),
            BuildStep(projection_type=ProjectionType.GRAPH, depends_on=(ProjectionType.ENTITY, ProjectionType.AGREEMENT)),
            BuildStep(projection_type=ProjectionType.PROVENANCE, depends_on=(ProjectionType.GRAPH,)),
        ))

    # Digest текущего состояния — одинаков для всех проекций revision
    current_digest = ProjectionDigest.from_revision(domain_state)
    staleness = StalenessService(store)

    built: list[Projection] = []
    skipped: list[str] = []
    errors: list[str] = []
    digests: dict[str, ProjectionDigest] = {}

    for step in plan.steps:
        pt = step.projection_type
        pid = _projection_id(pt, domain_state)
        try:
            # Fresh → пропуск (главная оптимизация C4)
            if store.contains(pid):
                result = staleness.check(pid, current_digest)
                if result.state == StalenessState.FRESH:
                    skipped.append(pt.name)
                    digests[pt.name] = current_digest
                    continue
        except Exception as e:
            errors.append(f"{pt.name}: staleness check failed: {e}")
            continue

        try:
            builder = registry.get(pt)
            if not builder.can_build(domain_state):
                skipped.append(f"{pt.name}:cannot_build")
                continue
            projection = builder.build(domain_state, pid)
            store.put(projection)
            built.append(projection)
            # Digest сохраняется для будущих проверок актуальности
            store.put_digest(pid, current_digest)
            digests[pt.name] = current_digest
        except Exception as e:
            errors.append(f"{pt.name}: build/store failed: {e}")
            continue

    return IncrementalMaterializationResult(
        built=tuple(built),
        skipped_fresh=tuple(skipped),
        errors=tuple(errors),
        digests=digests,
    )


def _projection_id(pt: ProjectionType, domain_state: object) -> ProjectionId:
    """Детерминированный ProjectionId для типа проекции.

    Стабилен для одного revision (P8/P10): id = <type>-<revision_id>.
    Использует revision_id, если доступен; fallback — revision_number
    (без hash() — он нестабилен между процессами).
    """
    revision = getattr(domain_state, "revision", domain_state)
    rid = getattr(revision, "revision_id", None)
    if rid is not None:
        value = str(getattr(rid, "value", rid))
        return ProjectionId(value=f"{pt.name.lower()}-{value[:12]}")
    rn = getattr(getattr(revision, "revision_number", None), "number", 0)
    return ProjectionId(value=f"{pt.name.lower()}-rev{rn}")
