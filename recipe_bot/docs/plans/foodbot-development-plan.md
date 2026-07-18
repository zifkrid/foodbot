# FoodBot Stabilization and Next Product Stage Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** стабилизировать текущий семейный MVP, доказать сохранность данных и production-operability, затем выпустить поиск и persisted weekly plan без переписывания FoodBot с нуля.

**Architecture:** сохранить aiogram + service/repository + async SQLAlchemy, но сделать Alembic единственным schema authority, отделить durable draft/plan state от handlers и вынести blocking OCR за ограниченный execution boundary. Новые границы вводятся только там, где они устраняют доказанный дефект.

**Tech Stack:** Python 3.11, aiogram 3, SQLAlchemy 2 async, aiosqlite/SQLite, Alembic, Tesseract/Poppler, OpenAI optional, pytest/pytest-asyncio, Ruff, Mypy, Docker Compose.

## Global Constraints

- Не использовать production credentials/content в tests или CI.
- Перед любым schema/data change создать и восстановить verified SQLite backup.
- Не удалять source uploads без принятой retention policy и recoverable lifecycle.
- Сохранять family isolation во всех queries и callbacks.
- Не включать OCR text, recipe content, Telegram identity или secrets в logs/metrics.
- Каждая bugfix-задача выполняется TDD: red reproduction → minimal fix → focused tests → full gate.
- Python runtime target остаётся 3.11, пока отдельное решение не изменит Docker base.
- OpenAI остаётся optional; local parser fallback сохраняется.
- Новый продуктовый этап начинается только после прохождения production readiness gate.
- Текущий аудит не выполняет этот план, commits, migrations или deployment.

---

## Карта файлов

### Новые целевые файлы

- `pyproject.toml` — Ruff, Mypy, pytest и coverage config.
- dependency lock с hashes, выбранный командой проекта (`requirements.lock` для pip-tools-пути).
- `.gitignore` — secrets, DB, backups, uploads, logs, caches.
- `app/services/draft_service.py` — draft identity/status/idempotency.
- `app/services/upload_policy.py` — MIME/size/page/pixel/text limits.
- `app/services/ocr_executor.py` — bounded worker/timeout interface.
- `app/services/backup_service.py` — SQLite online backup + verify.
- `app/services/plan_state_service.py` — plan state boundary.
- `app/services/telegram_renderer.py` — chunking/pagination-safe output.
- `app/observability.py` — structured redacted logging/metrics.
- `tests/integration/` — async SQLite/use-case/migration tests.
- `tests/handlers/` — synthetic aiogram/FSM/callback tests.
- `tests/contract/` — OCR/LLM adapter contracts.

### Existing files changed by the program

- `app/config.py`, `app/main.py`
- `app/db/database.py`, `app/db/models.py`, `app/db/repositories.py`, `app/db/migrations/versions/`
- `app/services/ingredient_normalizer.py`, `app/utils/text.py`, `app/utils/units.py`
- `app/services/file_storage.py`, `app/services/ocr_service.py`, `app/services/llm_recipe_parser.py`
- `app/services/recipe_service.py`, `app/services/shopping_list_service.py`
- `app/bot/handlers/upload.py`, `planning.py`, `recipes.py`, `edit.py`, `delete.py`, `start.py`
- `app/bot/keyboards.py`, `app/bot/states.py`
- `Dockerfile`, `docker-compose.yml`, `.dockerignore`, `.env.example`, `requirements.txt`
- `README.md`, `docs/vps-deployment.md`, `docs/vps-update.md`, `docs/ux-priorities/`

---

## Phase 1 — стабилизация текущей версии

### Task 1: Contain secrets and data artifacts

**Цель:** исключить accidental VCS/archive/image exposure до дальнейших изменений.

**Files:**

- Create: `.gitignore`
- Modify: `.dockerignore`
- Modify: `.env.example`
- Modify: `README.md`
- Test/CI: secret scan policy в выбранном CI workflow

**Interfaces:**

- Consumes: текущие env keys из `app/config.py`.
- Produces: documented external paths/secret source; clean checkout без runtime data.

- [ ] **Step 1: Зафиксировать inventory без значений**

Проверить keys, data/log/cache paths и реальный remote/history на машине, где существует валидный Git checkout. Не копировать `.env` output в issue/чат.

- [ ] **Step 2: Принять rotation decision**

Если snapshot, архив или VCS был доступен вне trusted boundary, отозвать Telegram token и OpenAI key и записать только дату/оператора rotation, не secret.

- [ ] **Step 3: Добавить ignore policy**

Минимальный набор:

```gitignore
.env
.venv/
__pycache__/
.pytest_cache/
.mypy_cache/
.ruff_cache/
data/
uploads/
backups/
*.log
```

- [ ] **Step 4: Добавить automated scan**

Gate должен падать при secret pattern и при tracked `.env`, `*.db`, upload images/PDF или logs.

- [ ] **Step 5: Проверить**

Run:

```powershell
git status --short
git ls-files .env "data/*" "uploads/*" "backups/*" "*.log"
```

Expected: runtime artifacts не tracked; source changes понятны.

**Acceptance:** deployment получает secrets/data вне checkout; scan green; rotation decision documented.  
**Риски:** потеря доступа при некоординированной rotation.  
**Зависимости:** operator/VCS/VPS access.  
**Commit при разрешённом исполнении:** `security: isolate runtime secrets and data`.

### Task 2: Fix ingredient amounts, Russian target forms, and duplicate plans

**Цель:** вернуть доверие к shopping list до инфраструктурных feature changes.

**Files:**

- Modify: `app/services/ingredient_normalizer.py`
- Modify: `app/utils/text.py`
- Modify: `app/services/shopping_list_service.py`
- Modify: `app/services/recipe_service.py`
- Test: `tests/test_ingredient_normalizer.py`
- Test: `tests/test_shopping_list.py`

**Interfaces:**

- Consumes: raw ingredient string.
- Produces: `ParsedIngredient(raw_text, name, normalized_name, amount, unit)` со стабильным grocery name.

- [ ] **Step 1: Написать failing amount tests**

```python
def test_percentage_before_amount_is_not_used_as_quantity() -> None:
    item = IngredientNormalizer().parse("творог 5% 200 г")
    assert item.normalized_name == "творог"
    assert item.amount == 200
    assert item.unit == "г"
```

- [ ] **Step 2: Написать failing lexicon/phrase tests**

```python
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("молока 200 мл", "молоко"),
        ("паприка 5 г", "паприка"),
        ("сметана 200 г", "сметана"),
        ("тыквенных семечек 30 г", "тыквенные семечки"),
        ("греческого йогурта 200 г", "греческий йогурт"),
    ],
)
def test_common_products_keep_natural_grocery_forms(raw: str, expected: str) -> None:
    assert IngredientNormalizer().parse(raw).normalized_name == expected
```

- [ ] **Step 3: Написать failing duplicate-plan test**

```python
def test_duplicate_recipe_number_does_not_double_amount() -> None:
    assert parse_plan_text("завтраки: 1, 1") == {"breakfast": [1]}
```

- [ ] **Step 4: Запустить red tests**

Run: `python -m pytest tests/test_ingredient_normalizer.py tests/test_shopping_list.py -q`  
Expected before fix: перечисленные новые cases fail.

- [ ] **Step 5: Реализовать minimal deterministic rules**

Сначала noise removal, затем exact amount+unit match, phrase aliases, food lexicon, только затем conservative generic heuristic. Не добавлять morphological dependency без отдельного benchmark.

- [ ] **Step 6: Проверить stored-name repair**

Добавить Recipe fixture с каждым старым плохим `normalized_name`; `ShoppingListService.build()` обязан выдать новые target forms без DB rewrite.

- [ ] **Step 7: Full gate**

Run:

```powershell
python -m pytest -q
python -m compileall app
```

Expected: all tests pass, compile exit 0.

**Acceptance:** все шесть воспроизведённых дефектов и duplicate plan закрыты regressions; существующие 23 tests не сломаны.  
**Риски:** over-merging разных продуктов; смена target form.  
**Зависимости:** согласованная product vocabulary.  
**Commit:** `fix: preserve Russian ingredient names and quantities`.

---

## Phase 2 — сохранность данных и критические проблемы

### Task 3: Establish verified backup and Alembic baseline

**Цель:** гарантировать restore и сделать схему versioned до любых новых таблиц.

**Files:**

- Create: `app/services/backup_service.py`
- Modify: `app/db/database.py`
- Create: `app/db/migrations/versions/0002_schema_alignment.py`
- Modify: `app/bot/handlers/start.py`
- Test: `tests/integration/test_backup_restore.py`
- Test: `tests/integration/test_migrations.py`
- Modify: deployment docs

**Interfaces:**

- Produces: `create_verified_backup(source: Path, destination: Path) -> BackupResult`.
- Produces: startup schema check that refuses outdated DB before polling.

- [ ] **Step 1: Capture schema evidence**

На копии DB сравнить tables, columns, constraints и indexes с metadata и `0001_initial`. Список differences сохранить в migration test fixture.

- [ ] **Step 2: Write backup/restore failing integration test**

Test запускает concurrent write, Online Backup API, открывает копию read-only, выполняет `integrity_check`, `foreign_key_check` и проверяет committed rows.

- [ ] **Step 3: Implement SQLite online backup service**

Использовать `sqlite3.Connection.backup()` в bounded thread либо эквивалент SQLAlchemy-compatible path. После копии открыть destination read-only и проверить.

- [ ] **Step 4: Replace unsafe `/backup` advice**

Команда должна либо запускать verified service только owner, либо сообщать операторский путь без `cp` живой DB.

- [ ] **Step 5: Create alignment migration**

Добавить недостающие indexes/FK policy. Для существующей DB выбрать `stamp` только после exact schema equivalence и verified backup; не stamp вслепую.

- [ ] **Step 6: Stop using `create_all` as upgrade**

Fresh test setup может использовать Alembic; production startup выполняет revision check/controlled migration policy.

- [ ] **Step 7: Verify**

Run:

```powershell
python -m pytest tests/integration/test_backup_restore.py tests/integration/test_migrations.py -q
python -m alembic current
python -m alembic check
```

Expected: restored fixture integrity `ok`; current=head; check exit 0.

**Acceptance:** restore drill доказан; fresh и previous-snapshot upgrade green; no model/migration drift.  
**Риски:** incorrect stamp; SQLite non-transactional DDL.  
**Зависимости:** Task 1 data handling.  
**Commit:** `feat: verify SQLite backups and align Alembic schema`.

### Task 4: Make drafts identifiable and saves idempotent

**Цель:** stale/double callbacks не могут сохранить неправильный или duplicate Recipe.

**Files:**

- Create: `app/services/draft_service.py`
- Modify: `app/db/models.py`
- Create: Alembic revision for `recipe_drafts`
- Modify: `app/bot/handlers/upload.py`
- Modify: `app/bot/keyboards.py`
- Modify: `app/bot/states.py`
- Test: `tests/handlers/test_upload_draft.py`
- Test: `tests/integration/test_draft_idempotency.py`

**Interfaces:**

- `create_draft(family_id, user_id, payload) -> Draft`
- `save_draft(draft_id, family_id, user_id) -> Recipe`
- Status enum: `reviewing`, `saving`, `saved`, `cancelled`, `failed`.

- [ ] **Step 1: Write stale callback test**

A и B создаются последовательно; callback A содержит A ID; current FSM указывает B; result — A сохраняется только если A ещё reviewing, иначе stale response. Никогда не сохраняется B через A button.

- [ ] **Step 2: Write double-save concurrency test**

Два concurrent `save_draft(A)` возвращают один Recipe identity; DB содержит одну запись.

- [ ] **Step 3: Add draft schema and unique idempotency constraint**

Draft содержит owner/family/status/payload/source paths/expiry и optional `saved_recipe_id`.

- [ ] **Step 4: Put draft ID in all callbacks**

Callback length должен укладываться в Telegram limit; использовать compact UUID/token.

- [ ] **Step 5: Disable stale keyboards**

При новом draft/cancel/save старое message keyboard снимается, если доступно.

- [ ] **Step 6: Verify**

Run: `python -m pytest tests/handlers/test_upload_draft.py tests/integration/test_draft_idempotency.py -q`  
Expected: stale/double cases pass.

**Acceptance:** callback связан с конкретным draft; save exactly-once на уровне DB behavior.  
**Риски:** migration payload size; expired drafts/source cleanup.  
**Зависимости:** Task 3.  
**Commit:** `fix: bind upload callbacks to idempotent drafts`.

### Task 5: Enforce transaction/FK/concurrency policy

**Цель:** параллельные события дают один корректный результат или controlled retry.

**Files:**

- Modify: `app/db/database.py`
- Modify: `app/db/repositories.py`
- Modify: `app/services/recipe_service.py`
- Modify: `app/services/auth_service.py`
- Test: `tests/integration/test_concurrency.py`
- Test: `tests/integration/test_foreign_keys.py`

**Interfaces:**

- Repository batch/upsert methods не expose raw transaction control handlers.
- All SQLite connections: `foreign_keys=ON`; documented busy timeout.

- [ ] **Step 1: Write concurrent recipe-number test**
- [ ] **Step 2: Write concurrent family/user/category provisioning test**
- [ ] **Step 3: Write orphan insert rejection and delete cascade tests**
- [ ] **Step 4: Implement atomic counter/upsert or short immediate transaction**
- [ ] **Step 5: Map exhausted retry to stable domain error**
- [ ] **Step 6: Verify**

Run: `python -m pytest tests/integration/test_concurrency.py tests/integration/test_foreign_keys.py -q -x`  
Expected: repeated parallel runs stable; no duplicate/orphan.

**Acceptance:** no raw IntegrityError/lock leaks to handler; DB invariants enforced.  
**Риски:** long write lock; retry amplification.  
**Зависимости:** Task 3/4.  
**Commit:** `fix: enforce SQLite integrity and concurrent writes`.

### Task 6: Replace age-only ProcessLock

**Цель:** исключить второй poller при долгой работе.

**Files:**

- Modify: `app/utils/process_lock.py`
- Modify: `app/main.py`
- Test: `tests/test_process_lock.py`

- [ ] **Step 1:** test old lock + live PID remains owned.
- [ ] **Step 2:** test dead PID recovery.
- [ ] **Step 3:** test former owner cannot delete successor lock.
- [ ] **Step 4:** implement OS lock or PID/liveness/token ownership.
- [ ] **Step 5:** run `python -m pytest tests/test_process_lock.py -q`.

**Acceptance:** multi-process test proves exclusive owner beyond 24 h.  
**Риски:** Windows/Linux semantics differ.  
**Зависимости:** supported deployment OS.  
**Commit:** `fix: keep polling process lock ownership safe`.

---

## Phase 3 — OCR, errors and file lifecycle

### Task 7: Add bounded OCR execution and upload policy

**Цель:** untrusted media не блокирует bot и имеет предсказуемые limits.

**Files:**

- Create: `app/services/upload_policy.py`
- Create: `app/services/ocr_executor.py`
- Modify: `app/services/file_storage.py`
- Modify: `app/services/ocr_service.py`
- Modify: `app/config.py`, `.env.example`
- Modify: `app/bot/handlers/upload.py`
- Test: `tests/test_upload_policy.py`
- Test: `tests/integration/test_ocr_executor.py`
- Contract: `tests/contract/test_ocr_tools.py`

**Interfaces:**

- `validate_download(path, metadata) -> ValidatedUpload`
- `await ocr_executor.extract(paths, deadline) -> str`
- Domain errors: `UploadRejected`, `OCRTimeout`, `OCRUnavailable`.

- [ ] **Step 1:** tests for extension mismatch, MIME, actual size, pages, pixels, OCR chars.
- [ ] **Step 2:** heartbeat test while fake slow OCR runs.
- [ ] **Step 3:** timeout/worker termination test.
- [ ] **Step 4:** implement page-at-a-time OCR with bounded process concurrency.
- [ ] **Step 5:** set explicit config values and fail-fast validation.
- [ ] **Step 6:** verify corrupt JPG/PDF controlled failures.

Run:

```powershell
python -m pytest tests/test_upload_policy.py tests/integration/test_ocr_executor.py -q
python -m pytest tests/contract/test_ocr_tools.py -q
```

**Acceptance:** event loop responsive; hard limits enforced; native timeout terminates work.  
**Риски:** process pool portability; OCR quality at lower DPI.  
**Зависимости:** Task 4 draft lifecycle.  
**Commit:** `feat: bound OCR resources and execution`.

### Task 8: Add file quarantine, retention, and cleanup

**Цель:** cancel/error/delete не создают бесконечные orphan uploads.

**Files:**

- Modify: `app/services/file_storage.py`
- Create: `app/services/file_cleanup_service.py`
- Modify: upload/delete handlers
- Test: `tests/integration/test_file_lifecycle.py`

**Interfaces:**

- `save_quarantined(...) -> UploadHandle`
- `promote(handle, recipe_id) -> StoredSource`
- `schedule_cleanup(source_id, reason)`.

- [ ] **Step 1:** failing cancel/error/partial-album tests.
- [ ] **Step 2:** failing commit-before-promote test.
- [ ] **Step 3:** implement deterministic paths/status and cleanup `finally`.
- [ ] **Step 4:** implement orphan scan dry-run and age threshold.
- [ ] **Step 5:** decide recipe-delete retention explicitly and test it.

**Acceptance:** every file belongs to active draft/recipe or eligible cleanup record; disk-full path mapped safely.  
**Риски:** deleting evidence users expect; DB/file non-atomicity.  
**Зависимости:** Task 4/7.  
**Commit:** `feat: manage uploaded file lifecycle`.

### Task 9: Centralize safe errors, logs, metrics, and LLM policy

**Цель:** любое failure завершает user flow понятно и даёт operator evidence без PII.

**Files:**

- Create: `app/observability.py`
- Modify: all handlers
- Modify: `app/services/llm_recipe_parser.py`
- Modify: `app/main.py`
- Test: `tests/handlers/test_error_mapping.py`
- Contract: `tests/contract/test_llm_parser.py`

**Interfaces:**

- `PublicError(code, user_message, retryable)`
- injected LLM adapter with `parse(text, deadline)`.
- event fields: correlation_id, operation, duration, outcome, error_code.

- [ ] **Step 1:** fault-injection tests download/OCR/LLM/Telegram/DB.
- [ ] **Step 2:** redaction test rejects token/OCR/full_name in records.
- [ ] **Step 3:** explicit LLM timeout/retry/input cap and client close.
- [ ] **Step 4:** stable fallback message; raw exception only protected log.
- [ ] **Step 5:** metrics for upload/save/fallback/failure latency.

**Acceptance:** no hanging status/raw external error; every failure has correlation ID and cleanup; contract tests pass offline.  
**Риски:** accidental content logging; excessive cardinality.  
**Зависимости:** Task 7/8.  
**Commit:** `feat: make operational failures observable and safe`.

---

## Phase 4 — тесты, targeted refactor и reproducibility

### Task 10: Build the project quality gate

**Цель:** clean checkout воспроизводимо проверяет release.

**Files:**

- Create: `pyproject.toml`
- Create: dependency lock
- Modify: `requirements.txt`
- Create/modify: CI workflow
- Organize: `tests/unit`, `tests/integration`, `tests/handlers`, `tests/contract`

- [ ] **Step 1:** зафиксировать Python 3.11 dependency graph с hashes.
- [ ] **Step 2:** configure Ruff rules matching current clean baseline.
- [ ] **Step 3:** configure Mypy Pydantic plugin/ignore policy; сохранить justified initial baseline, запретить рост.
- [ ] **Step 4:** pytest markers и hermetic env, не читать real `.env`.
- [ ] **Step 5:** coverage threshold сначала на critical modules/scenarios, затем total.
- [ ] **Step 6:** CI compile, lint, types, tests, Alembic, secret scan, pip audit, Docker build/SBOM/image scan.

Run:

```powershell
python -m pip install --require-hashes -r requirements.lock
python -m ruff check app tests
python -m mypy app tests
python -m pytest -m "unit or integration" -q
python -m alembic check
docker compose build
```

**Acceptance:** все команды green в clean Linux runner и documented Windows local path.  
**Риски:** noisy type baseline; platform-specific OCR contracts.  
**Зависимости:** Tasks 2–9.  
**Commit:** `ci: add reproducible FoodBot quality gate`.

### Task 11: Introduce only necessary boundaries

**Цель:** уменьшить связность в затронутом коде без big-bang rewrite.

**Files:**

- Modify: `app/services/recipe_service.py`
- Modify: `app/bot/handlers/edit.py`, `recipes.py`, `planning.py`
- Create: `app/services/plan_state_service.py`
- Create: `app/services/telegram_renderer.py`
- Tests: existing + new renderer/state tests

**Interfaces:**

- RecipeService exposes explicit lookup/update methods; handlers не обращаются к `.recipes/.categories`.
- Plan state interface owns selections/TTL/clear.
- Renderer owns 4096 chunking and pagination models.

- [ ] **Step 1:** characterization tests для current cards/plan/navigation.
- [ ] **Step 2:** batch repository methods и убрать N+1.
- [ ] **Step 3:** удалить cross-handler import mutable dict.
- [ ] **Step 4:** выделить renderer и boundary tests 4096.
- [ ] **Step 5:** дедуплировать category vocabulary.

**Acceptance:** query-count reduced; no handler-to-handler mutable import; behavior tests unchanged.  
**Риски:** callback compatibility; over-refactor.  
**Зависимости:** Task 4/10.  
**Commit:** `refactor: isolate plan state and Telegram rendering`.

---

## Phase 5 — документация и production

### Task 12: Update runbooks and perform staging production gate

**Цель:** operator может развернуть, проверить, восстановить и откатить release по проверенным инструкциям.

**Files:**

- Modify: `README.md`
- Modify: `docs/vps-deployment.md`
- Modify: `docs/vps-update.md`
- Modify/archive status: `docs/ux-priorities/`
- Modify: `Dockerfile`, `docker-compose.yml`

- [ ] **Step 1:** non-root container, no-new-privileges, cap drop, read-only root, explicit writable mounts/tmpfs, CPU/RAM/PID limits.
- [ ] **Step 2:** process/functional health, readiness after schema check, alert thresholds.
- [ ] **Step 3:** staging deploy with disposable token/data.
- [ ] **Step 4:** smoke matrix `/start`, auth deny, JPG, PDF, draft stale/double, edit/delete, plan/list, LLM fallback.
- [ ] **Step 5:** backup/restore drill and rollback to previous image+DB compatibility.
- [ ] **Step 6:** update docs only with commands actually run and observed outputs.

**Acceptance:** staging matrix green; restore verified; container/image scan green; documented rollback executed once.  
**Риски:** host volume permissions under non-root; health falsely green.  
**Зависимости:** Tasks 1–11, Docker-capable environment.  
**Commit:** `ops: harden and verify FoodBot deployment`.

---

## Phase 6 — следующий продуктовый этап

### Task 13: Add family-scoped search

**Цель:** пользователь находит рецепт без category/number memory.

**Files:**

- Modify: `app/db/repositories.py`
- Modify: `app/services/recipe_service.py`
- Create: `app/bot/handlers/search.py`
- Modify: `app/main.py`, `app/bot/keyboards.py`
- Create: index/FTS Alembic revision as justified by benchmark
- Test: `tests/integration/test_recipe_search.py`
- Test: `tests/handlers/test_search.py`

**Interfaces:**

- `search(family_id: int, query: str, limit: int, cursor: str | None) -> SearchPage`.

- [ ] **Step 1:** tests title, ingredient, normalized Russian form, family isolation, pagination/no-result.
- [ ] **Step 2:** implement safe normalized query and batch eager loading.
- [ ] **Step 3:** Telegram button/command with page callbacks bound to query session.
- [ ] **Step 4:** measure query plan at 100/1,000/10,000 synthetic recipes before FTS decision.

**Acceptance:** top 10 results family-scoped; callback/page deterministic; latency target documented from benchmark.  
**Риски:** ranking/morphology; large callback state.  
**Зависимости:** production gate, renderer/pagination.  
**Commit:** `feat: search family recipes`.

### Task 14: Design and build persisted weekly menu

**Цель:** заменить ephemeral selection одним active family plan по дням/meal slots.

**Design gate:** перед кодом провести отдельный `brainstorming` spec с Telegram UX, ownership, archive и concurrency; получить подтверждение пользователя.

**Files after approval:**

- Modify: `app/db/models.py`
- Create: Alembic revision for `plans`, `plan_items`
- Create: `app/services/weekly_plan_service.py`
- Modify: planning handlers/keyboards/states
- Test: `tests/integration/test_weekly_plan.py`
- Test: `tests/handlers/test_weekly_plan.py`

**Interfaces:**

- `get_or_create_active_plan(family_id) -> Plan`
- `assign_recipe(plan_id, day, meal_slot, recipe_id, actor_id)`
- `archive_plan(plan_id)`
- `build_shopping_list(plan_id)`.

- [ ] **Step 1:** approved design/spec.
- [ ] **Step 2:** model/migration tests.
- [ ] **Step 3:** service TDD for assign/remove/archive/restart/family isolation/concurrency.
- [ ] **Step 4:** Telegram navigation/pagination and clear confirmations.
- [ ] **Step 5:** analytics events без content.

**Acceptance:** plan survives restart; no cross-family access; duplicate callbacks idempotent; list totals correct.  
**Риски:** Telegram UX complexity; plan conflict between family members.  
**Зависимости:** Task 13 metrics/search, production baseline.  
**Commit:** `feat: persist weekly family meal plans`.

### Task 15: Add persisted shopping checklist and manual items

**Цель:** превратить generated text в конечный инструмент покупки.

**Design gate:** отдельное согласование ownership (family vs shopper), snapshot semantics и archive.

**Files after approval:**

- Modify: DB models + Alembic
- Create: `app/services/shopping_session_service.py`
- Modify: planning renderer/handlers
- Test: integration/handler concurrency suite

- [ ] **Step 1:** snapshot generated list from plan with source trace.
- [ ] **Step 2:** idempotent toggle bought.
- [ ] **Step 3:** add/remove manual item.
- [ ] **Step 4:** progress/pagination/archive.
- [ ] **Step 5:** test concurrent family updates and restart.

**Acceptance:** checklist state persists; manual/generated items distinguishable; totals immutable or explicitly regenerated.  
**Риски:** stale list after recipe/plan changes; callback concurrency.  
**Зависимости:** Task 14.  
**Commit:** `feat: add persistent shopping checklist`.

---

## Final verification gate

- [ ] Re-read [`docs/audit/foodbot-prioritized-backlog.md`](../audit/foodbot-prioritized-backlog.md) and map every P0/P1 item to a completed task.
- [ ] Search plan/execution output for unresolved placeholders or skipped acceptance criteria.
- [ ] Fresh clean environment dependency install.
- [ ] Compile, Ruff, configured Mypy.
- [ ] Unit/integration/handler/contract tests with exact counts.
- [ ] Alembic current/check and fresh/upgrade fixtures.
- [ ] Docker build, SBOM, vulnerability/policy scan.
- [ ] Staging E2E and backup/restore/rollback.
- [ ] Confirm source/data hashes and no secret/log/content artifacts in VCS.
- [ ] Only then assess production status again.

## Handoff

Plan saved here intentionally without execution. После отдельного подтверждения доступны два режима:

1. **Subagent-Driven** — отдельный исполнитель на задачу и review gates.
2. **Inline Execution** — выполнение по phase с checkpoint после каждого independently testable task.

