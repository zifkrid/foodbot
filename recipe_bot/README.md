# Family Recipe Telegram Bot

Telegram-бот для семейной базы рецептов: принимает JPG/PNG/PDF, выполняет OCR,
показывает редактируемый черновик, сохраняет подтвержденный рецепт и строит
список покупок по плану меню.

## Возможности

- aiogram 3, SQLAlchemy 2, SQLite/aiosqlite и Alembic.
- Семейная авторизация через `ALLOWED_TELEGRAM_USER_IDS`; все recipe queries
  ограничены `family_id`.
- OCR для `.jpg`, `.jpeg`, `.png`, многостраничных `.pdf`; bounded upload/OCR
  limits и контролируемые ошибки.
- Идентифицируемые draft с защитой от stale callback и double save.
- Редактирование/удаление рецепта, button navigation, plan и shopping list.
- Опциональный LLM parser с local-parser fallback.
- Verified SQLite Online Backup и disposable restore drill.
- Fail-closed startup: polling начинается только на exact Alembic head.

## Документация оператора

- [`docs/quality-gate.md`](docs/quality-gate.md) — локальная и CI quality gate
  (Task 10 остается обязательным).
- [`docs/vps-deployment.md`](docs/vps-deployment.md) — hardening и первое
  развертывание.
- [`docs/vps-update.md`](docs/vps-update.md) — image-pinned update, database
  compatibility и rollback.
- [`docs/staging-gate.md`](docs/staging-gate.md) — обязательная staging matrix,
  restore, image scan и executed rollback evidence.
- [`docs/ux-priorities/README.md`](docs/ux-priorities/README.md) — статус
  сохраненного historical UX archive.

## Локальный запуск

Требуются Python 3.11+, Tesseract OCR и Poppler.

```bash
set -euo pipefail
python -m venv .venv
source .venv/bin/activate
python -m pip install --require-hashes -r requirements.lock
cp .env.example .env
mkdir -p data uploads backups
python -m alembic upgrade head
python -m app.main
```

`.env` локален и не должен попадать в VCS:

```env
BOT_TOKEN=telegram_bot_token
DATABASE_URL=sqlite+aiosqlite:///./data/recipes.db
UPLOAD_DIR=./uploads
ALLOWED_TELEGRAM_USER_IDS=telegram_id_1,telegram_id_2
OWNER_TELEGRAM_USER_ID=telegram_id_1
USE_LLM_PARSER=false
OPENAI_API_KEY=
HEARTBEAT_PATH=./data/heartbeat.json
HEARTBEAT_INTERVAL_SECONDS=15
HEARTBEAT_MAX_AGE_SECONDS=60
```

Не используйте реальные tokens/data в tests или staging. Для одного `BOT_TOKEN`
может работать только один active Telegram poller.

## Команды пользователя

- `/start` — доступ и главное меню.
- `/recipes` — категории и карточки рецептов.
- `/plan` — button/text planning и shopping list.
- `/edit категория номер` — открыть редактирование.
- `/rename категория номер Название` — переименовать.
- `/delete категория номер` — удалить с подтверждением.
- `/backup` — verified backup для владельца.

После upload бот сначала показывает draft. `Save` создает рецепт ровно один раз;
stale/double actions не должны менять новый active draft.

## Локальная проверка Task 12

Команды не читают project `.env` и используют disposable данные:

```bash
set -euo pipefail
python -m scripts.offline_smoke
python -m scripts.restore_drill --self-test
```

Offline smoke покрывает `/start`/auth denial, JPG/PDF boundaries,
stale/double draft, edit/delete, plan/list и LLM fallback. Это не заменяет live
Telegram staging acceptance.

Для запущенного приложения readiness проверяется так:

```bash
python -m app.healthcheck
```

Команда выводит только redacted JSON. Green возможен только при свежем event-loop
heartbeat, существующей DB и exact Alembic head; probe ничего не мигрирует.

## Docker security contract

`Dockerfile` и `docker-compose.yml` запускают bot как fixed UID/GID
`10001:10001`. Root filesystem read-only; writable только `data`, `uploads`,
`backups` и bounded `/tmp`. Compose включает `no-new-privileges`, `cap_drop: ALL`,
CPU/RAM/PID limits, init, bounded stop grace и healthcheck. Docker socket не
монтируется.

Перед первым Docker start:

```bash
set -euo pipefail
mkdir -p data uploads backups
sudo chown -R 10001:10001 data uploads backups
export FOODBOT_IMAGE='foodbot:local'
docker compose build --pull bot
docker compose run --rm --no-deps bot python -m alembic upgrade head
docker compose up -d --no-build bot
docker compose exec -T bot python -m app.healthcheck
```

Production/staging image должен быть pin по `@sha256:<64 hex>`, пройти Task 10
image/SBOM gate и staging Trivy scan. Финальная acceptance требует 8/8 live smoke,
verified restore и одного фактически выполненного rollback предыдущего pinned
image. Точные команды находятся в [`docs/staging-gate.md`](docs/staging-gate.md).

## Backup и restore

Работающую SQLite DB нельзя копировать обычным file copy. Создавайте verified
online backup:

```bash
python -m app.services.backup_service \
  data/recipes.db backups/recipes_$(date +%Y-%m-%d_%H-%M-%S).db
```

Проверяйте восстановление в GUID temp directory, не касаясь live DB:

```bash
python -m scripts.restore_drill \
  --backup backups/recipes_BACKUP.db \
  --expected-revision 0005_draft_recipe_set_null \
  --sentinel-title REPLACE_WITH_EXISTING_FAMILY_SENTINEL
```

Фактическое восстановление и rollback выполняются только при остановленном poller
по [`docs/vps-update.md`](docs/vps-update.md), с database compatibility preflight.
