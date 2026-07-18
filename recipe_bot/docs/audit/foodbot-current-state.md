# FoodBot: текущее состояние

Дата аудита: 2026-07-18  
Объект аудита: текущий snapshot `recipe_bot`  
Режим: read-only для исходного кода, конфигурации и данных

## Резюме

FoodBot — приватный Telegram-бот для одной семьи: он принимает изображения, Telegram-альбомы и PDF с рецептами, выполняет OCR, локально или через OpenAI разбирает рецепт, показывает редактируемый черновик, хранит подтверждённый результат в SQLite, позволяет просматривать, редактировать и удалять рецепты и строит список покупок по выбранным рецептам. Это подтверждается точкой входа [`app/main.py:12`](../../app/main.py#L12), upload-потоком [`app/bot/handlers/upload.py:36`](../../app/bot/handlers/upload.py#L36), моделью данных [`app/db/models.py:46`](../../app/db/models.py#L46) и планированием [`app/bot/handlers/planning.py:133`](../../app/bot/handlers/planning.py#L133).

Текущая стадия — работающий семейный MVP/пилот, а не production-ready продукт. Основной сценарий реализован и 23 существующих теста проходят, но измеренное покрытие приложения составляет 37%; обработчики загрузки, планирования, авторизация, LLM, файловое хранилище и процессный lock практически не проверяются. Нет валидного Git-репозитория, lock-файла зависимостей, CI/CD, штатного линтера/type checker, health/readiness, метрик и управляемого процесса миграций.

Вердикт о production: **не готов**. Причины: секреты и персональные данные находятся в дереве проекта без `.gitignore`; фактическая БД не зарегистрирована в Alembic; подтверждены ошибки разбора русских ингредиентов и количеств; тяжёлый OCR блокирует event loop; отсутствуют устойчивые error boundaries и проверка критических интеграционных сценариев.

## 1. Назначение, проблема и аудитория

### Проверенные факты

- Основная проблема: превратить семейные рецепты из фото/PDF в доступную из Telegram структурированную базу и автоматически собрать продукты для выбранного меню.
- Основная аудитория: небольшой заранее разрешённый список Telegram-пользователей, объединённых в одну семью. Middleware проверяет `ALLOWED_TELEGRAM_USER_IDS` и для каждого разрешённого пользователя создаёт запись в одной default-family: [`app/services/auth_service.py:21`](../../app/services/auth_service.py#L21), [`app/db/repositories.py:34`](../../app/db/repositories.py#L34).
- Модель поддерживает несколько `Family`, но конфигурация и provisioning создают только семью с одним `DEFAULT_FAMILY_TITLE`; сценария самостоятельного создания разных семей нет: [`app/db/models.py:11`](../../app/db/models.py#L11), [`app/db/repositories.py:20`](../../app/db/repositories.py#L20).
- В фактической БД: 1 семья, 1 пользователь, 3 категории, 3 рецепта, 24 ингредиента и 13 шагов. Все восемь проверенных backup-файлов прошли `PRAGMA integrity_check`.

### Основные пользовательские сценарии

1. `/start` или `/help` → получить меню и инструкции: [`app/bot/handlers/start.py:24`](../../app/bot/handlers/start.py#L24).
2. Отправить JPG/JPEG/PNG/PDF с хештегом категории → скачать файл → OCR → parser → проверить/исправить черновик → сохранить или отменить: [`app/bot/handlers/upload.py:69`](../../app/bot/handlers/upload.py#L69).
3. Открыть категории, список и карточку рецепта: [`app/bot/handlers/recipes.py:19`](../../app/bot/handlers/recipes.py#L19).
4. Изменить название, ингредиенты или шаги: [`app/bot/handlers/edit.py:144`](../../app/bot/handlers/edit.py#L144).
5. Удалить рецепт по команде или с подтверждением по кнопке: [`app/bot/handlers/delete.py:12`](../../app/bot/handlers/delete.py#L12).
6. Выбрать рецепты кнопками либо ввести номера текстом и получить агрегированный список: [`app/bot/handlers/planning.py:53`](../../app/bot/handlers/planning.py#L53), [`app/services/shopping_list_service.py:33`](../../app/services/shopping_list_service.py#L33).

## 2. Реализованные и незавершённые функции

### Реализовано

- allowlist-доступ по Telegram ID;
- фото, документы, альбомы и многостраничные PDF;
- Tesseract `rus+eng` и Poppler;
- локальный rule-based parser;
- опциональный OpenAI Structured Outputs parser с локальным fallback;
- черновик до сохранения;
- ручное исправление черновика и сохранённого рецепта;
- категории «завтрак / обед / ужин»;
- просмотр, переименование, удаление;
- планирование кнопками и текстом;
- агрегация г/кг, мл/л и шт.;
- повторная нормализация старых `normalized_name`;
- Dockerfile и Compose для одного polling-контейнера;
- инструкции по VPS, backup, restore и rollback.

### Незавершено или реализовано только частично

- `OWNER_TELEGRAM_USER_ID` объявлен, но нигде не используется для прав: [`app/config.py:17`](../../app/config.py#L17).
- `IngredientGroup` и `IngredientAlias` существуют в схеме, но не участвуют в normalizer или shopping list: [`app/db/models.py:71`](../../app/db/models.py#L71).
- Backup существует только как инструкция/набор локальных копий; автоматизации, проверки restore и off-site хранения в проекте нет.
- Alembic содержит одну initial migration, но startup использует `Base.metadata.create_all()`, а рабочая база не содержит `alembic_version`: [`app/db/database.py:10`](../../app/db/database.py#L10), [`app/db/migrations/versions/0001_initial.py:16`](../../app/db/migrations/versions/0001_initial.py#L16).
- Поиск, пагинация, сохранённое недельное меню, интерактивный shopping checklist, ручные товары, аналитика и админ-инструменты отсутствуют.
- Логи приложения, метрики, tracing, alerts, health/readiness отсутствуют.
- FSM и выбранный план хранятся только в памяти процесса: [`app/main.py:15`](../../app/main.py#L15), [`app/bot/handlers/planning.py:19`](../../app/bot/handlers/planning.py#L19).

## 3. Точки входа, стек и интеграции

| Область | Фактическое состояние | Доказательство |
|---|---|---|
| Точка входа | `python -m app.main`, Telegram long polling | [`app/main.py:12`](../../app/main.py#L12), [`Dockerfile:17`](../../Dockerfile#L17) |
| Язык | Python; Docker image фиксирует 3.11 | [`Dockerfile:1`](../../Dockerfile#L1) |
| Bot framework | aiogram 3.x | [`requirements.txt:1`](../../requirements.txt#L1) |
| ORM/DB | SQLAlchemy async + aiosqlite + SQLite | [`app/db/database.py:1`](../../app/db/database.py#L1) |
| Миграции | Alembic настроен, но не вызывается startup | [`alembic.ini:1`](../../alembic.ini#L1), [`app/db/database.py:10`](../../app/db/database.py#L10) |
| OCR | pytesseract, Pillow, pdf2image, Tesseract rus+eng, Poppler | [`app/services/ocr_service.py:3`](../../app/services/ocr_service.py#L3), [`Dockerfile:8`](../../Dockerfile#L8) |
| AI | OpenAI Responses API `responses.parse`; optional base URL | [`app/services/llm_recipe_parser.py:31`](../../app/services/llm_recipe_parser.py#L31) |
| Временное состояние | aiogram MemoryStorage + два module-level dict | [`app/main.py:15`](../../app/main.py#L15), [`app/bot/handlers/upload.py:32`](../../app/bot/handlers/upload.py#L32) |
| Файлы | UUID-имена в `uploads/`; пути сохраняются в Recipe | [`app/services/file_storage.py:38`](../../app/services/file_storage.py#L38), [`app/db/models.py:56`](../../app/db/models.py#L56) |
| Контейнер | один service, три bind mounts, `unless-stopped`, без ports | [`docker-compose.yml:1`](../../docker-compose.yml#L1) |

Внешние сервисы: Telegram Bot API и, при `USE_LLM_PARSER=true`, OpenAI API или совместимый endpoint. Tesseract/Poppler являются локальными процессами/библиотеками, а не сетевыми API.

## 4. Локальный запуск и развёртывание

Документированный локальный запуск: Python 3.11+, Tesseract, Poppler, `pip install -r requirements.txt`, `.env`, затем `python -m app.main`: [`README.md:20`](../../README.md#L20). Docker-путь: `docker compose up -d --build`: [`README.md:66`](../../README.md#L66).

Воспроизводимость ограничена:

- `requirements.txt` содержит диапазоны, lock-файл отсутствует;
- текущая контрольная установка 2026-07-18 разрешила версии от aiogram 3.30.0 до openai 2.46.0, но другой день может дать другой набор;
- Docker daemon в аудит-окружении отсутствует, поэтому image build не выполнен;
- `.env` уже присутствует и заполнен, но `.gitignore` отсутствует;
- текущий snapshot не является валидным Git checkout, хотя deployment-документация предполагает `git pull`, SHA и rollback.

## 5. Проверка требуемых артефактов

| Артефакт | Результат |
|---|---|
| README | Есть; в основном соответствует реализации, но производственная готовность завышена и часть operational шагов не автоматизирована. |
| AGENTS.md | Не найден ни в `FoodBot`, ни в `recipe_bot`. |
| `docs/` | Есть VPS deployment/update и устаревшие UX priorities; P0/P1 описывают как отсутствующие функции, уже реализованные в коде. |
| package/lock | Python `requirements.txt` есть; lock нет; JS package-файлов нет. |
| Docker | Dockerfile/Compose есть; healthcheck, user, resource limits, read-only FS отсутствуют. |
| env | `.env.example` полон; заполненный `.env` находится в snapshot; значения в аудите замаскированы. |
| migrations | Одна initial migration; рабочая БД не versioned Alembic. |
| CI/CD | Не найдено workflow/pipeline-конфигураций. |
| tests | 23 unit-oriented tests; integration/API/E2E/contract отсутствуют. |
| logging | Только Alembic logging config и stderr/default aiogram; application logging config отсутствует. |
| errors | Локальные `ValueError` обрабатываются частично; общей границы ошибок нет. |
| auth/secrets | Allowlist есть; роли нет; owner-setting не используется; `.env` требует изоляции. |

## 6. Baseline-проверки

| Проверка | Команда | Фактический результат |
|---|---|---|
| Git | `git status --short --branch` | Не запущена как рабочий status: `fatal: not a git repository`; внешняя `.git` пуста, в `recipe_bot` `.git` нет. |
| Установка зависимостей | temp venv + `python -m pip install -r requirements.txt` | Успешно после разрешения сети; проект не изменён. |
| Совместимость пакетов | `python -m pip check` | `No broken requirements found`. |
| Сборка Python | `PYTHONPYCACHEPREFIX=<temp> python -m compileall -q -f app` | PASS, exit 0. |
| Unit tests | `python -m pytest -q` | 23 passed, 0 failed, 7.60 s. |
| Coverage | `coverage run --source=app -m pytest -q` | 23 passed; total 37% (1429 statements, 903 missed). |
| Lint | внешне установленный `ruff check app tests` | `All checks passed`; штатной Ruff-конфигурации в проекте нет. |
| Types | внешне установленный `mypy app tests` | FAIL: 102 errors in 14 files. |
| Startup smoke | `main()` с temp SQLite и заглушенным `Dispatcher.start_polling` | PASS: 6 routers, 8 таблиц; Telegram network не проверялась. |
| Реальный запуск | `python -m app.main` с production `.env` | Не выполнялся: вызвал бы Telegram polling и `create_all()` на реальной БД. |
| Docker config/build | `docker compose ...` | Не выполнялся: `docker` отсутствует. |
| DB integrity | SQLite `PRAGMA integrity_check`, `foreign_key_check` | `ok`, 0 нарушений для рабочей БД; 8/8 backups integrity `ok`. |
| Alembic | `alembic heads/history/current/check` на копии БД | head `0001_initial`; current пуст; check FAIL: target database not up to date. |
| Migration syntax | `alembic upgrade head --sql` | Exit 0; миграция не применялась. |
| Dependency audit | `pip-audit` temp environment | 6 advisory у временного `pip 25.0.1`; среди application packages находок не сообщено. Из-за отсутствия lock это не доказывает безопасность deployment. |

## 7. Классификация baseline-проблем

1. **Исходный код:** неверный разбор процентов/количеств; агрессивное склонение; blocking OCR; конкурентный `max+1`; неполная обработка ошибок; непостоянное состояние; отсутствие ограничения Telegram message length.
2. **Конфигурация:** `.env` рядом с кодом и нет `.gitignore`; миграции не являются единственным источником схемы; зависимости не зафиксированы; контейнер запускается root.
3. **Окружение:** Docker отсутствует; системный `python` отсутствует; Git metadata отсутствуют.
4. **Отсутствующие зависимости/инструменты:** штатные Ruff/Mypy/Coverage/Pip-audit и их конфигурации отсутствуют; для аудита они ставились только во временный venv.
5. **Документация:** UX P0/P1 устарели относительно кода; Git-based update/rollback неприменим к текущему snapshot; README не предупреждает о миграционном drift и ограничениях состояния.
6. **Существовавшие до анализа:** `bot.err.log` уже содержал 43 повторяющихся `TelegramConflictError`; заполненные `.env`, DB, backups, uploads и logs имели даты до 2026-07-18. Из-за отсутствия Git невозможно доказать commit происхождения или точную дату появления дефектов.

## 8. Сильные стороны

- Понятный и небольшой основной сценарий.
- Семейная фильтрация присутствует во всех repository lookup рецептов.
- Черновик до сохранения снижает ущерб от OCR.
- ORM cascade и уникальность номера заданы на уровне модели.
- UUID устраняет path traversal через исходное имя файла.
- `.dockerignore` исключает `.env`, DB, backups и uploads из image context.
- Shopping list повторно нормализует старые значения, что защищает от части исторического мусора.
- Фактическая БД и все локальные backups целостны.
- Текущие 23 теста воспроизводимо проходят.

## 9. Ограничения выводов

- Нельзя определить recent commits, исходный branch, dirty status и какие файлы реально когда-либо попадали в VCS.
- Нельзя подтвердить Docker build/config/runtime, так как Docker отсутствует.
- Не проверялись реальные Telegram, Tesseract OCR на приложенных пользовательских файлах и OpenAI API: это потребовало бы внешних побочных эффектов, использования секретов и/или оплаты.
- Не проверены production VPS, cron backups, restore, firewall, alerts и rollback.
- Dependency audit относится к версиям, разрешившимся 2026-07-18 во временном окружении; deployment может использовать другие версии.

