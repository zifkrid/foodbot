# Постоянный bastion и bootstrap-слой Cloud.ru

Этот слой создается вручную один раз и сохраняется между ручным и Terraform-развертываниями FoodBot.

## 1. Создайте постоянные ресурсы

В одном проекте и одной зоне доступности создайте через консоль Cloud.ru:

1. VPC `foodbot-bootstrap-vpc`.
2. Маршрутизируемую подсеть `foodbot-admin-subnet`, например `10.10.0.0/24`.
3. Security group `foodbot-bastion-sg`:
   - ingress TCP `22` из `0.0.0.0/0`, так как оператор подключается из разных сетей;
   - не добавляйте `::/0`, если у bastion нет публичного IPv6; если IPv6 нужен, примените к нему те же SSH-ограничения;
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

Создайте отдельный Ed25519-ключ с парольной фразой на каждом рабочем устройстве. Не копируйте один приватный ключ между устройствами:

```bash
ssh-keygen -t ed25519 -a 64 -f ~/.ssh/foodbot_cloudru
```

Добавьте публичные ключи в `~deploy/.ssh/authorized_keys`, загрузите один из них при создании VM и проверьте вход:

```bash
ssh -i ~/.ssh/foodbot_cloudru deploy@BASTION_PUBLIC_IP
```

Убедитесь, что пользователь `deploy` существует. Не закрывая текущую SSH-сессию, создайте конфигурацию, которая обрабатывается раньше cloud-init drop-in:

```bash
sudo install -d -m 0755 /etc/ssh/sshd_config.d
sudo tee /etc/ssh/sshd_config.d/00-foodbot-hardening.conf >/dev/null <<'EOF'
PubkeyAuthentication yes
AuthenticationMethods publickey
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin no
AllowUsers deploy
MaxAuthTries 3
LoginGraceTime 30
X11Forwarding no
AllowAgentForwarding no
PermitTunnel no
GatewayPorts no
EOF

sudo sshd -t
sudo systemctl reload ssh.service
```

Если `sshd -t` вернул ошибку, не перезагружайте SSH и исправьте конфигурацию из текущей сессии. После успешного reload откройте второй терминал и повторите вход по ключу. Первую сессию закрывайте только после успешной проверки второго подключения.

Ограничьте частоту новых SSH-подключений локальным firewall. Правило добавляется до включения UFW, чтобы не потерять доступ:

```bash
sudo apt-get update
sudo apt-get install -y ufw unattended-upgrades
sudo tee /etc/apt/apt.conf.d/20auto-upgrades >/dev/null <<'EOF'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
EOF
sudo ufw default deny incoming
sudo ufw default allow outgoing
sudo ufw limit 22/tcp
sudo ufw --force enable
sudo ufw status verbose
```

Public SSH будет регулярно сканироваться. Это ожидаемо: безопасность обеспечивается ключами, запретом паролей/root, минимальным числом открытых портов, rate limiting и обновлениями ОС. Периодически проверяйте попытки входа:

```bash
sudo journalctl -u ssh.service --since '24 hours ago'
```

После появления app VM можно добавить на рабочем ПК `~/.ssh/config`:

```sshconfig
Host foodbot-bastion
  HostName BASTION_PUBLIC_IP
  User deploy
  IdentityFile ~/.ssh/foodbot_cloudru
  IdentitiesOnly yes

Host foodbot-app
  HostName APP_PRIVATE_IP
  User deploy
  IdentityFile ~/.ssh/foodbot_cloudru
  IdentitiesOnly yes
  ProxyJump foodbot-bastion
```

`ProxyJump` не требует agent forwarding: клиент устанавливает SSH-соединение с app VM через bastion, а приватный ключ остается на рабочем устройстве. При первом подключении сверяйте fingerprint host key с данными из консоли Cloud.ru.

Репозиторий, Terraform и state останутся на bastion; рабочий ПК нужен только как SSH-терминал.

## 3. Установите инструменты на bastion

Ubuntu 24.04 не содержит пакет `awscli` в штатном репозитории. Установите официальный AWS CLI v2 с учетом архитектуры VM:

```bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl git unzip postgresql-client jq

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
```

Для Terraform не рассчитывайте на прямую загрузку с `releases.hashicorp.com` из bastion: [HashiCorp публично сообщал об ограничении доступности продуктов в России и Беларуси](https://discuss.hashicorp.com/t/access-to-releases-hashicorp-com-is-denied/36348), поэтому российский egress Cloud.ru может получать HTTP 404. Для фактической установки использовался следующий воспроизводимый маршрут:

1. На рабочем ПК с включенным VPN откройте [официальный релиз Terraform 1.15.9](https://releases.hashicorp.com/terraform/1.15.9/) в браузере и скачайте `terraform_1.15.9_linux_amd64.zip`.
2. Отключать VPN до завершения скачивания не нужно. Передавайте на bastion только полученный ZIP, не распаковывая его на Windows.
3. С рабочего ПК загрузите архив на bastion по SCP:

```bash
scp -i ~/.ssh/foodbot_cloudru \
  ~/Downloads/terraform_1.15.9_linux_amd64.zip \
  deploy@BASTION_PUBLIC_IP:/tmp/
```

4. На bastion проверьте архитектуру и SHA256, затем установите бинарник:

```bash
test "$(uname -m)" = "x86_64"

echo "76edd0b22d2f27d3d2e097cd793209646f719cf60f02ff3af626b07361137da1  /tmp/terraform_1.15.9_linux_amd64.zip" \
  | sha256sum --check

sudo unzip -o /tmp/terraform_1.15.9_linux_amd64.zip -d /usr/local/bin
sudo chmod 0755 /usr/local/bin/terraform
terraform version
```

Ожидается `Terraform v1.15.9`. Если VM имеет ARM64, скачайте `linux_arm64` и используйте checksum из официального `terraform_1.15.9_SHA256SUMS`; не запускайте AMD64-бинарник на ARM.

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

- Оставляйте извне открытым только TCP `22`; не публикуйте Terraform, Docker API, PostgreSQL или служебные порты.
- Поддерживайте key-only SSH, UFW rate limiting и автоматические security updates; после изменений повторяйте `sshd -t` и вход второй сессией.
- Используйте отдельный публичный ключ для каждого устройства и немедленно удаляйте потерянные ключи из `authorized_keys`.
- Не запускайте бот на bastion.
- Не храните `.env` приложения вместе с Terraform state.
- После каждого `apply` и перед/после `destroy` запускайте `scripts/backup-terraform-state.sh`.
- Перед удалением bastion сначала скачайте state и проверьте backup в S3.
- Ротируйте Terraform и S3 credentials после демонстрации.
