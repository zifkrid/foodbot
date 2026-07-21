# FoodBot staging production gate

Этот gate выполняется в отдельном staging checkout/host до production rollout.
Never use a production token or production data. Для staging нужны disposable
Telegram bot token, отдельные SQLite/uploads/backups и две отдельные identities:
allowed и denied. Для каждого token допускается one active poller.

Статусы evidence: `PASS` — команда действительно выполнена и результат
наблюдался; `FAIL` — выполнена и красная; `PENDING` — не выполнена. Наличие
теста/runbook не является PASS live-проверки.

## 1. Входные данные

```bash
set -euo pipefail
export STAGING_BOT_TOKEN='REPLACE_DISPOSABLE_TOKEN'
export STAGING_ALLOWED_TELEGRAM_USER_ID='REPLACE_ALLOWED_ID'
export STAGING_DENIED_TELEGRAM_USER_ID='REPLACE_DENIED_ID'
export CURRENT_IMAGE='registry.example/foodbot@sha256:REPLACE_CURRENT_64_HEX'
export PREVIOUS_IMAGE='registry.example/foodbot@sha256:REPLACE_PREVIOUS_64_HEX'
test "$STAGING_ALLOWED_TELEGRAM_USER_ID" != "$STAGING_DENIED_TELEGRAM_USER_ID"
printf '%s\n' "$CURRENT_IMAGE" | grep -Eq '@sha256:[0-9a-f]{64}$'
printf '%s\n' "$PREVIOUS_IMAGE" | grep -Eq '@sha256:[0-9a-f]{64}$'
test "$CURRENT_IMAGE" != "$PREVIOUS_IMAGE"
```

Нужно отдельно подтвердить, что token/IDs/data path не production и что другой
poller с этим token остановлен.

## 2. Offline smoke и disposable restore self-test

В checkout без чтения project `.env`:

```bash
set -euo pipefail
python -m scripts.offline_smoke
python -m scripts.restore_drill --self-test
```

Offline harness запускает hermetic pytest-подматрицу для `/start`/auth, upload
boundaries, draft races, edit/delete, plan/list и LLM fallback. Он выводит JSON по
case и сам подставляет synthetic environment. Он не обращается в Telegram/LLM.

## 3. Image build/scan

```bash
set -euo pipefail
export FOODBOT_IMAGE="$CURRENT_IMAGE"
docker compose pull bot
docker image inspect "$CURRENT_IMAGE" --format '{{.Id}}'
trivy image --exit-code 1 --severity HIGH,CRITICAL "$CURRENT_IMAGE"
```

Зафиксируйте digest, Trivy version, command exit code и число HIGH/CRITICAL.
Task 10 CI image/SBOM gate остается обязательным; локальный scan его не заменяет.

## 4. Изолированный staging deploy

Работайте в отдельном, одноразовом каталоге, например
`/opt/foodbot-staging/recipe_bot`. Создайте `.env` только там:

```bash
set -euo pipefail
STAGING_SENTINEL="task12-staging-sentinel-$(date +%s)"
umask 077
cat > .env <<EOF
BOT_TOKEN=$STAGING_BOT_TOKEN
DATABASE_URL=sqlite+aiosqlite:///./data/recipes.db
UPLOAD_DIR=./uploads
ALLOWED_TELEGRAM_USER_IDS=$STAGING_ALLOWED_TELEGRAM_USER_ID
OWNER_TELEGRAM_USER_ID=$STAGING_ALLOWED_TELEGRAM_USER_ID
DEFAULT_FAMILY_TITLE=$STAGING_SENTINEL
USE_LLM_PARSER=false
OPENAI_API_KEY=
HEARTBEAT_PATH=./data/heartbeat.json
HEARTBEAT_INTERVAL_SECONDS=15
HEARTBEAT_MAX_AGE_SECONDS=60
EOF
mkdir -p data uploads backups
sudo chown -R 10001:10001 data uploads backups
chmod 750 data uploads backups
export FOODBOT_IMAGE="$CURRENT_IMAGE"
docker compose down
docker compose run --rm --no-deps bot python -m alembic upgrade head
docker compose up -d --no-build bot
```

Этот heredoc разрешен только на staging host; не вставляйте его вывод в evidence.

Readiness:

```bash
set -euo pipefail
for attempt in $(seq 1 12); do
  if docker compose exec -T bot python -m app.healthcheck; then
    break
  fi
  test "$attempt" -lt 12
  sleep 5
done
docker compose ps
docker compose logs --tail=200 bot
```

## 5. Live Telegram smoke matrix

Каждую строку проверяет allowed identity; auth denial — отдельная denied identity.
Используйте только disposable JPG/PDF без личных данных.

| Case | Действие и ожидаемый результат | Offline evidence | Live evidence |
|---|---|---|---|
| `/start` | allowed получает меню и доступ | `start_and_auth_denial` | required |
| `auth denial` | denied получает отказ, data не создаются | `start_and_auth_denial` | required |
| `JPG` | загрузка → OCR → draft → save → карточка | `jpg_and_pdf` | required |
| `PDF` | загрузка многостраничного PDF → draft → save | `jpg_and_pdf` | required |
| `stale/double draft` | старый callback не меняет active draft; double save создает один recipe | `stale_and_double_draft` | required |
| `edit/delete` | edit сохраняется; delete требует confirm и удаляет выбранный recipe | `edit_and_delete` | required |
| `plan/list` | recipe добавляется в plan; shopping list строится и читается | `plan_and_list` | required |
| `LLM fallback` | недоступный disposable LLM endpoint дает warning и local-parser draft | `llm_fallback` | required |

Live последовательность должна быть воспроизводимой:

1. Выполните `/start` с allowed account, затем с denied account.
2. Отправьте disposable JPG, проверьте draft и save; отдельно повторите с PDF.
3. Создайте draft A, затем draft B до нажатия кнопок A. Старый callback A не
   должен заменить B; двойное нажатие Save для B должно дать один recipe.
4. Измените title сохраненного recipe, перечитайте карточку, затем удалите через
   confirm и убедитесь, что recipe больше не находится.
5. Добавьте recipe в plan, постройте shopping list и перечитайте его.
6. Выполните описанный ниже LLM fallback, затем верните staging config.

Для live `LLM fallback` временно задайте на staging только:

```env
USE_LLM_PARSER=true
OPENAI_API_KEY=disposable-invalid-key
OPENAI_BASE_URL=http://127.0.0.1:9/v1
```

Пересоздайте один staging container, выполните JPG case и верните исходный
staging `.env`:

```bash
set -euo pipefail
docker compose up -d --force-recreate --no-build bot
docker compose exec -T bot python -m app.healthcheck
```

Не используйте production API key.

## 6. Backup/restore drill на staging data

После успешного `/start` family title равен `$STAGING_SENTINEL` и служит
application sentinel:

```bash
set -euo pipefail
BACKUP_DB="backups/task12_staging_$(date +%Y-%m-%d_%H-%M-%S).db"
docker compose exec -T bot python -m app.services.backup_service \
  data/recipes.db "$BACKUP_DB"
HEAD_REVISION="$(docker compose exec -T bot python -c \
  "from alembic.config import Config; from alembic.script import ScriptDirectory; print(ScriptDirectory.from_config(Config('alembic.ini')).get_current_head())")"
docker compose run --rm --no-deps bot python -m scripts.restore_drill \
  --backup "$BACKUP_DB" \
  --expected-revision "$HEAD_REVISION" \
  --sentinel-title "$STAGING_SENTINEL"
```

JSON должен показать `integrity_check=ok`, zero foreign key violations,
`sentinel=present` и exact revision. Drill создает GUID temp restore и удаляет его;
live DB не изменяется.

## 7. Executed rollback

Previous image не содержит `app.healthcheck`, поэтому выполните точные команды из
[`vps-update.md`](vps-update.md) с `docker-compose.rollback.yml`: read-only
database preflight и `import app.main`, затем фактический start previous image,
running process/log evidence, live `/start` и write/read case. Если DB
incompatible, используйте verified pre-migration backup и
`python -m scripts.rollback_storage replace-database` в current image. Архив uploads
также создавайте через `scripts.rollback_storage archive-uploads`. Оба helper-вызова
выполняются через Compose от service UID/GID `10001:10001`, поэтому host deploy user
не должен обходить mode `750`. Верните current image без override, подтвердите green
`python -m app.healthcheck`, затем повторите live `/start` и write/read.

Rollback считается `PENDING`, пока previous image фактически не запускался.

## 8. Evidence record

В release record заполните только наблюдавшееся:

| Evidence | Status | Exact command/input identifier | Observed result |
|---|---|---|---|
| Offline smoke | PENDING | `python -m scripts.offline_smoke` | — |
| Disposable restore self-test | PENDING | `python -m scripts.restore_drill --self-test` | — |
| Docker build/pull | PENDING | current digest | — |
| Image scan | PENDING | digest + Trivy version | — |
| Container policy/readiness | PENDING | compose + health JSON | — |
| Live Telegram matrix (8/8) | PENDING | disposable bot/identity labels, never token values | — |
| Staging backup/restore | PENDING | safe backup basename + revision | — |
| Previous-image rollback | PENDING | current/previous digests | — |

Gate закрыт только при `PASS` всех строк. Любой `PENDING` сохраняет release в
состоянии pending external acceptance.
