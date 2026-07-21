# Развертывание FoodBot на VPS

Это основной runbook первичного развертывания. Обновление и rollback описаны в
[`vps-update.md`](vps-update.md), обязательный staging gate — в
[`staging-gate.md`](staging-gate.md). Невыполненную проверку нельзя отмечать как
успешную.

## 1. Runtime-контракт

FoodBot использует Telegram long polling и не открывает входящие HTTP-порты.
Допустим ровно один poller на один `BOT_TOKEN`.

Контейнер запускается как UID/GID `10001:10001`. Compose включает
`no-new-privileges`, удаляет все Linux capabilities, делает root filesystem
read-only, оставляет writable только `data`, `uploads`, `backups` и ограниченный
`/tmp` tmpfs. Лимиты: 1 CPU, 768 MiB RAM и 128 PID. Docker socket контейнеру не
передается.

Health/readiness — это команда `python -m app.healthcheck`. Она ничего не
мигрирует и возвращает JSON с кодом 0 только когда:

- SQLite-файл существует и читается;
- текущая Alembic revision точно равна head образа;
- heartbeat event loop существует, валиден и не старше 60 секунд.

Heartbeat появляется только после schema validation. При штатной остановке он
удаляется; ошибка его atomic publish завершает polling process.

## 2. Хост и Docker

Поддерживаемая база: Debian 12 или Ubuntu Server 22.04/24.04, минимум 1 vCPU,
1 GiB RAM и 20 GiB SSD. Установите Docker Engine, Compose plugin, Git, SQLite CLI
и Trivy из доверенных репозиториев вашей ОС:

```bash
set -euo pipefail
sudo apt update
sudo apt install -y ca-certificates curl git sqlite3
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker "$USER"
docker --version
docker compose version
trivy --version
```

Перелогиньтесь после добавления в группу `docker`. Настройте SSH keys, запрет
root/password login, UFW с разрешенным только OpenSSH, fail2ban и unattended
security updates. Боту нужен только исходящий доступ к Telegram и, при включенном
LLM, к выбранному API.

## 3. Checkout, секреты и writable mounts

```bash
set -euo pipefail
sudo mkdir -p /opt/foodbot
sudo chown "$USER":"$USER" /opt/foodbot
git clone REPOSITORY_URL /opt/foodbot/source
cd /opt/foodbot/source/recipe_bot
cp .env.example .env
chmod 600 .env
mkdir -p data uploads backups
sudo chown -R 10001:10001 data uploads backups
chmod 750 data uploads backups
```

Заполните `.env` локально на VPS, не печатайте его в лог и не коммитьте:

```env
BOT_TOKEN=telegram_bot_token
DATABASE_URL=sqlite+aiosqlite:///./data/recipes.db
UPLOAD_DIR=./uploads
ALLOWED_TELEGRAM_USER_IDS=111111111,222222222
OWNER_TELEGRAM_USER_ID=111111111
DEFAULT_FAMILY_TITLE=Семейные рецепты
USE_LLM_PARSER=false
OPENAI_API_KEY=
HEARTBEAT_PATH=./data/heartbeat.json
HEARTBEAT_INTERVAL_SECONDS=15
HEARTBEAT_MAX_AGE_SECONDS=60
```

В staging используются отдельный checkout, отдельный `.env`, disposable token,
data и Telegram identities. Production token/data в staging запрещены; см.
[`staging-gate.md`](staging-gate.md).

## 4. Локальный preflight репозитория

До доставки образа выполните на доверенной машине без production secrets:

```bash
set -euo pipefail
python -m scripts.offline_smoke
python -m scripts.restore_drill --self-test
```

Это offline evidence, а не замена live Telegram или Docker/image-scan gate.

## 5. Сборка или получение pinned image

Для локальной сборки:

```bash
set -euo pipefail
export FOODBOT_IMAGE='foodbot:local'
docker compose build --pull bot
docker image inspect "$FOODBOT_IMAGE" --format '{{.Id}}'
trivy image --exit-code 1 --severity HIGH,CRITICAL "$FOODBOT_IMAGE"
```

Для production/staging предпочтителен immutable registry digest:

```bash
set -euo pipefail
CURRENT_IMAGE='registry.example/foodbot@sha256:REPLACE_WITH_64_HEX_DIGEST'
printf '%s\n' "$CURRENT_IMAGE" | grep -Eq '@sha256:[0-9a-f]{64}$'
export FOODBOT_IMAGE="$CURRENT_IMAGE"
docker compose pull bot
```

Не используйте floating tag как rollback identifier.

## 6. Alembic и первый запуск

Новая база создается только явной operator-командой. Приложение само миграции не
запускает:

```bash
set -euo pipefail
docker compose down
docker compose run --rm --no-deps bot python -m alembic upgrade head
docker compose run --rm --no-deps bot python -m alembic current
docker compose run --rm --no-deps bot python -m alembic check
docker compose up -d --no-build bot
```

Readiness проверяется в уже запущенном контейнере:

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

Ожидаемый health payload:

```json
{"reason":"ready","status":"ok"}
```

## 7. Alerts и действия

- Alert warning: контейнер `unhealthy` непрерывно 2 минуты. Сразу сохраните
  `docker compose ps` и последние 200 строк логов, проверьте JSON reason.
- Alert critical: 3 restart за 15 минут или процесс остановлен. Не удаляйте
  heartbeat вручную и не обходите schema gate; остановите rollout.
- Alert backup: нет verified backup моложе 25 часов.
- Alert disk: filesystem с `data/uploads/backups` заполнен более чем на 80%.

`database_missing` требует проверки mount/ownership. `schema_not_at_head`
требует verified backup и Alembic-процедуру из update runbook.
`heartbeat_missing`, `heartbeat_invalid` или `heartbeat_stale` требуют проверки
процесса/event loop; restart допускается только после сохранения диагностики.

## 8. Verified backup и restore drill

Нельзя копировать работающую SQLite базу обычным file copy. Используйте SQLite
Online Backup API из приложения:

```bash
set -euo pipefail
BACKUP_DB="backups/recipes_$(date +%Y-%m-%d_%H-%M-%S).db"
docker compose exec -T bot python -m app.services.backup_service \
  data/recipes.db "$BACKUP_DB"
HEAD_REVISION="$(docker compose exec -T bot python -c \
  "from alembic.config import Config; from alembic.script import ScriptDirectory; print(ScriptDirectory.from_config(Config('alembic.ini')).get_current_head())")"
SENTINEL_TITLE='REPLACE_WITH_EXISTING_FAMILY_SENTINEL'
docker compose run --rm --no-deps bot python -m scripts.restore_drill \
  --backup "$BACKUP_DB" \
  --expected-revision "$HEAD_REVISION" \
  --sentinel-title "$SENTINEL_TITLE"
```

Успех означает, что disposable restore прошел `integrity_check`,
`foreign_key_check`, проверку sentinel и Alembic revision. Фактическая замена
production DB и совместимый rollback выполняются только по
[`vps-update.md`](vps-update.md).

## 9. После развертывания

Выполните полностью [`staging-gate.md`](staging-gate.md), включая live `/start`,
auth denial, JPG, PDF, stale/double draft, edit/delete, plan/list, LLM fallback,
restore и rollback. Затем зафиксируйте фактически наблюдавшиеся команды/результаты.

Production выпуск запрещен, пока staging matrix, restore drill, image scan и один
rollback не имеют статуса PASS.
