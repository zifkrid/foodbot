# Обновление и rollback FoodBot на VPS

Runbook предполагает hardening и ownership из
[`vps-deployment.md`](vps-deployment.md). Все релизы сначала проходят
[`staging-gate.md`](staging-gate.md). Команды используют immutable image digests;
rollback через переключение Git checkout не является production-процедурой.

## 1. Обязательные входные данные

Оператор заранее фиксирует оба digest и verified pre-update backup:

```bash
set -euo pipefail
cd /opt/foodbot/source/recipe_bot
CURRENT_IMAGE='registry.example/foodbot@sha256:REPLACE_CURRENT_64_HEX'
PREVIOUS_IMAGE='registry.example/foodbot@sha256:REPLACE_PREVIOUS_64_HEX'
for image in "$CURRENT_IMAGE" "$PREVIOUS_IMAGE"; do
  printf '%s\n' "$image" | grep -Eq '^.+@sha256:[0-9a-f]{64}$'
done
test "$CURRENT_IMAGE" != "$PREVIOUS_IMAGE"
export FOODBOT_IMAGE="$CURRENT_IMAGE"
```

Также нужны:

- `BACKUP_DB` — verified backup, созданный перед миграцией;
- `SENTINEL_TITLE` — существующий title семейной записи из staging evidence;
- отдельные allowed/denied staging Telegram identities;
- подтверждение, что для token работает one active poller.

## 2. Repository preflight без секретов

До доставки образа:

```bash
set -euo pipefail
python -m scripts.offline_smoke
python -m scripts.restore_drill --self-test
```

Сохраните stdout как local evidence. Это не доказывает Docker, image scan или
live Telegram behavior.

## 3. Состояние и backup перед update

```bash
set -euo pipefail
docker compose ps
docker compose exec -T bot python -m app.healthcheck
docker compose logs --tail=200 bot
CURRENT_HEAD="$(docker compose exec -T bot python -c \
  "from alembic.config import Config; from alembic.script import ScriptDirectory; print(ScriptDirectory.from_config(Config('alembic.ini')).get_current_head())")"
BACKUP_DB="backups/recipes_before_update_$(date +%Y-%m-%d_%H-%M-%S).db"
docker compose exec -T bot python -m app.services.backup_service \
  data/recipes.db "$BACKUP_DB"
docker compose down
UPLOADS_BACKUP="backups/uploads_before_update_$(date +%Y-%m-%d_%H-%M-%S).tar.gz"
FOODBOT_IMAGE="$CURRENT_IMAGE" docker compose run --rm --no-deps bot \
  python -m scripts.rollback_storage archive-uploads \
  --uploads uploads \
  --destination "$UPLOADS_BACKUP"
```

Нельзя делать plain file copy работающей SQLite DB. `backup_service` использует
SQLite Online Backup API и проверяет integrity/FK до публикации файла.
Архив uploads создаётся только после остановки poller. Helper запускается Compose от
service UID/GID `10001:10001`, читает каталоги с mode `750`, проверяет все члены tar и
публикует архив атомарно; host deploy user не должен обходить ownership или permissions.

Сделайте disposable restore drill backup текущим образом:

```bash
set -euo pipefail
SENTINEL_TITLE='REPLACE_WITH_EXISTING_FAMILY_SENTINEL'
docker compose run --rm --no-deps bot python -m scripts.restore_drill \
  --backup "$BACKUP_DB" \
  --expected-revision "$CURRENT_HEAD" \
  --sentinel-title "$SENTINEL_TITLE"
```

Не продолжайте, если любой check красный.

## 4. Update на pinned current image

```bash
set -euo pipefail
export FOODBOT_IMAGE="$CURRENT_IMAGE"
docker compose pull bot
docker image inspect "$CURRENT_IMAGE" --format '{{.Id}}'
trivy image --exit-code 1 --severity HIGH,CRITICAL "$CURRENT_IMAGE"
docker compose down
docker compose run --rm --no-deps bot python -m alembic upgrade head
docker compose run --rm --no-deps bot python -m alembic current
docker compose run --rm --no-deps bot python -m alembic check
docker compose up -d --no-build bot
```

Readiness и диагностика:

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

Затем повторите live smoke matrix из [`staging-gate.md`](staging-gate.md).

## 5. Read-only database compatibility preflight для rollback

Сначала остановите current poller. Commit `8dbad85` еще не содержит
`app.healthcheck`, поэтому previous image всегда запускается с отдельным
`docker-compose.rollback.yml`, который отключает только новый healthcheck.
Предыдущий image должен прочитать текущую DB, подтвердить exact Alembic head и
импортировать свой обычный process entrypoint. Обе команды используют интерфейсы,
которые уже присутствовали в baseline, и ничего не мигрируют:

```bash
set -euo pipefail
docker compose down
FOODBOT_IMAGE="$PREVIOUS_IMAGE" docker compose \
  -f docker-compose.yml -f docker-compose.rollback.yml pull bot
FOODBOT_IMAGE="$PREVIOUS_IMAGE" docker compose -f docker-compose.yml -f docker-compose.rollback.yml run --rm --no-deps bot \
  python -c "from app.config import settings; from app.db.database import assert_database_revision; assert_database_revision(settings.database_url); print('rollback_database_compatible')"
FOODBOT_IMAGE="$PREVIOUS_IMAGE" docker compose -f docker-compose.yml -f docker-compose.rollback.yml run --rm --no-deps bot \
  python -c "import app.main; print('previous_image_process_import_ok')"
```

Если обе команды успешны, rollback без database restore допустим. Health status
для previous image намеренно отсутствует; process evidence — running container,
логи и live Telegram:

```bash
set -euo pipefail
export FOODBOT_IMAGE="$PREVIOUS_IMAGE"
docker compose -f docker-compose.yml -f docker-compose.rollback.yml up -d --no-build bot
docker compose -f docker-compose.yml -f docker-compose.rollback.yml ps
docker compose -f docker-compose.yml -f docker-compose.rollback.yml logs --tail=200 bot
```

Выполните live `/start` и write/read: создайте disposable recipe, перечитайте его
и удалите с подтверждением. Запишите оба digest, вывод обоих preflight и observed
Telegram result. После evidence верните current image только по разделу 8.

## 6. Rollback с восстановлением несовместимой DB

Если previous image отклонил текущую revision, требуется verified backup,
созданный на совместимой revision. Сначала проверьте backup disposable drill
текущим образом, не касаясь live DB:

```bash
set -euo pipefail
export FOODBOT_IMAGE="$CURRENT_IMAGE"
PREVIOUS_HEAD="$(FOODBOT_IMAGE="$PREVIOUS_IMAGE" docker compose -f docker-compose.yml -f docker-compose.rollback.yml run --rm --no-deps bot \
  python -c "from alembic.config import Config; from alembic.script import ScriptDirectory; print(ScriptDirectory.from_config(Config('alembic.ini')).get_current_head())")"
docker compose run --rm --no-deps bot python -m scripts.restore_drill \
  --backup "$BACKUP_DB" \
  --expected-revision "$PREVIOUS_HEAD" \
  --sentinel-title "$SENTINEL_TITLE"
```

После PASS выполните замену через helper current image. Контейнер должен оставаться
остановленным:

```bash
set -euo pipefail
docker compose down
PRESERVED_DB="backups/recipes_before_atomic_replace_$(date +%Y-%m-%d_%H-%M-%S).db"
FOODBOT_IMAGE="$CURRENT_IMAGE" docker compose run --rm --no-deps bot \
  python -m scripts.rollback_storage replace-database \
  --live-database data/recipes.db \
  --source-backup "$BACKUP_DB" \
  --preserved-backup "$PRESERVED_DB" \
  --expected-revision "$PREVIOUS_HEAD" \
  --sentinel-title "$SENTINEL_TITLE"
```

`scripts.rollback_storage` работает от UID/GID `10001:10001`, захватывает тот же
`bot.lock`, который использует poller, и fail-closed проверяет `-wal`/`-shm`: ошибка
permissions не считается отсутствием sidecar. Helper сначала создаёт и проверяет
`$PRESERVED_DB`, затем восстанавливает backup SQLite Online Backup API в candidate в
каталоге `data`, проверяет integrity/FK/sentinel/revision и только после этого выполняет
`os.replace` на том же диске (`same filesystem`). Host `tar`, `sqlite3`, `mv`,
`sudo chown` и ослабление mode `750` для этой процедуры не нужны.

Теперь previous image обязан повторно пройти read-only compatibility preflight:

```bash
set -euo pipefail
FOODBOT_IMAGE="$PREVIOUS_IMAGE" docker compose -f docker-compose.yml -f docker-compose.rollback.yml run --rm --no-deps bot \
  python -c "from app.config import settings; from app.db.database import assert_database_revision; assert_database_revision(settings.database_url); print('rollback_database_compatible')"
FOODBOT_IMAGE="$PREVIOUS_IMAGE" docker compose -f docker-compose.yml -f docker-compose.rollback.yml run --rm --no-deps bot \
  python -c "import app.main; print('previous_image_process_import_ok')"
export FOODBOT_IMAGE="$PREVIOUS_IMAGE"
docker compose -f docker-compose.yml -f docker-compose.rollback.yml up -d --no-build bot
docker compose -f docker-compose.yml -f docker-compose.rollback.yml ps
```

Если helper или preflight не прошли, не запускайте poller. До финального атомарного
replace live DB остаётся прежней, а verified `$PRESERVED_DB` сохраняется для анализа;
возврат выполняйте только после повторного disposable drill.

## 7. Обязательная rollback evidence

Rollback считается выполненным только если на disposable staging фактически были:

1. pinned `CURRENT_IMAGE` и `PREVIOUS_IMAGE` digests;
2. остановка current poller;
3. read-only `assert_database_revision` previous image;
4. запуск previous image с rollback override, running process и чистые startup logs;
5. live `/start` и один write/read сценарий;
6. возврат current image после compatibility preflight.

Image scan, restore и rollback нельзя отмечать PASS по одному лишь наличию команд
в этом документе.

## 8. Возврат current image и полного healthcheck

Сначала остановите previous image тем же file set. Затем верните current image
без rollback override: только базовый Compose восстанавливает полный heartbeat,
schema и database healthcheck.

```bash
set -euo pipefail
export FOODBOT_IMAGE="$PREVIOUS_IMAGE"
docker compose -f docker-compose.yml -f docker-compose.rollback.yml down
export FOODBOT_IMAGE="$CURRENT_IMAGE"
docker compose pull bot
docker compose run --rm --no-deps bot \
  python -c "from app.config import settings; from app.db.database import assert_database_revision; assert_database_revision(settings.database_url); print('current_database_compatible')"
docker compose up -d --no-build bot
docker compose exec -T bot python -m app.healthcheck
docker compose ps
docker compose logs --tail=200 bot
```

Повторите live `/start` и write/read. Не добавляйте
`docker-compose.rollback.yml` к current `up`: иначе новый healthcheck останется
отключенным и return evidence недействителен.
