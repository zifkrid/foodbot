# FoodBot: code review

## Итог

Независимый read-only review и основной аудит не подтвердили critical-дефектов. Подтверждены high-проблемы в draft idempotency, normalization/amount parsing, OCR resource handling, backup guidance, schema lifecycle и secret/data hygiene. Текущая suite проходит, но не покрывает ни один из этих end-to-end механизмов.

Severity означает:

- **critical** — подтверждённая эксплуатация/потеря данных уже происходит или доступна без существенных условий;
- **high** — реалистичный риск неверных данных, серьёзного outage/утечки или невозможности безопасного релиза;
- **medium** — надёжность, масштабирование, сопровождение или edge case с заметным ущербом;
- **low** — ограниченная проблема качества/ясности.

## 1. Findings

### CR-01 — HIGH — stale callback может сохранить не тот черновик и save не идемпотентен

**Файлы:** [`app/bot/handlers/upload.py:36`](../../app/bot/handlers/upload.py#L36), [`app/bot/handlers/upload.py:108`](../../app/bot/handlers/upload.py#L108), [`app/bot/handlers/upload.py:130`](../../app/bot/handlers/upload.py#L130), [`app/bot/keyboards.py:85`](../../app/bot/keyboards.py#L85).

**Проблема:** новый upload разрешён в любом FSM state и перезаписывает один набор `category_id/parsed_recipe/ocr_text`. Callback data постоянны (`upload:save`, `upload:cancel`) и не содержат draft/message ID. `save_draft()` читает текущий state, а не draft, показанный в сообщении.

**Практический риск:** A показан, затем B перезаписал state; клик «Сохранить» на сообщении A сохранит B. Double-click/повторная доставка может запустить два insert.

**Исправление:** draft UUID + owner/family/status; ID в callback; atomic `reviewing → saving → saved`; stale callback rejection; idempotency unique key; снимать клавиатуру старого draft.

**Regression:** обязателен — два draft и клик по старому; concurrent double-save создаёт ровно одну правильную Recipe.

### CR-02 — HIGH — количество и русские product forms повреждаются

**Файлы:** [`app/services/ingredient_normalizer.py:8`](../../app/services/ingredient_normalizer.py#L8), [`app/services/ingredient_normalizer.py:24`](../../app/services/ingredient_normalizer.py#L24), [`app/utils/text.py:66`](../../app/utils/text.py#L66), [`app/utils/text.py:80`](../../app/utils/text.py#L80), [`app/utils/text.py:112`](../../app/utils/text.py#L112).

**Проблема:** amount regex разрешает number без unit и берёт первое число. Blind suffix stripping удаляет финальную `а`; descriptor `тыквенных` удаляется до phrase lookup.

**Воспроизведено:**

- `творог 5% 200 г` → amount 5, unit None;
- `молока 200 мл` → `молок`;
- `паприка 5 г` → `паприк`;
- `сметана 200 г` → `сметан`;
- `тыквенных семечек 30 г` → `семечек`;
- `греческого йогурта 200 г` → `греческого йогурт`.

**Риск:** неверные закупочные количества, дубликаты и потеря доверия к core outcome.

**Исправление:** отделить percentage/calorie noise; выбрать amount+unit pair, а не первое число; explicit phrase/food lexicon до heuristics; убрать blind `-а`; сохранить значимые descriptors; зафиксировать natural grocery target forms.

**Regression:** обязателен для каждого примера и уже сохранённых плохих `normalized_name`.

### CR-03 — HIGH — OCR/PDF блокирует event loop и не ограничен ресурсами

**Файлы:** [`app/bot/handlers/upload.py:88`](../../app/bot/handlers/upload.py#L88), [`app/services/ocr_service.py:17`](../../app/services/ocr_service.py#L17), [`app/services/llm_recipe_parser.py:27`](../../app/services/llm_recipe_parser.py#L27).

**Проблема:** sync OCR вызывается из async handler; PDF целиком материализуется; page/pixel/DPI/time/OCR-char/bounded-concurrency limits отсутствуют. LLM не имеет application deadline/input cap.

**Риск:** один тяжёлый PDF останавливает ответы, расходует RAM или создаёт долгий/дорогой AI request.

**Исправление:** validated ingest policy; page-by-page rendering; process worker/queue; semaphore; hard timeout; OCR/input/output limits; Telegram chunking.

**Regression:** heartbeat не останавливается; limits/timeout дают controlled error.

### CR-04 — HIGH — backup-команда небезопасна для живой SQLite

**Файлы:** [`app/bot/handlers/start.py:43`](../../app/bot/handlers/start.py#L43), [`README.md:311`](../../README.md#L311).

**Проблема:** `/backup` и README предлагают обычный `cp data/recipes.db`, в том числе cron во время работы writer.

**Риск:** inconsistent snapshot либо потеря подтверждённых данных при restore. Наличие файла backup не доказывает его пригодность.

**Исправление:** SQLite Online Backup API или корректно orchestrated `VACUUM INTO`; integrity check; согласованный backup uploads; off-site copy; регулярный restore drill.

**Regression:** concurrent write + backup + restore + `integrity_check`.

### CR-05 — HIGH — schema lifecycle разделён между `create_all` и Alembic

**Файлы:** [`app/db/database.py:10`](../../app/db/database.py#L10), [`app/db/migrations/versions/0001_initial.py:16`](../../app/db/migrations/versions/0001_initial.py#L16), [`app/db/models.py:22`](../../app/db/models.py#L22).

**Проблема:** startup вызывает `create_all`, которое не меняет существующие колонки и не записывает revision. Рабочая БД не содержит `alembic_version`; `alembic check` на копии падает. Initial migration не создаёт model indexes.

**Риск:** deploy запускается, но позже падает на несовместимой схеме; fresh migration и create_all дают разные schema.

**Исправление:** Alembic как единственный authority; backup; baseline/stamp существующей схемы только после schema comparison; missing-index migration; pre-polling migration gate.

**Regression:** fresh install + upgrade fixture + metadata/schema comparison.

### CR-06 — HIGH — заполненные secrets/data живут рядом с кодом без `.gitignore`

**Файлы:** `.env:1-11` (значения скрыты), [`.dockerignore:4`](../../.dockerignore#L4), [`README.md:362`](../../README.md#L362).

**Проблема:** `.dockerignore` защищает image context, но `.gitignore` отсутствует; в snapshot также DB/backups/uploads/logs. Git history недоступна, поэтому утечка не утверждается.

**Риск:** случайный archive/VCS/sync раскрывает credentials и персональные content.

**Исправление:** history/remote audit; rotation при любом выходе из trusted boundary; `.gitignore`; secret scan; external data/secrets roots.

**Regression:** unit test не нужен; CI secret/data policy обязательна.

### CR-07 — MEDIUM — `SELECT max + 1` и get-or-create не атомарны

**Файлы:** [`app/db/repositories.py:20`](../../app/db/repositories.py#L20), [`app/db/repositories.py:34`](../../app/db/repositories.py#L34), [`app/db/repositories.py:49`](../../app/db/repositories.py#L49), [`app/db/repositories.py:78`](../../app/db/repositories.py#L78), [`app/services/recipe_service.py:53`](../../app/services/recipe_service.py#L53).

**Проблема:** select-then-insert без upsert/lock/retry.

**Риск:** параллельные save/first-use заканчиваются `IntegrityError`/database lock после дорогого OCR.

**Исправление:** atomic counter/upsert или короткая SQLite transaction strategy (`BEGIN IMMEDIATE`) с bounded retry; обязательный rollback; совместить с draft idempotency.

**Regression:** concurrent saves/users/categories.

### CR-08 — MEDIUM — process lock удаляет lock живого процесса по возрасту

**Файлы:** [`app/utils/process_lock.py:12`](../../app/utils/process_lock.py#L12), [`app/utils/process_lock.py:19`](../../app/utils/process_lock.py#L19), [`app/utils/process_lock.py:38`](../../app/utils/process_lock.py#L38).

**Проблема:** mtime не обновляется; через 24 h второй процесс удаляет lock без PID liveness. Старый owner потом может удалить новый lock.

**Риск:** duplicate polling. Исторический [`bot.err.log:1`](../../bot.err.log#L1) подтверждает конфликт pollers, но не доказывает именно этот root cause.

**Исправление:** OS advisory lock либо PID+liveness+ownership token; release только собственного lock.

**Regression:** aged lock с живым PID; ownership handoff.

### CR-09 — MEDIUM — upload files не имеют lifecycle

**Файлы:** [`app/services/file_storage.py:38`](../../app/services/file_storage.py#L38), [`app/bot/handlers/upload.py:90`](../../app/bot/handlers/upload.py#L90), [`app/bot/handlers/upload.py:157`](../../app/bot/handlers/upload.py#L157), [`app/bot/handlers/delete.py:44`](../../app/bot/handlers/delete.py#L44).

**Проблема:** cancel/error/delete не удаляют source; album может частично сохраниться.

**Риск:** persistent volume/backup растёт до disk full; retained personal content расходится с delete expectation.

**Исправление:** quarantine/temp → permanent только после commit; cleanup `finally`; outbox/janitor; explicit retention.

**Regression:** cancel/error/delete cleanup и commit failure.

### CR-10 — MEDIUM — SQLite foreign keys выключены

**Файлы:** [`app/db/database.py:6`](../../app/db/database.py#L6), [`app/db/models.py:28`](../../app/db/models.py#L28).

**Проблема:** нет connection hook `PRAGMA foreign_keys=ON`; read-only проверка показала 0.

**Риск:** DB допускает orphan rows. Текущий `foreign_key_check=0`, то есть damage не обнаружен.

**Исправление:** pragma на каждый connection; `ON DELETE`; migration/integrity tests.

**Regression:** orphan insert rejects, delete semantics.

### CR-11 — MEDIUM — error boundary/rollback/cleanup неполны, raw LLM error виден пользователю

**Файлы:** [`app/bot/handlers/upload.py:56`](../../app/bot/handlers/upload.py#L56), [`app/bot/handlers/upload.py:99`](../../app/bot/handlers/upload.py#L99), [`app/bot/handlers/upload.py:120`](../../app/bot/handlers/upload.py#L120).

**Проблема:** background task ловит только cancel; outer upload — только два ValueError path. Raw `str(exc)` добавляется к UI.

**Риск:** статус зависает, files/FSM остаются, internal endpoint/response detail попадает пользователю.

**Исправление:** central safe exception map, correlation ID, structured log, rollback/cleanup, stable user message.

**Regression:** fault injection download/OCR/LLM/Telegram/DB.

### CR-12 — MEDIUM — text plan допускает duplicates и удваивает список

**Файлы:** [`app/services/shopping_list_service.py:20`](../../app/services/shopping_list_service.py#L20), [`app/services/recipe_service.py:198`](../../app/services/recipe_service.py#L198).

**Проблема:** parsed numbers сохраняются как list; `recipes_for_plan` append каждого occurrence.

**Воспроизведено:** `завтраки: 1, 1` → `[1, 1]`; один Recipe дважды → `мука 200 г` вместо `100 г`.

**Риск:** пользователь покупает лишнее из-за harmless typo.

**Исправление:** ordered dedup per category и/или unique Recipe IDs перед build; warning о duplicate.

**Regression:** duplicate within/across input categories.

### CR-13 — MEDIUM — in-memory state не имеет restart/multi-instance semantics

**Файлы:** [`app/main.py:15`](../../app/main.py#L15), [`app/bot/handlers/upload.py:32`](../../app/bot/handlers/upload.py#L32), [`app/bot/handlers/planning.py:19`](../../app/bot/handlers/planning.py#L19).

**Проблема:** draft/media/plan process-local; selection не очищается после finish.

**Риск:** restart теряет work; stale recipe IDs живут до process death; multi-instance расходится.

**Исправление:** для текущего single-instance MVP хотя бы TTL/clear-after-finish; для production — durable storage с explicit ownership/expiry.

**Regression:** restart/TTL/finish clear.

### CR-14 — MEDIUM — Telegram length/pagination не контролируются

**Файлы:** [`app/services/recipe_service.py:92`](../../app/services/recipe_service.py#L92), [`app/schemas/shopping_list.py:22`](../../app/schemas/shopping_list.py#L22), [`app/bot/keyboards.py:27`](../../app/bot/keyboards.py#L27).

**Воспроизведено:** synthetic recipe card длиной 6584.

**Риск:** Telegram reject вместо карточки/draft/list; category keyboard становится непригодной.

**Исправление:** centralized renderer/chunker; field limits; pagination.

**Regression:** boundary 4096 и long keyboard.

### CR-15 — MEDIUM — LLM client lifecycle и operational policy не заданы

**Файлы:** [`app/services/llm_recipe_parser.py:31`](../../app/services/llm_recipe_parser.py#L31), [`app/services/llm_recipe_parser.py:37`](../../app/services/llm_recipe_parser.py#L37).

**Проблема:** client создаётся на каждый parse без context/close; explicit business timeout, retry budget, max input и telemetry отсутствуют. SDK ranges не locked.

**Риск:** resource leak/latency/cost unpredictability; fallback скрывает систематический outage.

**Исправление:** injected long-lived client/adaptor, explicit timeout/retry, char/token/cost limits, fallback metric, contract tests.

**Regression:** timeout, invalid output, connection failure, fallback.

### CR-16 — MEDIUM — N+1 plan lookup и лишние category queries

**Файлы:** [`app/services/recipe_service.py:198`](../../app/services/recipe_service.py#L198), [`app/services/recipe_service.py:217`](../../app/services/recipe_service.py#L217), [`app/db/repositories.py:49`](../../app/db/repositories.py#L49).

**Проблема:** plan делает list-by-category только для empty check, затем query на каждый number; selected IDs также загружаются по одному. `ensure_defaults()` вызывается на каждом category method.

**Риск:** latency растёт линейно с планом и числом DB round trips.

**Исправление:** batch query по category/number и IDs; seed categories migration/startup один раз.

**Regression:** query-count integration test.

### CR-17 — MEDIUM — core transaction/FSM/security paths почти не тестируются

**Файлы:** [`tests`](../../tests), [`tests/test_auth.py:4`](../../tests/test_auth.py#L4), [`tests/test_recipe_service.py:4`](../../tests/test_recipe_service.py#L4).

**Проблема:** coverage 37%; critical handlers/services 0%; async DB/handler tests отсутствуют.

**Риск:** все предыдущие дефекты не останавливают release.

**Исправление:** test pyramid из [`foodbot-testing-report.md`](foodbot-testing-report.md).

**Regression:** относится ко всей suite.

### CR-18 — LOW — owner setting вводит в заблуждение

**Файлы:** [`app/config.py:17`](../../app/config.py#L17), [`app/services/auth_service.py:24`](../../app/services/auth_service.py#L24).

**Проблема:** owner обязателен, но не входит в effective allowlist автоматически и не имеет прав.

**Риск:** оператор ожидает доступ owner, но получает deny; либо ошибочно считает delete ограниченным owner.

**Исправление:** выбрать модель: равноправная семья и удалить owner либо валидировать/использовать роль.

**Regression:** config validation и authorization matrix.

### CR-19 — LOW — границы слоёв и типы размыты

**Файлы:** [`app/bot/handlers/edit.py:96`](../../app/bot/handlers/edit.py#L96), [`app/bot/handlers/recipes.py:13`](../../app/bot/handlers/recipes.py#L13), [`app/services/recipe_service.py:22`](../../app/services/recipe_service.py#L22).

**Проблема:** handler обращается к repositories через public attributes service; handler импортирует mutable state другого handler; RecipeService объединяет CRUD/parser/format/plan. Mypy external baseline: 102 errors.

**Риск:** изменения протекают между слоями, tests требуют global patches.

**Исправление:** только targeted boundaries при работе над соответствующими P0/P1: draft repository/use case, plan state service, renderer, batch repository methods. Не делать отдельный big-bang refactor.

**Regression:** existing behavior + unit tests новых interfaces.

## 2. Сильные стороны

- Message и callback auth middleware установлены глобально.
- Recipe CRUD запросы family-scoped; доказанного IDOR не найдено.
- Edit FSM повторно проверяет Recipe через текущий family.
- SQLAlchemy expression API защищает от обычной SQL injection.
- UUID destination защищает от filename path traversal.
- LLM output структурирован Pydantic и проходит user review.
- Unique DB constraint не допускает тихий duplicate category number.
- Ingredient/step replacement находится в одной transaction до commit.
- Shopping list повторно нормализует historical names и разделяет несовместимые units.
- `.dockerignore` исключает secrets/data из image.
- 23 unit tests проходят; Ruff external baseline чист.

## 3. Неподтверждённые гипотезы

- Нельзя утверждать, что `.env` утёк или был committed.
- Нельзя связать historical `TelegramConflictError` именно со stale-lock без timestamp/history.
- Нельзя утверждать конкретные vulnerable deployment packages без lock/SBOM.
- OpenAI SDK может иметь defaults, но application SLA/deadline всё равно не задан.
- `event_from_user=None` пропускается middleware, но доказанного data-access bypass не найдено.
- Multi-family product не заявлен; одна default family не считается defect сама по себе.

## 4. Необходимый порядок исправления

1. Secret/data isolation и подтверждение VCS exposure.
2. Normalization/amount regressions.
3. Draft identity/idempotency.
4. Authoritative migration baseline + FK.
5. Safe upload/OCR boundary.
6. Consistent backup/restore.
7. Concurrency and error handling.
8. Integration/handler/contract tests.
9. Durable/TTL plan state, rendering limits, query batching.
10. Только затем feature expansion.

