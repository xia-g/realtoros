# ADR-043 Review — Decision vs Implementation (Program D, Knowledge Intelligence D2.2–D2.4)

```yaml
Review Date:    2026-08-05
HEAD:           e333b38 (D2.4 — Knowledge API)
Branch:         epic3-stream-a-lifecycle-hardening
Freeze:         v4 (2026-08-02)
Scope:          D2.2 Knowledge Query Model / D2.3 Knowledge Read Layer / D2.4 Knowledge API
Verdict:        ACCEPTED (с уточнением по предмету ревью — см. §0)
Architecture changes: 0
Tests:          152/152 D2-тестов ✅ (2 pre-existing failures в legacy AI-тестах, вне scope)
```

## 0. Важное уточнение предмета ревью ⚠️

**ADR-043 в репозитории — «Automation Bounded Context» (B5 Business Automation, статус Draft, 2026-07-31).** Он НЕ является решающим документом для Knowledge Query Model / Read Layer / Knowledge API. Реализация D2.2–D2.4 опирается на другой decision-set:

| Документ | Роль | Статус |
|----------|------|:------:|
| `docs/epics/program-d/d2-knowledge-intelligence/proposal.md` (D2.1) | 12 зафиксированных пунктов: границы, источники чтения, контракты, org scope, пагинация, I15 | Draft (READY WITH CONDITIONS) |
| ADR-051 (Entity Resolution Contract) | Identity resolution перед traversal; контракт `entity.resolved` | Accepted |
| ADR-052 (Single Edge Writer) | KnowledgeEdgeWriter — sole writer `graph_edges` (I13) | Accepted |
| Architecture Freeze v4 | Инварианты I13/I14/I15, B4-пагинация, Ownership Matrix, Knowledge Query API контракты | Frozen |

Ревью ниже проверяет **фактический decision-set D2.2–D2.4** (D2.1 + ADR-051/052 + Freeze v4) против реализации. ADR-043 (Automation) — Draft без реализации, к данной ветке отношения не имеет; рекомендация по нему в §6.

---

## 1. Decision Verification

| # | Decision (D2.1 / ADR-051 / ADR-052 / Freeze v4) | Implementation | Status |
|---|-----------------------------------------------|----------------|:------:|
| D1 | D2.2 Knowledge Query Model — 5 типов запросов (search / relation / timeline / explainability / provenance) + value objects + response contracts, immutable | `backend/application/knowledge/query.py` (1185 строк): `KnowledgeSearchQuery`, `RelationQuery`, `TimelineQuery`, `ExplainabilityQuery`, `ProvenanceQuery`; value objects `KnowledgeSubject`, `EntityReference`, `SourceReference`, `TemporalRange`, `TraversalLimit`, `KnowledgeCursor`, `ConfidenceThreshold`; результаты `KnowledgeSearchResult` / `RelationResult` / `TimelineResult` / `ExplanationResult` / `ProvenanceResult`; все `@dataclass(frozen=True)` | ✅ |
| D2 | Query-модель не выполняет SQL / traversal / resolution — только валидация и сериализация | Ноль SQL-импортов, ноль DML-литералов в `query.py`; `KnowledgeSubject` несёт `resolved_identity` как read-state, сам resolution не вычисляет (docstring + код) | ✅ |
| D3 | D1 SearchRequest/SearchResult НЕ расширяются — отдельные knowledge-контракты (граница D1 vs D2) | Отдельные классы в `query.py`; нет импортов из `backend.application.query` (D1); `KnowledgeSearchQuery` имеет собственную структуру (subject, filters, cursor, org scope) | ✅ |
| D4 | Entity Resolution (ADR-051) — отдельная read-граница: `KnowledgeSubject` несёт уже разрешённую identity | `resolved_identity` — опциональное поле, default = `str(entity_id)`; ни один слой не вызывает `EntityResolutionService` | ✅ |
| D5 | D2.3 Knowledge Read Layer — read-only оркестратор, НЕ содержит SQL и НЕ выполняет traversal | `backend/application/knowledge/read_service.py` (468 строк): делегирует `KnowledgeQueryService.search/explain/get_entity`, `GraphTraversalService.neighbors`, `KnowledgeRevisionReader.list_for_entity` (Protocol); ноль SQL | ✅ |
| D6 | Переиспользование graph services БЕЗ дублирования (D2.1 §3.3: «Чтение через существующие сервисы») | ReadService инжектит существующие `KnowledgeQueryService` + `GraphTraversalService` (Program C Wave C/D); traversal/search-логика не переписана | ✅ |
| D7 | D2.4 Knowledge API — тонкие HTTP-адаптеры, роуты без graph/SQL/ranking-логики | `backend/api/routes/knowledge_query.py` (575 строк): 5 endpoint'ов, только query-param → D2.2 модель → ReadService → B4-ответ; AST-тест `test_routes_source_is_read_only_ast` запрещает write-импорты и DML-литералы | ✅ |
| D8 | Superseded Wave D `/search` + `/explain` из `knowledge.py` удаляются (переезд в query-слой) | Коммит e333b38: удалены `search_graph` и `explain` из `backend/api/routes/knowledge.py`; остался только legacy `POST /search` (KnowledgeSearchService, вне контракта Freeze v4 §4.1) | ✅ |
| D9 | Read-only архитектура (I15): query-слой только SELECT, ни записей, ни событий, ни consumer'ов | Grep-аудит `backend/application/knowledge/`: 0 INSERT/UPDATE/DELETE/commit/flush/add; `GraphTraversalService` и `KnowledgeQueryService` — только SELECT; поведенческий тест `test_all_endpoints_never_write` (session.add/commit/flush/delete/execute не вызываются) | ✅ |
| D10 | Organization scope (ADR-005): `organization_id` обязателен, строгий boundary | `_require_org_scope()` в `query.py` → 422 при None; проброс `{organization_id}` во все нижележащие сервисы; API-тесты 422-org-scope на всех 5 endpoint'ах | ✅ |
| D11 | Стандартные API-контракты B4 `{items, total, limit, offset}` | `schemas.py`: `KnowledgeSearchPageSchema` / `RelationPageSchema` / `TimelinePageSchema`; explain/provenance — единичные результаты (по контракту); offset/limit корректны | ✅ |
| D12 | Жёсткие границы traversal (D2.1 §10.1): depth ≤ 6, result limit ≤ 1000, edge_types whitelist | `MAX_TRAVERSAL_DEPTH = 6`, `MAX_RESULT_LIMIT = 1000`, `KNOWN_EDGE_TYPES = {SAME_AS, BELONGS_TO, REFERENCES, MENTIONED_IN}` (совпадает с D2.1 §10.2 и срезом ADR-052 словаря) | ✅ |
| D13 | Pagination: cursor XOR page-based; детерминированная сортировка с tie-breaker (P8) | `KnowledgeSearchQuery.__post_init__` запрещает cursor+page одновременно; `with_tie_breaker()` всегда завершает сортировку `(entity_id, ASC)` | ✅ |

**Итог §1: 13/13 решений реализованы. Расхождений нет.**

---

## 2. Invariants Verification (grep-аудит)

| Инвариант | Проверка | Результат |
|-----------|----------|:---------:|
| Query layer никогда не пишет в БД | `grep INSERT/UPDATE/DELETE/commit/flush/add` по `backend/application/knowledge/` | ✅ 0 совпадений |
| KnowledgeEdgeWriter — единственный writer рёбер (I13 / ADR-052) | Греп `create_edge/upsert_edge/add_edge` по backend (excl .venv): активные пути — `knowledge_edge_writer.py` (определение), `entity_resolved_consumer.py` (вызов через writer), `relationship_enrichment.py` (вызовы через `self._writer`), `ai/graph/__init__.py` (`_upsert_edge` — bootstrap, разрешён I13), `ai/pipeline/orchestrator.py` (dead code, 0 импортов, PD-01 по Freeze v4), `knowledge_step.py` (конструирует in-memory `GraphEdge` доменные объекты, не пишет в `graph_edges`) | ✅ |
| Read Layer использует только projections / read-сервисы | ReadService импортирует только `graph_traversal` + `knowledge_query`; `KnowledgeRevisionReader` — read-only Protocol | ✅ |
| GraphTraversalService не модифицирует состояние | `services/knowledge/graph_traversal.py`: только SELECT + локальные `visited`/`seen`-множества; 0 DML/commit/flush | ✅ |
| Router → Application → Read Layer | `routes/knowledge_query.py` → `KnowledgeReadService` (application) → graph services; ни один роут не вызывает сервисы напрямую | ✅ |
| Нет обхода ownership | Импорты knowledge-модулей: только `backend.application.knowledge.*`, `backend.core.exceptions`, `backend.services.knowledge.*`, `backend.api.dependencies` — ни одного write-сервиса (document/deal/workflow/accounting) | ✅ |
| I15 автоматизирован | AST-тест + поведенческий тест в `test_knowledge_api.py` (25 тестов) | ✅ |

**Итог §2: все 6 проверок — чисто.**

---

## 3. Boundary Verification (новые зависимости)

| Запрещённая граница (knowledge → write-side) | Проверка | Результат |
|----------------------------------------------|----------|:---------:|
| knowledge → document writes | Grep импортов `document_service`, document write-репозиториев из knowledge-модулей | ✅ нет |
| knowledge → deal writes | Grep `deal_service`, `deal_lifecycle`, `advance` из knowledge-модулей | ✅ нет |
| knowledge → workflow writes | Grep `playbook`, `checkpoint_service`, workflow write-сервисов | ✅ нет |
| knowledge → accounting writes | Grep `accounting`, ledger/posting write-сервисов | ✅ нет |
| knowledge → SLA / compliance writes | Grep `sla_service`, `compliance` | ✅ нет (только упоминание `workflow` как SubjectType enum) |

Полный список импортов knowledge-слоя (единственные зависимости): `errors`, `query`, `read_service`, `schemas`, `graph_traversal`, `knowledge_query`, `core.exceptions`, `api.dependencies`. **Новых write-зависимостей нет.**

---

## 4. API Contract Verification (D2.4)

| Endpoint | B4-пагинация | Org scope | 404 | 422 | OpenAPI | Тесты |
|----------|:---:|:---:|:---:|:---:|:---:|:---:|
| `GET /api/v1/knowledge/search` | ✅ `{items,total,limit,offset}` | ✅ | ✅ `NotFoundError` | ✅ `KnowledgeQueryValidationError` | ✅ `KnowledgeSearchPageSchema` | ✅ 200/404/422/org/forward |
| `GET /api/v1/knowledge/relations` | ✅ | ✅ | ✅ | ✅ (edge_types, sort) | ✅ `RelationPageSchema` | ✅ |
| `GET /api/v1/knowledge/timeline/{subject_type}/{subject_id}` | ✅ | ✅ | ✅ | ✅ (subject_type, UUID) | ✅ `TimelinePageSchema` | ✅ |
| `GET /api/v1/knowledge/explain` | единичный (по контракту) | ✅ | ✅ | ✅ | ✅ `ExplanationResultSchema` | ✅ |
| `GET /api/v1/knowledge/provenance/{entity_id}` | единичный (по контракту) | ✅ | ✅ | ✅ | ✅ `ProvenanceResultSchema` | ✅ |

- **Регистрация:** `backend/api/router.py` → `api_router.include_router(knowledge_query_router, prefix="", tags=["Knowledge"])`; router prefix `/knowledge`, глобальный prefix `/api/v1` → путь `/api/v1/knowledge/...` (совпадает с Freeze v4 §4.1). ✅
- **Error-контракт B4:** 422 — `KnowledgeQueryValidationError` (code `QUERY_VALIDATION_ERROR`, переиспользует зарегистрированный статус 422, правка error_handlers не требовалась); 404 — `NotFoundError`. ✅
- **Юнит-тесты:** 152 passed (`test_query_model.py` 101, `test_read_service.py` 17, `test_knowledge_api.py` 25) — запущено и подтверждено. ✅
- **Интеграционные тесты D2.4:** ⚠️ **отсутствуют.** `tests/integration/test_knowledge_search_api.py` / `test_knowledge_explorer_api.py` — legacy-тесты, импортируют несуществующий пакет `application.knowledge_persistence` (dead). Покрытие новых endpoint'ов — только unit-уровень с мок-сессией. Ожидается в D2.6 (интеграционная верификация). ⚠️
- **Timeline production-wiring:** ⚠️ `KnowledgeReadService(session=session)` создаётся без `revisions_reader`; `PostgreSQLKnowledgeRevisionRepository` (адаптер `knowledge_revisions`) **не реализован** — пакет `backend/infrastructure/knowledge_persistence/` отсутствует в дереве. В production `GET /timeline/...` упадёт с `RuntimeError` («requires an injected revisions_reader»). Деферрал задокументирован в docstring роута («D2.5 wiring»), в тестах endpoint мокается на уровне класса. ⚠️

---

## 5. Architecture Diff

| Проверка | Ожидание | Факт |
|----------|:--------:|:----:|
| Новые bounded contexts | нет | ✅ нет — Knowledge Intelligence остаётся в Knowledge Runtime (ADR-050 deferred по Freeze v4); Automation (ADR-043) — отдельная ветка B5, Draft, без реализации |
| Ownership изменения | нет | ✅ нет — Ownership Matrix v4 не тронута; sole writers I13 (KnowledgeEdgeWriter / GraphLifecycleService) сохранены |
| Новые ADR-level решения | нет | ✅ нет — D2.1 §15: «No new ADRs required»; ADR-051/052 используются as-is; в коммитах D2.2–D2.4 нет изменений `docs/adr/*` |
| Canonical sources изменения | нет | ✅ нет — I3 (`public.document_intake`) не затронут; D2 ничего не пишет |
| Новые writers | нет | ✅ нет — писатели рёбер/узлов не добавлены; query-слой read-only |

**Архитектурных изменений: 0.**

---

## 6. ADR Status Decision

### Вердикт: **ACCEPTED** (для decision-set D2.2–D2.4 = D2.1 proposal + ADR-051 + ADR-052 + Freeze v4)

**Обоснование:** 13/13 решений D2.1 реализованы без расхождений; инварианты I13/I14/I15 подтверждены grep-аудитом и исполняемыми тестами; границы не нарушены; API-контракты (B4, org scope, 404/422, OpenAPI) совпадают со спецификацией; архитектурный diff = 0. Реализация полностью соответствует решению — расхождений, требующих нового ADR, нет.

### Рекомендация по ADR-043 (Automation Bounded Context) — отдельно

ADR-043 (Automation, B5) остаётся **Draft**: его решение (automation_tasks, TaskOrchestrator, ReminderService, EscalationService, AutomationScheduler, idempotency) **не реализовано** — B5 не входит в данную ветку. Никаких действий по ADR-043 в рамках Program D не требуется; статус не менять (вне scope ревью).

### Action Items

| # | Item | Severity | Target |
|---|------|:--------:|--------|
| 1 | **Timeline production-wiring:** реализовать `KnowledgeRevisionReader` адаптер (`PostgreSQLKnowledgeRevisionRepository`, пакет `knowledge_persistence`) и инжектить его в `KnowledgeReadService` в роуте `/timeline`; иначе production-вызов → RuntimeError 500 | High | D2.5 |
| 2 | **Интеграционные тесты D2.4:** добавить integration-тесты для 5 endpoint'ов (сейчас только unit с мок-сессией); legacy `test_knowledge_search_api.py` / `test_knowledge_explorer_api.py` импортируют несуществующий пакет (dead) — починить или удалить | Medium | D2.6 |
| 3 | **Нейминг предмета ревью:** в документации Program D зафиксировать, что decision-set Knowledge Intelligence = D2.1 + ADR-051/052 (не ADR-043); ADR-043 относится к B5 Automation | Low | Docs |
| 4 | Pre-existing: `tests/unit/ai/test_graph_integrity.py::TestUpsertEdge` (2 теста) падают из-за отсутствия `@pytest.mark.asyncio` — дефект до D2 (файл не менялся в ветке), вне scope, зафиксировать в backlog | Low | Backlog |

**НЕ менялись:** код (0 изменений), статус ADR (только рекомендация в этом документе).
