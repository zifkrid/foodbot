# Полностью ручное развертывание FoodBot в Cloud.ru Evolution

Цель этого прогона — руками собрать тот же app-слой, который затем создаст Terraform. Постоянный bootstrap-слой заранее подготовьте по [инструкции bastion](cloudru-bastion-bootstrap.md).

## Что останется после bootstrap

Существуют и не удаляются: VPC, admin subnet, bastion VM с public IP, bastion security group и state-backup bucket. Далее создаются временные ресурсы FoodBot.

## 1. Зафиксируйте параметры

Перед началом выпишите:

- project ID, VPC ID, zone и Object Storage tenant ID;
- private/public IP bastion и его SSH public key;
- непересекающийся CIDR app subnet, например `10.20.0.0/24`;
- Telegram bot token и разрешенные Telegram user ID;
- URL, model ID и API key OpenAI-совместимого LLM-посредника.

Используйте одинаковую зону для app VM, SNAT и Managed PostgreSQL.

## 2. Создайте private app subnet

В консоли откройте Сеть → Подсети → Создать:

- имя `foodbot-demo-app-subnet`;
- тип Virtualization;
- VPC — bootstrap VPC;
- зона — зона bastion;
- адрес `10.20.0.0/24`, prefix `/24`;
- подсеть маршрутизируемая, не основная;
- DNS — предложенный Cloud.ru или разрешенный вашей организацией resolver.

Не назначайте app VM публичный IP.

## 3. Создайте SNAT и security group

В Сеть → sNAT-шлюзы создайте `foodbot-demo-snat` в той же VPC и зоне. Один SNAT дает исходящий интернет всем подходящим VM зоны, но не публикует их для входящих соединений.

Создайте `foodbot-demo-app-sg`:

| Направление | Протокол/порт | Источник/назначение | Назначение |
| --- | --- | --- | --- |
| ingress | TCP 22 | `BASTION_PRIVATE_IP/32` | SSH только через bastion |
| egress | TCP 1–65535 | `0.0.0.0/0` | HTTPS, PostgreSQL и package registry |
| egress | UDP 53 | `0.0.0.0/0` | DNS |
| egress | UDP 123 | `0.0.0.0/0` | NTP |

Не добавляйте ingress 80/443: бот работает через Telegram long polling и не принимает webhook.

## 4. Создайте app VM

Вычисления → Виртуальные машины → Создать:

- имя `foodbot-demo-app`;
- Ubuntu 24.04;
- ориентир 2 vCPU / 4 ГБ RAM;
- SSD 20 ГБ, шифрование включено;
- bootstrap VPC и app subnet;
- `foodbot-demo-app-sg`;
- public IP — **нет**;
- пользователь `deploy`, вход по SSH public key bastion/оператора.

С bastion проверьте private SSH:

```bash
ssh deploy@APP_PRIVATE_IP
```

С внешнего ПК используйте SSH ProxyJump; эквивалентная команда:

```bash
ssh -J deploy@BASTION_PUBLIC_IP deploy@APP_PRIVATE_IP
```

На app VM установите runtime:

```bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl git unzip docker.io docker-compose-v2 postgresql-client

case "$(uname -m)" in
  x86_64) aws_arch="x86_64" ;;
  aarch64|arm64) aws_arch="aarch64" ;;
  *) echo "Unsupported architecture: $(uname -m)" >&2; exit 1 ;;
esac

aws_tmp="$(mktemp -d)"
curl -fsSLo "$aws_tmp/awscliv2.zip" \
  "https://awscli.amazonaws.com/awscli-exe-linux-$aws_arch.zip"
unzip -q "$aws_tmp/awscliv2.zip" -d "$aws_tmp"
sudo "$aws_tmp/aws/install" \
  --install-dir /usr/local/aws-cli \
  --bin-dir /usr/local/bin
aws --version

sudo systemctl enable --now docker
sudo usermod -aG docker deploy
exit
```

Зайдите снова, чтобы применилось членство в группе `docker`.

## 5. Обязательный Telegram gate до платных PaaS-ресурсов

На app VM выполните проверку с реальным токеном. Токен не вставляйте в историю команд; безопаснее открыть subshell и ввести его скрыто:

```bash
read -rsp 'BOT_TOKEN: ' BOT_TOKEN
export BOT_TOKEN
echo
getent ahosts api.telegram.org
curl --fail --silent --show-error \
  --connect-timeout 5 --max-time 15 \
  "https://api.telegram.org/bot${BOT_TOKEN}/getMe" >/dev/null
echo "Telegram getMe passed"
unset BOT_TOKEN
```

Повторите `getMe` 3–5 раз. Если DNS, TLS или HTTP-запрос нестабилен/недоступен:

1. Не создавайте Managed PostgreSQL и рабочий Object Storage bucket.
2. Сохраните дату, ошибку curl, `getent` и public IP SNAT.
3. Остановите ручной rollout.
4. Удалите временные app VM/NIC/disk, app SG, app subnet и SNAT, если он не используется другими VM.
5. Не добавляйте обход в этот проект: вариант маршрутизации будет спроектирован отдельно.

Cloud.ru технически допускает исходящий интернет, но не гарантирует доступность Telegram API в условиях меняющихся ограничений в РФ.

## 6. Создайте Managed PostgreSQL

После успешного gate откройте Managed PostgreSQL → Создать кластер:

- имя `foodbot-demo-postgresql`;
- PostgreSQL 17;
- база `foodbot`, locale `C`;
- минимальная доступная спецификация;
- один узел / без primary-standby для demo;
- project, VPC, zone и **та же app subnet**;
- data disk 10 ГБ или разрешенный сервисом минимум;
- PgBouncer включен, pool mode `TRANSACTION`;
- backup по воскресеньям в 03:00, retention 14 дней.

Managed PostgreSQL доступен по внутреннему адресу. Скопируйте host, port и учетные данные `dbadmin` из блока подключения.

Создайте отдельного владельца приложения без передачи пароля в shell history:

```bash
createuser -h PG_PRIVATE_HOST -p 5432 -U dbadmin -P foodbot_app
psql -h PG_PRIVATE_HOST -p 5432 -U dbadmin -d postgres \
  -c 'ALTER DATABASE foodbot OWNER TO foodbot_app;'
```

Команды интерактивно запросят пароли. Не используйте `dbadmin` в `.env` приложения. Если политика сервиса запрещает `ALTER DATABASE`, создайте пользователя и БД-владельца через соответствующие вкладки консоли.

Проверьте подключение:

```bash
pg_isready -h PG_PRIVATE_HOST -p 5432 -U foodbot_app
psql -h PG_PRIVATE_HOST -p 5432 -U foodbot_app -d foodbot -c 'select current_database(), current_user;'
```

## 7. Создайте private Object Storage bucket

Хранение данных → Object Storage → Создать бакет:

- глобально уникальное имя, например `YOUR_PROJECT-foodbot-recipes`;
- класс `STANDARD`;
- квота 10 ГБ;
- versioning включен;
- публичный доступ/ACL не включать;
- lifecycle: abort incomplete multipart upload через 7 дней.

Создайте отдельные S3 access/secret keys для приложения. Ограничьте роль операциями list/get/put/delete только этого бакета, насколько позволяет IAM/ACL вашей организации. Secret показывается один раз — сохраните его в менеджере паролей.

Параметры приложения:

```text
S3_ENDPOINT_URL=https://s3.cloud.ru
S3_REGION=ru-central-1
S3_BUCKET=YOUR_BUCKET
```

## 8. Разверните код на private VM

На app VM:

```bash
sudo install -d -o deploy -g deploy /opt/foodbot
git clone https://github.com/zifkrid/foodbot.git /opt/foodbot/app
cd /opt/foodbot/app
git fetch origin
git switch codex/cloudru-deployment
cd recipe_bot
cp .env.example .env
chmod 600 .env
nano .env
```

Для private repository используйте deploy key. Не добавляйте access token в clone URL.

Заполните `.env`:

```dotenv
BOT_TOKEN='REPLACE_TELEGRAM_TOKEN'
OWNER_TELEGRAM_USER_ID=123456789
ALLOWED_TELEGRAM_USER_IDS=123456789

DATABASE_URL='postgresql+asyncpg://foodbot_app:URL_ENCODED_PASSWORD@PG_PRIVATE_HOST:5432/foodbot'
UPLOAD_DIR=/app/uploads
MAX_UPLOAD_SIZE_MB=20

FILE_STORAGE_BACKEND=s3
S3_ENDPOINT_URL=https://s3.cloud.ru
S3_REGION=ru-central-1
S3_BUCKET=REPLACE_BUCKET
S3_ACCESS_KEY_ID='REPLACE_S3_ACCESS_KEY'
S3_SECRET_ACCESS_KEY='REPLACE_S3_SECRET'
S3_OBJECT_PREFIX=recipes

USE_LLM_PARSER=true
OPENAI_BASE_URL=https://YOUR_LLM_INTERMEDIARY/v1
OPENAI_API_KEY='REPLACE_LLM_KEY'
OPENAI_MODEL=REPLACE_MODEL_ID
OPENAI_TIMEOUT_SECONDS=30

# Only scripts/preflight.sh reads these extra values; the bot ignores them.
PGHOST=PG_PRIVATE_HOST
PGPORT=5432
PGUSER=foodbot_app
```

Пароль в `DATABASE_URL` должен быть URL-encoded. Можно получить представление без вывода исходного пароля:

```bash
python3 -c 'import getpass, urllib.parse; print(urllib.parse.quote(getpass.getpass(), safe=""))'
```

## 9. Выполните полный preflight и запустите бот

```bash
cd /opt/foodbot/app/recipe_bot
set -a
. ./.env
set +a
./scripts/preflight.sh
docker compose build
docker compose up -d
docker compose ps
docker compose logs --tail=100 bot
```

`scripts/start.sh` выполняет `alembic upgrade head`, создает ready marker и запускает long polling. `python -m app.healthcheck` проверяет локальный процесс, поэтому временный сбой Telegram не вызывает бесконечный restart loop.

## 10. Smoke test

1. Напишите боту `/start` с разрешенного аккаунта.
2. Отправьте фото или PDF с `#завтрак`.
3. Убедитесь, что появился черновик и рецепт сохраняется.
4. Проверьте появление `s3://...` source URI в БД и объекта в private bucket.
5. Временно задайте неверный LLM endpoint и подтвердите, что показывается предупреждение, а локальный parser продолжает работу.
6. Верните корректный endpoint и проверьте LLM-путь.
7. Покажите `docker compose ps`, логи без секретов и `select count(*) from recipes`.

## 11. Полное ручное удаление app-слоя

Перед удалением сохраните нужные рецепты/backup БД и проверьте, что bootstrap-слой не выбран.

1. На app VM: `docker compose down`.
2. Удалите все объекты, версии и delete markers из рабочего S3 bucket, затем удалите bucket.
3. Удалите Managed PostgreSQL cluster и дождитесь завершения операции.
4. Удалите app VM, ее private interface и boot disk.
5. Удалите правила и `foodbot-demo-app-sg`.
6. Удалите SNAT только если его не используют другие VM зоны.
7. Удалите app subnet.
8. В биллинге и списках ресурсов проверьте отсутствие VM, disk, public IP SNAT, PostgreSQL и рабочего bucket.

Не удаляйте bastion, его public IP/security group/admin subnet, bootstrap VPC и state-backup bucket. Они нужны для следующего Terraform-прогона.
