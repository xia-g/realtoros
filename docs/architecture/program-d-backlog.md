# Program D — Cleanup Backlog

> **Status:** Backlog (not frozen — items are candidates for Program D execution)
> **Base:** Architecture Freeze v3 (2026-08-02, commit `fd076ff`)
> **Scope:** Dead code removal + automated invariant enforcement (I13)
> **Owner:** Architect (RealtorOS)

Настоящий документ фиксирует **cleanup-задачи Program D**, выявленные при
grep-аудите Architecture Freeze v3 (§1.2, §4.1, §5.3). В отличие от §5.3 Freeze v3
(архитектурные кандидаты), здесь собраны **конкретные исполнительные задачи** с
критериями приёмки. Ни одна задача не меняет замороженные контракты (ADR-051/052,
I13–I15) — они только удаляют мёртвый код и автоматизируют проверку инвариантов.

---

## PD-01 — Удалить dead code: `DocumentPipeline` / `_upsert_edge("refers_to")`

**Файл:** `backend/ai/pipeline/orchestrator.py`

**Что удаляется:**

- Класс `DocumentPipeline` (legacy-путь обработки документов, Step 6 Graph).
- Прямую запись рёбер в `graph_edges`:
  ```python
  await self.graph._upsert_edge(
      document_id, cl.target_id, "refers_to",
      source_type="document", target_type="client",
  )
  ```
  (`refers_to` — неканонический edge_type, нарушает словарь ADR-052 §2.2;
  легаси-маппинг `refers_to` → `REFERENCES` в миграции 046 его покрывает.)

**Доказательство dead code (grep-аудит 2026-08-02, Freeze v3 §4.1):**

```
grep -rn "DocumentPipeline\|backend\.ai\.pipeline" backend/   → 1 вхождение (определение класса)
```

- `DocumentPipeline` **нигде не импортируется** — 0 вхождений вне файла.
- Весь модуль `backend/ai/pipeline/` — legacy; не вызывается из роутов,
  consumer'ов, сервисов или тестов.

**Почему безопасно:**

- Рёбра в production создаёт только `KnowledgeEdgeWriter` (I13, ADR-052).
- Узлы — только `GraphLifecycleService` (через GraphSyncConsumer /
  KnowledgeRuntimeConsumer / EntityResolvedConsumer).
- Удаление не затрагивает Freeze v3 §1.2 таблицу sole writer'а.

**Критерий приёмки:**

- [ ] `backend/ai/pipeline/orchestrator.py` удалён (или модуль `backend/ai/pipeline/` целиком).
- [ ] `grep -rn "DocumentPipeline\|backend\.ai\.pipeline"` → 0 вхождений.
- [ ] `grep -rn "_upsert_edge\|refers_to" backend/` → 0 вхождений (кроме миграции 046 legacy-mapping и словаря EdgeType).
- [ ] Полный прогон тестов зелёный (нет импортов из удалённого модуля).

**Запрещено:**

- НЕ удалять `KnowledgeGraphBuilder._upsert_edge` (`backend/ai/graph/__init__.py`) —
  это bootstrap-путь `POST /knowledge/rebuild` (Freeze v3 §5.2: удаление KnowledgeGraphBuilder требует ADR).

---

## PD-02 — I13 проверка архитектурным тестом/линтером: единственный writer `graph_edges`

**Цель:** автоматизировать инвариант **I13** (ADR-052, Freeze v3 §4) — рёбра
создаёт только `KnowledgeEdgeWriter`. Сейчас I13 проверяется вручную grep-аудитом;
нужен исполняемый guard, ломающий CI при появлении нового писателя.

**Что сделать:**

1. **Grep-тест (pytest) — единственный writer рёбер:**
   - Сканировать `backend/` (исключая `tests/`, миграции) на INSERT/upsert
     в `graph_edges`:
     - `INSERT INTO graph_edges`, `graph_edges (` в SQL-строках;
     - `GraphEdge(` + `session.add`/`add_all`/`execute` в сервисном коде.
   - Разрешённые пути (whitelist):
     - `backend/services/knowledge_edge_writer.py` (`create_edge` / `create_edge_between_entities`);
     - `backend/ai/graph/__init__.py` (`KnowledgeGraphBuilder._upsert_edge` — bootstrap/rebuild);
     - миграции (046 и новее) — схема, не runtime-писатели.
   - Любое другое вхождение → **fail**.

2. **Семантический guard (архитектурный тест):** импортировать
   `KnowledgeEdgeWriter` и убедиться, что ни один сервис вне Knowledge Runtime
   не импортирует `GraphEdge` ORM-модель с целью записи
   (`from backend.models.graph_edge import GraphEdge` вне whitelist → fail).

3. **EdgeType-проверка (опционально, с PD-02.2):** все литеральные edge_type в
   коде принадлежат словарю `EdgeType` (ADR-052 §2.2) — ловит появление
   `refers_to`-подобных строк до миграции CHECK.

**Куда положить:**

- `backend/tests/architecture/test_i13_single_edge_writer.py` (или
  `tests/architecture/` рядом с существующими архитектурными тестами).
- Подключить к CI (шаг test).

**Критерий приёмки:**

- [ ] Тест падает при добавлении прямого писателя `graph_edges` (negative test).
- [ ] Тест зелёный на текущем HEAD `fd076ff`.
- [ ] Задокументирован whitelist (KnowledgeEdgeWriter, KnowledgeGraphBuilder, миграции).
- [ ] I13 в Freeze v3 §4 помечен «Enforced by test» (обновить после реализации).

---

## Связанные кандидаты (из Freeze v3 §5.3, вне скоупа данного backlog)

| Кандидат | Где зафиксирован |
|----------|------------------|
| AI-inferred relationships (ADR-0008 Source 3) | Freeze v3 §5.3 |
| Embedding-based resolution (ADR-0007 Stage 3) | Freeze v3 §5.3 |
| Human-review UI для MEDIUM/LOW resolution | Freeze v3 §5.3 |
| Удаление `KnowledgeRuntimeIntegrator` dead code | Freeze v3 §5.3 |
| Consumer-обёртки для RelationshipEnrichmentService | Freeze v3 §5.3 |
| Organization Domain → граф (G10/G11) | Freeze v3 §5.3 |

---

*Создан 2026-08-02. Base commit `fd076ff`. Синхронизирован с Architecture Freeze v3 (§1.2, §4.1, §5.3).*
