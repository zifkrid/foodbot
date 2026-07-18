# FoodBot: отчёт о тестировании

## Итог

Существующая suite воспроизводимо проходит: **23 passed, 0 failed**. Это хороший baseline для pure parsing/normalization/aggregation, но недостаточный сигнал готовности: измеренное line coverage — **37%**, а все ключевые Telegram handlers, auth, file storage, LLM, process lock и большинство DB use cases либо не покрыты, либо покрыты только импортом.

## 1. Окружение проверки

- Дата: 2026-07-18.
- Временный venv вне проекта.
- Base runtime: Python 3.12.13; Docker image проекта: Python 3.11.
- Установка: `python -m pip install -r requirements.txt`.
- Установившиеся application versions:
  - aiogram 3.30.0
  - SQLAlchemy 2.0.51
  - aiosqlite 0.22.1
  - alembic 1.18.5
  - pytesseract 0.3.13
  - Pillow 12.3.0
  - pdf2image 1.17.0
  - pydantic-settings 2.14.2
  - openai 2.46.0
  - pytest 9.1.1
  - pytest-asyncio 1.4.0

`pip check`: `No broken requirements found`.

Важно: это один результат разрешения диапазонов [`requirements.txt`](../../requirements.txt), а не воспроизводимый lock.

## 2. Выполненные команды

| Команда | Результат |
|---|---|
| `python -m pip install -r requirements.txt` | PASS во временном venv |
| `python -m pip check` | PASS |
| `python -m compileall -q -f app` с temp pycache | PASS |
| `python -m pytest -q` | 23 passed, 0 failed, 7.60 s |
| `coverage run --source=app -m pytest -q` | 23 passed, 16.24 s |
| `coverage report --show-missing` | total 37% |
| `ruff check app tests` | PASS; Ruff не является project dependency |
| `mypy app tests` | FAIL: 102 errors, 14 files |
| startup smoke `app.main.main()` с temp DB и no-network polling | PASS: 6 routers, 8 tables |
| `alembic heads` | `0001_initial (head)` |
| `alembic current` на копии рабочей БД | Пусто |
| `alembic check` на копии рабочей БД | FAIL: target database is not up to date |
| `alembic upgrade head --sql` | PASS, exit 0; данные не менялись |
| `docker compose config/build` | Не выполнено: Docker отсутствует |

## 3. Какие тесты присутствуют

Все тесты находятся в [`tests/`](../../tests).

| Файл | Проверяемая область | Тип |
|---|---|---|
| [`test_auth.py`](../../tests/test_auth.py) | parsing allowlist config | Unit |
| [`test_edit_command.py`](../../tests/test_edit_command.py) | edit/rename command parsing | Unit |
| [`test_ingredient_normalizer.py`](../../tests/test_ingredient_normalizer.py) | количества, единицы, несколько русских форм | Unit |
| [`test_ocr_service.py`](../../tests/test_ocr_service.py) | объединение страниц с monkeypatch OCR | Unit |
| [`test_recipe_parser.py`](../../tests/test_recipe_parser.py) | секции и отделение шагов | Unit |
| [`test_recipe_service.py`](../../tests/test_recipe_service.py) | parsing edited text без DB | Unit |
| [`test_shopping_list.py`](../../tests/test_shopping_list.py) | text plan, aggregation, renormalization | Unit |
| [`test_units.py`](../../tests/test_units.py) | unit conversion/compatibility | Unit |

`pytest-asyncio` объявлен, но async tests отсутствуют. Integration/API/E2E/contract tests отсутствуют.

## 4. Coverage

Измерение: 1429 statements, 903 missed, **37%**.

| Компонент | Coverage |
|---|---:|
| `upload.py` | 0% |
| `planning.py` | 0% |
| `recipes.py` | 0% |
| `delete.py` | 0% |
| `start.py` | 0% |
| `auth_service.py` | 0% |
| `file_storage.py` | 0% |
| `llm_recipe_parser.py` | 0% |
| `process_lock.py` | 0% |
| `main.py` | 0% |
| `recipe_service.py` | 29% |
| `edit.py` | 34% |
| `repositories.py` | 42% |
| `ocr_service.py` | 54% |
| `recipe_parser.py` | 86% |
| `ingredient_normalizer.py` | 93% |
| `shopping_list_service.py` | 94% |
| `text.py` | 96% |
| `units.py` | 97% |

Модели показывают 100% из-за выполнения class declarations при импорте; это не означает проверку constraints/relationships.

## 5. Подтверждённые пробелы

### Критические сценарии без тестов

1. Allow/deny middleware behavior и создание User/Family.
2. Family isolation на каждом CRUD path.
3. DB transaction rollback и concurrent recipe numbering.
4. Upload single file/album/PDF от download до draft и save.
5. Cleanup после cancel/OCR failure/save failure/delete.
6. Tesseract/Poppler errors, corrupt files, decompression/resource limits.
7. LLM success, timeout, invalid output, retry/fallback и отсутствие ключа.
8. Telegram callback data, `call.message is None`, acknowledgement и state transitions.
9. Restart loss/stale behavior для FSM/plan/media groups.
10. ProcessLock: live lock, stale lock, crash, multi-process.
11. Alembic upgrade/current/check на чистой и существующей БД.
12. Docker startup/health/restart.
13. Message length >4096 и pagination.
14. Backup/restore.

### Найденные тестами аудита, но отсутствующие в suite regressions

Одноразовые read-only репродукции показали:

- `творог 5% 200 г` → amount `5.0`, unit `None`, а не `200 г`;
- `молока 200 мл` → `молок`;
- `паприка 5 г` → `паприк`;
- `сметана 200 г` → `сметан`;
- `тыквенных семечек 30 г` → `семечек`;
- `греческого йогурта 200 г` → `греческого йогурт`;
- `завтраки: 1, 1` сохраняет duplicate recipe number, а передача двух одинаковых Recipe удваивает shopping amount;
- карточка с 500 ingredient lines имеет длину 6584.

Корневые участки: [`app/services/ingredient_normalizer.py:8`](../../app/services/ingredient_normalizer.py#L8), [`app/utils/text.py:66`](../../app/utils/text.py#L66), [`app/utils/text.py:112`](../../app/utils/text.py#L112), [`app/services/shopping_list_service.py:20`](../../app/services/shopping_list_service.py#L20), [`app/services/recipe_service.py:92`](../../app/services/recipe_service.py#L92).

## 6. Изоляция и flaky risk

### Плюсы

- Существующие тесты быстрые и не вызывают внешнюю сеть.
- OCR composition monkeypatches actual extraction.
- Shopping recipes представлены `SimpleNamespace`, поэтому DB не нужна.
- Test env defaults определены в [`tests/conftest.py:8`](../../tests/conftest.py#L8).

### Риски

- `setdefault` не перекрывает уже существующие environment values; `BaseSettings` также читает реальный `.env`. Тесты могут зависеть от локального окружения.
- Global settings/engine создаются при импорте; разные test order/env могут влиять на результат.
- Не проверяются async boundaries и реальная SQLite.
- 1.2-second media-group timer не имеет deterministic fake-clock test.
- Тесты не обращаются к внешним сервисам, поэтому flaky tests сейчас не выявлены; отсутствие flaky не доказано для будущих integration/E2E.

## 7. Результаты type check

Внешний Mypy без project config сообщил 102 ошибки. Их нельзя считать 102 runtime bugs: часть — Pydantic alias/stub noise и отсутствие `py.typed` у pytesseract. Но несколько групп полезны:

- `CallbackQuery.message` и `CallbackQuery.data` считаются optional во всех handlers;
- `message.bot` optional в file storage;
- variable reuse в `RecipeService.update_*`;
- dynamic `client_kwargs` для `AsyncOpenAI`;
- tests передают `session=None` при несовместимой аннотации.

До включения Mypy в CI нужен конфиг с plugins/target и постепенный baseline, а не механическое подавление.

## 8. Минимальная тестовая пирамида

### Unit — 60–70%

- таблица русских продуктовых форм, процентов, OCR noise и unit conflicts;
- parse plan с duplicates/ranges/invalid numbers;
- chunking Telegram messages;
- file policy и ProcessLock pure logic;
- Recipe/Shopping formatting.

### Integration — 20–25%

- async SQLite temp DB, repositories/services, family isolation;
- concurrent create/rename/delete and rollback;
- Alembic fresh upgrade + upgrade existing fixture;
- file download adapter с fake Bot;
- OCR adapter с stub runner.

### API/handler — 5–10%

- synthetic aiogram Message/CallbackQuery;
- auth allow/deny;
- upload FSM transitions;
- edit/delete confirmation;
- plan clear/finish.

### End-to-end — 3–5%

- отдельный test bot/token или mocked Telegram transport;
- image → draft → edit → save → browse → plan → shopping list;
- restart/recovery;
- Docker smoke.

### Contract tests

- OpenAI Structured Output against recorded/schema fixtures, без отправки production content;
- Telegram file metadata/download behavior;
- Tesseract/Poppler supported formats and failure mapping.

## 9. Следующий минимальный quality gate

1. Зафиксировать dependency lock.
2. Добавить pytest markers `unit`, `integration`, `contract`, `e2e`.
3. Добавить regressions для подтверждённых ошибок normalization/duplicate plan.
4. Добавить async SQLite integration fixture и family isolation tests.
5. Довести критические services/handlers не до абстрактного процента, а до scenario coverage.
6. В CI запускать compile, Ruff, configured Mypy, unit/integration, Alembic smoke, secret scan и Docker build.

