# Постоянный bastion и bootstrap-слой Cloud.ru

Этот слой создается вручную один раз и сохраняется между ручным и Terraform-развертываниями FoodBot.

## 1. Создайте постоянные ресурсы

В одном проекте и одной зоне доступности создайте через консоль Cloud.ru:

1. VPC `foodbot-bootstrap-vpc`.
2. Маршрутизируемую подсеть `foodbot-admin-subnet`, например `10.10.0.0/24`.
3. Security group `foodbot-bastion-sg`:
   - ingress TCP `22` только с вашего текущего публичного адреса `/32`;
   - egress TCP `1-65535` в `0.0.0.0/0`;
   - egress UDP `53` и `123`.
4. VM `foodbot-bastion`, Ubuntu 24.04, минимальный flavor, диск 10–20 ГБ, интерфейс в admin subnet и отдельный public IP.
5. Приватный бакет `...-foodbot-tfstate-backups` класса `STANDARD`: включите versioning, квоту и запрет публичного доступа.
6. Бюджетное уведомление проекта.

Сохраните в менеджере паролей:

- project ID, VPC ID и zone name;
- private/public IP bastion;
- Object Storage tenant ID;
- имя state-backup bucket.

Эти объекты не добавляются в `recipe_bot/infra/cloudru` и не должны быть удалены командой `terraform destroy`.

## 2. Подготовьте SSH

Загрузите публичный ключ в bastion и проверьте вход:

```bash
ssh deploy@BASTION_PUBLIC_IP
```

После появления app VM можно добавить на рабочем ПК `~/.ssh/config`:

```sshconfig
Host foodbot-bastion
  HostName BASTION_PUBLIC_IP
  User deploy
  IdentityFile ~/.ssh/id_ed25519

Host foodbot-app
  HostName APP_PRIVATE_IP
  User deploy
  IdentityFile ~/.ssh/id_ed25519
  ProxyJump foodbot-bastion
```

Репозиторий, Terraform и state останутся на bastion; рабочий ПК нужен только как SSH-терминал.

## 3. Установите инструменты на bastion

```bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl git unzip awscli postgresql-client jq

curl -fsSLo /tmp/terraform.zip \
  https://releases.hashicorp.com/terraform/1.15.9/terraform_1.15.9_linux_amd64.zip
sudo unzip -o /tmp/terraform.zip -d /usr/local/bin
terraform version
```

Провайдер 2.0.2 распространяется Cloud.ru отдельным бинарником:

```bash
provider_dir="$HOME/.terraform.d/plugins/cloud.ru/cloudru/cloud/2.0.2/linux_amd64"
mkdir -p "$provider_dir"
curl -fsSL -o "$provider_dir/terraform-provider-cloud_2.0.2_linux_amd64" \
  https://github.com/cloud-ru/evo-terraform/releases/download/2.0.2/terraform-provider-cloud_2.0.2_linux_amd64
chmod 0755 "$provider_dir/terraform-provider-cloud_2.0.2_linux_amd64"
```

Сверьте URL и checksum с [официальным релизом](https://github.com/cloud-ru/evo-terraform/releases/tag/2.0.2) перед выполнением.

## 4. Подготовьте service account для Terraform

Создайте отдельный сервисный аккаунт. Для первого demo можно временно назначить роль администратора проекта, затем сократить права до Compute, network, Managed PostgreSQL и Object Storage. Выпустите access key ID/secret с ограниченным сроком.

На bastion создайте файл вне репозитория:

```bash
install -d -m 700 ~/.config/foodbot
install -m 600 /dev/null ~/.config/foodbot/terraform.env
nano ~/.config/foodbot/terraform.env
```

Содержимое вводится вручную, без commit:

```bash
export TF_VAR_cloudru_auth_key_id='REPLACE_ME'
export TF_VAR_cloudru_auth_secret='REPLACE_ME'
```

Перед Terraform-командами:

```bash
set -a
. ~/.config/foodbot/terraform.env
set +a
umask 077
```

Для backup state настройте отдельные S3 access/secret key в `~/.aws/credentials` с правами только на state-backup bucket. Права файла — `600`. Не используйте эти ключи в приложении.

## 5. Разместите репозиторий

```bash
sudo install -d -o "$USER" -g "$USER" /opt/foodbot-control
git clone https://github.com/zifkrid/foodbot.git /opt/foodbot-control/repo
cd /opt/foodbot-control/repo
git fetch origin
git switch codex/cloudru-deployment
```

Для private repository используйте deploy key или credential helper; токен не вставляйте в URL remote.

## 6. Правила эксплуатации bastion

- Обновляйте ОС и закрывайте SSH всем адресам, кроме `/32` администратора.
- Не запускайте бот на bastion.
- Не храните `.env` приложения вместе с Terraform state.
- После каждого `apply` и перед/после `destroy` запускайте `scripts/backup-terraform-state.sh`.
- Перед удалением bastion сначала скачайте state и проверьте backup в S3.
- Ротируйте Terraform и S3 credentials после демонстрации.
