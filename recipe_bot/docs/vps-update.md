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
BACKUP_DB="backups/recipes_before_update_$(date +%Y-%m-%d_%H-%M-%S).db"
docker compose exec -T bot python -m app.services.backup_service \
  data/recipes.db "$BACKUP_DB"
tar -czf "backups/uploads_before_update_$(date +%Y-%m-%d_%H-%M-%S).tar.gz" uploads
```

Нельзя делать plain file copy работающей SQLite DB. `backup_service` использует
SQLite Online Backup API и проверяет integrity/FK до публикации файла.

Сделайте disposable restore drill backup текущим образом:

```bash
set -euo pipefail
CURRENT_HEAD="$(docker compose exec -T bot python -c \
  "from alembic.config import Config; from alembic.script import ScriptDirectory; print(ScriptDirectory.from_config(Config('alembic.ini')).get_current_head())")"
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

Сначала остановите current poller. Предыдущий image должен прочитать текущую DB и
сам подтвердить exact Alembic head; команда не мигрирует базу:

```bash
set -euo pipefail
docker compose down
FOODBOT_IMAGE="$PREVIOUS_IMAGE" docker compose pull bot
FOODBOT_IMAGE="$PREVIOUS_IMAGE" docker compose run --rm --no-deps bot \
  python -c "from app.config import settings; from app.db.database import assert_database_revision; assert_database_revision(settings.database_url); print('rollback_database_compatible')"
```

Если команда успешна, rollback без database restore допустим:

```bash
set -euo pipefail
export FOODBOT_IMAGE="$PREVIOUS_IMAGE"
docker compose up -d --no-build bot
docker compose exec -T bot python -m app.healthcheck
docker compose ps
```

Выполните live smoke. Запишите оба digest, вывод compatibility preflight,
readiness и observed Telegram result. После evidence верните current image только
через такую же остановку и preflight.

## 6. Rollback с восстановлением несовместимой DB

Если previous image отклонил текущую revision, требуется verified backup,
созданный на совместимой revision. Сначала проверьте backup disposable drill
текущим образом, не касаясь live DB:

```bash
set -euo pipefail
export FOODBOT_IMAGE="$CURRENT_IMAGE"
PREVIOUS_HEAD="$(FOODBOT_IMAGE="$PREVIOUS_IMAGE" docker compose run --rm --no-deps bot \
  python -c "from alembic.config import Config; from alembic.script import ScriptDirectory; print(ScriptDirectory.from_config(Config('alembic.ini')).get_current_head())")"
docker compose run --rm --no-deps bot python -m scripts.restore_drill \
  --backup "$BACKUP_DB" \
  --expected-revision "$PREVIOUS_HEAD" \
  --sentinel-title "$SENTINEL_TITLE"
```

После PASS создайте новый candidate через SQLite restore. Контейнер должен быть
остановлен, WAL/SHM sidecars отсутствовать:

```bash
set -euo pipefail
docker compose down
test ! -e data/recipes.db-wal
test ! -e data/recipes.db-shm
candidate="data/recipes.restore-$(date +%Y-%m-%d_%H-%M-%S).db"
sqlite3 "$candidate" ".restore '$BACKUP_DB'"
docker compose run --rm --no-deps bot python -m scripts.restore_drill \
  --backup "$candidate" \
  --expected-revision "$PREVIOUS_HEAD" \
  --sentinel-title "$SENTINEL_TITLE"
preserved="backups/recipes_before_restore_$(date +%Y-%m-%d_%H-%M-%S).db"
mv data/recipes.db "$preserved"
mv "$candidate" data/recipes.db
sudo chown 10001:10001 data/recipes.db
chmod 640 data/recipes.db
```

Теперь previous image обязан повторно пройти read-only compatibility preflight:

```bash
set -euo pipefail
FOODBOT_IMAGE="$PREVIOUS_IMAGE" docker compose run --rm --no-deps bot \
  python -c "from app.config import settings; from app.db.database import assert_database_revision; assert_database_revision(settings.database_url); print('rollback_database_compatible')"
export FOODBOT_IMAGE="$PREVIOUS_IMAGE"
docker compose up -d --no-build bot
docker compose exec -T bot python -m app.healthcheck
```

Если move или preflight не прошли, не запускайте poller. Верните сохраненный DB
только после анализа sidecars и повторного disposable drill.

## 7. Обязательная rollback evidence

Rollback считается выполненным только если на disposable staging фактически были:

1. pinned `CURRENT_IMAGE` и `PREVIOUS_IMAGE` digests;
2. остановка current poller;
3. read-only `assert_database_revision` previous image;
4. запуск previous image и green `python -m app.healthcheck`;
5. live `/start` и один write/read сценарий;
6. возврат current image после compatibility preflight.

Image scan, restore и rollback нельзя отмечать PASS по одному лишь наличию команд
в этом документе.
