# Развертывание FoodBot через Terraform на постоянном bastion

Terraform управляет только app-слоем. Bastion, bootstrap VPC/admin subnet, public IP bastion и state-backup bucket должны существовать по [bootstrap-инструкции](cloudru-bastion-bootstrap.md).

## 1. Проверьте чистое состояние после ручной репетиции

Ручные app VM, app subnet, app SG, SNAT, PostgreSQL и рабочий S3 bucket должны быть удалены. Иначе имена/CIDR конфликтуют с Terraform. Bootstrap-ресурсы остаются.

На bastion:

```bash
cd /opt/foodbot-control/repo
git fetch origin
git switch codex/cloudru-deployment
git pull --ff-only
terraform version
```

Проверьте бинарник провайдера:

```bash
test -x ~/.terraform.d/plugins/cloud.ru/cloudru/cloud/2.0.2/linux_amd64/terraform-provider-cloud_2.0.2_linux_amd64
```

## 2. Создайте входные данные

```bash
cd /opt/foodbot-control/repo/recipe_bot/infra/cloudru
cp terraform.tfvars.example terraform.tfvars
chmod 600 terraform.tfvars
nano terraform.tfvars
```

Обязательно замените:

- `project_id`, `object_storage_tenant_id`, `bootstrap_vpc_id`;
- zone и непересекающийся `app_subnet_cidr`;
- private/public адреса bastion;
- SSH public key;
- Ubuntu image ID, PostgreSQL specification ID;
- глобально уникальное имя рабочего S3 bucket.

`repository_url` оставьте пустым для private repository. Тогда код будет склонирован вручную после создания VM.

Terraform credentials не записываются в `terraform.tfvars`. Загрузите их из защищенного файла bastion:

```bash
set -a
. ~/.config/foodbot/terraform.env
set +a
umask 077

test -n "$TF_VAR_cloudru_auth_key_id"
test -n "$TF_VAR_cloudru_auth_secret"
```

## 3. Форматирование, инициализация и валидация

```bash
terraform fmt -check -recursive
terraform init -backend=false
terraform validate
```

Ожидаемый результат `terraform validate`: `Success! The configuration is valid.`

Провайдер закреплен на `cloud.ru/cloudru/cloud` 2.0.2. Он устанавливается из локальной директории bastion, поэтому предупреждение об `unauthenticated`/неполных platform checksums ожидаемо. Проверяйте checksum бинарника по официальному релизу.

## 4. Staged apply: сначала Telegram gate

Полный `apply` сразу создал бы платные PostgreSQL и S3. Сначала создайте только network/VM-часть:

```bash
terraform plan -out=telegram-gate.tfplan \
  -target=cloudru_evolution_compute_subnet.app \
  -target=cloudru_evolution_compute_nat_gateway.app \
  -target=cloudru_evolution_compute_security_group.app \
  -target=cloudru_evolution_compute_security_group_rule.ssh_from_bastion \
  -target=cloudru_evolution_compute_security_group_rule.egress_tcp \
  -target=cloudru_evolution_compute_security_group_rule.egress_dns \
  -target=cloudru_evolution_compute_security_group_rule.egress_ntp \
  -target=cloudru_evolution_compute_disk.app \
  -target=cloudru_evolution_compute_interface.app \
  -target=cloudru_evolution_compute_vm.app

terraform apply telegram-gate.tfplan
terraform output ssh_proxyjump_command
terraform output snat_public_ip
```

`-target` здесь используется только как осознанный двухфазный gate. После проверки обязательно выполните обычный full plan/apply, чтобы Terraform свел конфигурацию целиком.

Подключитесь с bastion к private IP:

```bash
APP_PRIVATE_IP="$(terraform output -raw app_vm_private_ip)"
ssh deploy@"$APP_PRIVATE_IP"
```

Проверьте cloud-init:

```bash
cloud-init status --wait
test -f /var/lib/foodbot-bootstrap-ready
docker --version
docker compose version
```

Введите Telegram token скрыто и выполните `getMe`:

```bash
read -rsp 'BOT_TOKEN: ' BOT_TOKEN
export BOT_TOKEN
echo
getent ahosts api.telegram.org
for attempt in 1 2 3 4 5; do
  curl --fail --silent --show-error \
    --connect-timeout 5 --max-time 15 \
    "https://api.telegram.org/bot${BOT_TOKEN}/getMe" >/dev/null || exit 10
done
unset BOT_TOKEN
```

Если Telegram API недоступен:

1. Не выполняйте полный apply.
2. Сохраните ошибку, DNS и `terraform output snat_public_ip`.
3. Вернитесь в Terraform directory и выполните `terraform destroy` — в state сейчас только gate-ресурсы.
4. Убедитесь, что app-слой удален, а bastion/VPC/state bucket сохранены.
5. Вариант обхода проектируется отдельно.

## 5. Полный plan и apply

После успешного Telegram gate:

```bash
terraform plan -out=foodbot.tfplan
terraform show foodbot.tfplan
terraform apply foodbot.tfplan
terraform output
```

Убедитесь, что plan не содержит секретов и не пытается создать/удалить bootstrap VPC или bastion.

Сразу создайте backup state на постоянном bastion:

```bash
cd /opt/foodbot-control/repo
./recipe_bot/scripts/backup-terraform-state.sh \
  recipe_bot/infra/cloudru/terraform.tfstate \
  BOOTSTRAP_STATE_BUCKET
```

Скрипт загружает timestamped copy в `https://s3.cloud.ru`. Рабочий state остается локальным на bastion с `umask 077`; backup bucket имеет versioning.

## 6. Создайте runtime credentials после apply

Terraform намеренно не создает PostgreSQL user/password и S3 access keys: иначе секреты попадут в state.

1. В консоли PostgreSQL откройте созданный cluster ID:

```bash
terraform output -raw postgresql_cluster_id
terraform output -raw postgresql_connection_string
```

Второй output помечен sensitive. Создайте пользователя `foodbot_app`, сделайте его владельцем базы `foodbot`, пароль сохраните в менеджере секретов.

2. Для `terraform output -raw s3_bucket_name` создайте отдельные S3 access/secret keys с минимальными правами рабочего bucket.
3. Не используйте Terraform service-account key внутри приложения.

## 7. Доставьте код и `.env`

Если `repository_url` был public, cloud-init уже создал `/opt/foodbot/app`. Иначе на app VM:

```bash
sudo install -d -o deploy -g deploy /opt/foodbot
git clone https://github.com/zifkrid/foodbot.git /opt/foodbot/app
cd /opt/foodbot/app
git switch codex/cloudru-deployment
```

Создайте `/opt/foodbot/app/recipe_bot/.env` с правами `600`. Полный шаблон приведен в [ручной инструкции](cloudru-manual-deployment.md#8-разверните-код-на-private-vm). Обязательны:

- `DATABASE_URL=postgresql+asyncpg://...` с URL-encoded password;
- `FILE_STORAGE_BACKEND=s3`, endpoint `https://s3.cloud.ru`, region `ru-central-1`;
- Telegram token и user IDs;
- `USE_LLM_PARSER=true`, `OPENAI_BASE_URL`, API key, model и timeout;
- дополнительные `PGHOST`, `PGPORT`, `PGUSER` для preflight.

## 8. Полный preflight и запуск

На app VM:

```bash
cd /opt/foodbot/app/recipe_bot
chmod 600 .env
set -a
. ./.env
set +a
./scripts/preflight.sh
docker compose build
docker compose up -d
docker compose ps
docker compose logs --tail=100 bot
```

Или выведите готовую ProxyJump-команду:

```bash
terraform output -raw preflight_command
```

Выполните smoke test из [demo checklist](cloudru-demo-checklist.md). После любых изменений инфраструктуры:

```bash
terraform plan
terraform apply
cd /opt/foodbot-control/repo
./recipe_bot/scripts/backup-terraform-state.sh \
  recipe_bot/infra/cloudru/terraform.tfstate BOOTSTRAP_STATE_BUCKET
```

Не редактируйте через UI ресурсы, находящиеся в Terraform state: provider 2.x предупреждает о риске drift при параллельном управлении.

## 9. Полное удаление Terraform app-слоя

1. На app VM выполните `docker compose down`.
2. При необходимости создайте ручной PostgreSQL backup/export и дождитесь завершения.
3. Очистите рабочий versioned S3 bucket: удалите текущие объекты, все версии и delete markers. Иначе удаление bucket может завершиться ошибкой.
4. На bastion сделайте backup state до удаления:

```bash
cd /opt/foodbot-control/repo
./recipe_bot/scripts/backup-terraform-state.sh \
  recipe_bot/infra/cloudru/terraform.tfstate BOOTSTRAP_STATE_BUCKET pre-destroy
cd recipe_bot/infra/cloudru
terraform plan -destroy -out=destroy.tfplan
terraform show destroy.tfplan
terraform apply destroy.tfplan
```

5. Сохраните финальный пустой state:

```bash
cd /opt/foodbot-control/repo
./recipe_bot/scripts/backup-terraform-state.sh \
  recipe_bot/infra/cloudru/terraform.tfstate BOOTSTRAP_STATE_BUCKET post-destroy
cd recipe_bot/infra/cloudru
terraform state list
```

`terraform state list` не должен выводить app-ресурсы. Если bucket не удален, очистите версии и повторите обычный `terraform destroy`.

В консоли проверьте billable leftovers: app VM, boot disk, SNAT public IP, Managed PostgreSQL и рабочий bucket должны отсутствовать. Bastion, его public IP/SG, admin subnet, bootstrap VPC и state-backup bucket должны сохраниться для следующего запуска.

## 10. Что показать на собеседовании

- `terraform plan`: зависимости и отсутствие runtime secrets.
- private IP app VM и ProxyJump вместо публичной VM.
- SNAT egress IP и Telegram-first gate.
- Managed PostgreSQL в private subnet.
- native `cloudru_evolution_obs_bucket`, а не generic AWS provider.
- автоматические миграции, healthcheck и LLM fallback.
- backup и контролируемый `terraform destroy` при сохранении bastion.
