# FoodBot: фактическая архитектура

## 1. Архитектурная модель

```mermaid
flowchart TD
    U["Разрешённый пользователь Telegram"]
    TG["Telegram Bot API<br/>long polling + file download"]
    MAIN["app/main.py<br/>Bot + Dispatcher + MemoryStorage"]
    AUTH["AuthMiddleware<br/>allowlist + User/Family provisioning"]
    H["Handlers<br/>start / upload / recipes / edit / planning / delete"]
    MS["Память процесса<br/>FSM, MEDIA_GROUPS, PLAN_SELECTIONS"]
    FS["FileStorage<br/>uploads/UUID.ext"]
    OCR["OCRService<br/>Pillow / Tesseract / Poppler"]
    LP["RecipeParser<br/>rule-based"]
    AI["LLMRecipeParser<br/>OpenAI Responses API"]
    RS["RecipeService<br/>use cases + formatting"]
    SS["ShoppingListService<br/>normalization + aggregation"]
    REPO["Repositories<br/>Family/User/Category/Recipe"]
    ORM["SQLAlchemy async ORM"]
    DB[("SQLite<br/>data/recipes.db")]
    AL["Alembic<br/>manual/offline path"]

    U <--> TG
    TG <--> MAIN
    MAIN --> AUTH
    AUTH --> H
    AUTH --> REPO
    H <--> MS
    H --> FS
    FS --> TG
    H --> OCR
    OCR --> LP
    OCR --> AI
    AI --> LP
    H --> RS
    H --> SS
    RS --> REPO
    SS --> RS
    REPO --> ORM
    ORM <--> DB
    MAIN -->|"Base.metadata.create_all"| ORM
    AL -.->|"не вызывается startup"| DB
```

## 2. Компоненты и ответственность

| Компонент | Ответственность | Файлы |
|---|---|---|
| Bootstrap | DB initialization, Bot/Dispatcher, middleware и router registration, polling, process lock | [`app/main.py`](../../app/main.py), [`app/utils/process_lock.py`](../../app/utils/process_lock.py) |
| Config | Чтение `.env`, обязательные токены/ID, DB/upload/LLM параметры | [`app/config.py`](../../app/config.py) |
| Auth | Allowlist, создание User/Family, injection `family_id`/`db_user_id` | [`app/services/auth_service.py`](../../app/services/auth_service.py) |
| Telegram UI | Команды, callback, FSM-переходы, клавиатуры | [`app/bot/handlers`](../../app/bot/handlers), [`app/bot/keyboards.py`](../../app/bot/keyboards.py), [`app/bot/states.py`](../../app/bot/states.py) |
| File ingestion | Проверка расширения/metadata size, скачивание под UUID | [`app/services/file_storage.py`](../../app/services/file_storage.py) |
| OCR | Растр/PDF → текст `rus+eng` | [`app/services/ocr_service.py`](../../app/services/ocr_service.py) |
| Parsing | Секции рецепта, ингредиенты, количества и шаги | [`app/services/recipe_parser.py`](../../app/services/recipe_parser.py), [`app/services/ingredient_normalizer.py`](../../app/services/ingredient_normalizer.py), [`app/utils/text.py`](../../app/utils/text.py), [`app/utils/units.py`](../../app/utils/units.py) |
| AI parsing | Structured Output через OpenAI, затем локальная нормализация | [`app/services/llm_recipe_parser.py`](../../app/services/llm_recipe_parser.py) |
| Recipe use cases | CRUD, format card/draft, menu plan lookup | [`app/services/recipe_service.py`](../../app/services/recipe_service.py) |
| Shopping list | Разбор текстового плана, повторная нормализация, агрегация | [`app/services/shopping_list_service.py`](../../app/services/shopping_list_service.py) |
| Persistence | ORM models, async engine/session, repositories | [`app/db/models.py`](../../app/db/models.py), [`app/db/database.py`](../../app/db/database.py), [`app/db/repositories.py`](../../app/db/repositories.py) |
| Schema evolution | Одна initial Alembic migration | [`app/db/migrations`](../../app/db/migrations), [`alembic.ini`](../../alembic.ini) |
| Operations | Docker, VPS deploy/update, manual backup/restore | [`Dockerfile`](../../Dockerfile), [`docker-compose.yml`](../../docker-compose.yml), [`docs/vps-deployment.md`](../vps-deployment.md), [`docs/vps-update.md`](../vps-update.md) |

## 3. Жизненный цикл запроса

### 3.1. Обычный Telegram update

1. `Dispatcher` получает update через polling: [`app/main.py:27`](../../app/main.py#L27).
2. `AuthMiddleware` получает `event_from_user`.
3. Если ID не в allowlist — отвечает отказом и прекращает цепочку: [`app/services/auth_service.py:24`](../../app/services/auth_service.py#L24).
4. Для разрешённого ID открывается async DB session, создаются User/default Family, транзакция commit: [`app/services/auth_service.py:30`](../../app/services/auth_service.py#L30).
5. `family_id` и `db_user_id` записываются в handler data.
6. Router выбирает handler; handler обычно создаёт новую session и вызывает `RecipeService`.
7. Ответ отправляется или редактируется через Telegram API.

Наблюдение: provisioning и business handler выполняются в двух разных транзакциях/sessions. Общего request-scoped unit of work нет.

### 3.2. Upload

1. Handler группирует альбом в `MEDIA_GROUPS` и ждёт 1.2 s: [`app/bot/handlers/upload.py:44`](../../app/bot/handlers/upload.py#L44).
2. Категория определяется по хештегу; до этого файл не скачивается.
3. Каждый файл сохраняется в `uploads/`.
4. `OCRService.extract_texts()` синхронно вызывается из async handler: [`app/bot/handlers/upload.py:94`](../../app/bot/handlers/upload.py#L94).
5. В зависимости от config вызывается LLM или local parser; при любой LLM-ошибке используется local fallback: [`app/bot/handlers/upload.py:98`](../../app/bot/handlers/upload.py#L98).
6. ParsedRecipe, OCR text и paths сохраняются в MemoryStorage FSM.
7. Пользователь исправляет черновик.
8. По `upload:save` создаются Recipe/Ingredient/Step и вызывается commit: [`app/bot/handlers/upload.py:130`](../../app/bot/handlers/upload.py#L130).

Если пользователь отменяет draft, FSM очищается, но уже скачанные файлы остаются: [`app/bot/handlers/upload.py:157`](../../app/bot/handlers/upload.py#L157).

### 3.3. Browse/edit/delete

- Списки всегда получают `family_id` и фильтруют Recipe: [`app/db/repositories.py:86`](../../app/db/repositories.py#L86).
- Карточка eager-loads category/ingredients/steps: [`app/db/repositories.py:94`](../../app/db/repositories.py#L94).
- Edit удаляет и заново создаёт весь список ingredients/steps в одной session перед commit: [`app/services/recipe_service.py:162`](../../app/services/recipe_service.py#L162).
- Delete сначала получает family-scoped Recipe, затем удаляет ORM entity: [`app/bot/handlers/delete.py:44`](../../app/bot/handlers/delete.py#L44).

### 3.4. План и список покупок

Button mode хранит `set[recipe_id]` по Telegram user ID в `PLAN_SELECTIONS`. Text mode парсит category-number pairs. Затем `RecipeService` по одному получает Recipe с ingredients/steps и `ShoppingListService`:

- повторно применяет `normalize_name`;
- пропускает строки, похожие на инструкции;
- переводит кг→г и л→мл;
- суммирует по `(normalized_name, base_unit)`;
- объединяет approximate items;
- выдаёт plain text.

Код: [`app/services/recipe_service.py:198`](../../app/services/recipe_service.py#L198), [`app/services/shopping_list_service.py:34`](../../app/services/shopping_list_service.py#L34).

## 4. Хранение состояния

| Состояние | Механизм | Persist/restart | Граница |
|---|---|---|---|
| Пользователи/семьи/рецепты | SQLite | Да | Одна default-family |
| OCR text и source paths | SQLite + files | Да | Recipe |
| Upload draft | aiogram MemoryStorage | Нет | FSM key aiogram |
| Накопление альбома | `MEDIA_GROUPS` dict | Нет | chat + media_group |
| Выбранные рецепты | `PLAN_SELECTIONS` dict | Нет | Telegram user ID |
| Process lock | `data/bot.lock` | Файл до release/stale | Одна файловая система |

Проект нельзя горизонтально масштабировать без вынесения FSM, media-group coordination и plan selection в shared storage.

## 5. Границы бизнес-логики и инфраструктуры

Положительная граница: parsers, unit conversion и shopping aggregation не зависят от Telegram и тестируются как чистая логика.

Нарушения:

- handlers напрямую создают sessions и знают commit boundaries;
- `edit.py` обращается к `service.categories` и `service.recipes`, то есть обходит публичный use-case API: [`app/bot/handlers/edit.py:96`](../../app/bot/handlers/edit.py#L96);
- `recipes.py` импортирует mutable `PLAN_SELECTIONS` из другого handler module: [`app/bot/handlers/recipes.py:13`](../../app/bot/handlers/recipes.py#L13);
- `RecipeService` одновременно содержит CRUD, plan lookup, parsing edited text и Telegram text formatting; класс занимает строки 22–236: [`app/services/recipe_service.py:22`](../../app/services/recipe_service.py#L22);
- config импортируется как global singleton при импорте DB и LLM modules, что усложняет isolated tests: [`app/config.py:40`](../../app/config.py#L40).

## 6. Связность, циклы и дублирование

### Проверено

- AST inventory обнаружил внутренние import edges, но не подтвердил циклических импортов.
- Есть cross-handler coupling `recipes → planning` через глобальное состояние.
- `CATEGORY_WORDS` и `CATEGORY_ALIASES` дублируют одну и ту же доменную карту в [`app/services/recipe_service.py:12`](../../app/services/recipe_service.py#L12) и [`app/services/shopping_list_service.py:8`](../../app/services/shopping_list_service.py#L8).
- Форматирование ingredients/steps почти дублируется в `format_recipe_card` и `format_parsed_recipe_draft`: [`app/services/recipe_service.py:92`](../../app/services/recipe_service.py#L92), [`app/services/recipe_service.py:108`](../../app/services/recipe_service.py#L108).
- Category defaults проверяются запросами почти при каждом repository operation: [`app/db/repositories.py:49`](../../app/db/repositories.py#L49).
- Наибольшие функции: `_process_upload_messages` — 55 строк, `_singularize_last_word` — 55, LLM parse — 48, shopping build — 47. Это не автоматически дефект, но первые две смешивают несколько причин изменения.

## 7. Потенциальные точки отказа

1. **OCR блокирует event loop:** sync Pillow/Tesseract/Poppler вызываются напрямую из async handler.
2. **Внешние операции без общей error boundary:** download/OCR/Telegram/DB exceptions, кроме двух ValueError-классов, уходят наружу.
3. **Конкурентный номер рецепта:** `SELECT max + 1` и последующий insert не атомарны.
4. **Schema split-brain:** `create_all()` и Alembic создают разные operational пути; initial migration не создаёт индексы, которые создаёт model metadata.
5. **Memory-only state:** restart теряет drafts/plans; несколько replicas расходятся.
6. **SQLite single-writer:** нет явной обработки `database is locked`, retry и idempotency.
7. **File lifecycle:** cancel/delete не очищают source uploads; ошибка после частичной загрузки оставляет orphan files.
8. **Telegram limits:** card/draft/list не разбиваются на сообщения; воспроизведённая карточка длиной 6584 превышает 4096.
9. **Ресурсы OCR:** размер проверяется по optional Telegram metadata, но нет post-download, MIME, page count, pixel и timeout limits.
10. **Process lock:** lock защищает только процессы с общей файловой системой; после 24 часов существующий lock считается stale независимо от живости PID: [`app/utils/process_lock.py:12`](../../app/utils/process_lock.py#L12).

## 8. Готовность к росту

- Для одной семьи и десятков рецептов архитектура достаточна.
- При сотнях рецептов появятся большие inline keyboards, сообщения >4096 и N+1 lookup в plan.
- При параллельных uploads synchronous OCR блокирует всех пользователей одного процесса.
- При нескольких семьях нет onboarding/isolation workflow и ролей.
- При нескольких instances теряются согласованность FSM/plan и гарантия единственного poller.
- Масштабирование требует не полного переписывания, а последовательного выделения: durable state, OCR worker boundary, transaction-safe numbering, pagination/search и authoritative migrations.

