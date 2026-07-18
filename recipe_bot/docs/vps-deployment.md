# Развертывание FoodBot на VPS

Документ описывает production-развертывание Telegram-бота `recipe_bot` на VPS. Рекомендуемый способ запуска - Docker Compose: он повторяемый, проще обновляется и уже учитывает системные зависимости OCR.

## 1. Рекомендуемые параметры VPS

Минимально для личного/семейного использования:

- CPU: 1 vCPU.
- RAM: 1 GB.
- Диск: 15-20 GB SSD.
- Сеть: стабильный исходящий доступ к Telegram API и, если включен LLM-парсер, к OpenAI API или совместимому API.
- Архитектура: x86_64 или arm64, если провайдер поддерживает Docker-образы Python.

Рекомендуемо с запасом:

- CPU: 2 vCPU.
- RAM: 2 GB.
- Диск: 30 GB SSD.
- Swap: 1-2 GB, особенно на VPS с 1 GB RAM.

Когда нужен запас:

- много PDF или крупных изображений;
- частая OCR-обработка;
- включен LLM-парсер;
- на сервере размещаются другие сервисы.

## 2. Рекомендуемые ОС

Приоритет для deb-систем:

1. Debian 12 Bookworm.
2. Ubuntu Server 24.04 LTS.
3. Ubuntu Server 22.04 LTS.

Debian 12 - хороший базовый вариант для небольшого VPS: стабильный, легкий, с актуальным Docker. Ubuntu 24.04 LTS удобна, если у провайдера лучше поддерживаются Ubuntu-образы.

## 3. Что запускается

Бот работает через Telegram long polling, поэтому ему не нужны открытые HTTP-порты, домен, nginx и HTTPS. Контейнеру нужен только исходящий интернет.

Состав проекта:

- Python 3.11.
- aiogram 3.x.
- SQLite через SQLAlchemy/aiosqlite.
- Tesseract OCR с русским языком.
- Poppler для обработки PDF.
- Docker Compose service `bot`.
- Постоянные данные в директориях `data`, `uploads`, `backups`.

Схема SQLite создается и обновляется только через Alembic. При запуске приложение проверяет revision и отказывается начинать polling, если база не находится на `head`.

## 4. Системные пакеты на VPS

Для Docker-развертывания на хосте нужны:

```bash
sudo apt update
sudo apt install -y ca-certificates curl gnupg git ufw fail2ban nano cron
```

Docker и Compose plugin:

```bash
curl -fsSL https://get.docker.com | sudo sh
sudo apt install -y docker-compose-plugin
sudo systemctl enable --now docker
docker --version
docker compose version
```

Если планируется нативный запуск без Docker, дополнительно нужны:

```bash
sudo apt install -y python3 python3-venv python3-pip tesseract-ocr tesseract-ocr-rus poppler-utils
```

Для production предпочтителен Docker-вариант, потому что `Dockerfile` уже устанавливает `tesseract-ocr`, `tesseract-ocr-rus` и `poppler-utils` внутри контейнера.

## 5. Первичная настройка безопасности VPS

### 5.1. Создать отдельного пользователя

Подключитесь под `root`:

```bash
ssh root@SERVER_IP
```

Создайте пользователя:

```bash
adduser deploy
usermod -aG sudo deploy
usermod -aG docker deploy
```

Скопируйте SSH-ключи root-пользователя новому пользователю, если ключ уже добавлен:

```bash
rsync --archive --chown=deploy:deploy ~/.ssh /home/deploy
```

Дальше переподключитесь:

```bash
ssh deploy@SERVER_IP
```

### 5.2. Настроить firewall

Так как бот работает через polling, открывать 80/443 не нужно.

```bash
sudo ufw default deny incoming
sudo ufw default allow outgoing
sudo ufw allow OpenSSH
sudo ufw enable
sudo ufw status verbose
```

Если позже появится web-интерфейс, тогда отдельно откройте 80/443:

```bash
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
```

### 5.3. Усилить SSH

Откройте конфиг:

```bash
sudo nano /etc/ssh/sshd_config
```

Рекомендуемые параметры:

```sshconfig
PermitRootLogin no
PasswordAuthentication no
PubkeyAuthentication yes
X11Forwarding no
```

Проверьте конфиг и перезапустите SSH:

```bash
sudo sshd -t
sudo systemctl restart ssh
```

Важно: перед отключением паролей убедитесь, что вход по SSH-ключу для пользователя `deploy` работает в новой SSH-сессии.

### 5.4. Включить fail2ban

```bash
sudo systemctl enable --now fail2ban
sudo systemctl status fail2ban --no-pager
```

Минимальный локальный конфиг:

```bash
sudo nano /etc/fail2ban/jail.local
```

```ini
[sshd]
enabled = true
port = ssh
maxretry = 5
findtime = 10m
bantime = 1h
```

Применить:

```bash
sudo systemctl restart fail2ban
```

### 5.5. Автообновления безопасности

```bash
sudo apt install -y unattended-upgrades
sudo dpkg-reconfigure unattended-upgrades
```

## 6. Подготовка проекта

Перейдите в директорию для приложений:

```bash
sudo mkdir -p /opt/foodbot
sudo chown deploy:deploy /opt/foodbot
cd /opt/foodbot
```

Склонируйте репозиторий:

```bash
git clone REPOSITORY_URL .
```

Если репозиторий содержит корневую папку `recipe_bot`, перейдите в нее:

```bash
cd recipe_bot
```

Проверьте, что рядом есть файлы:

```bash
ls -la
ls -la Dockerfile docker-compose.yml requirements.txt
```

## 7. Настройка окружения

Создайте `.env`:

```bash
cp .env.example .env
nano .env
```

Пример:

```env
BOT_TOKEN=123456789:telegram_bot_token
DATABASE_URL=sqlite+aiosqlite:///./data/recipes.db
UPLOAD_DIR=./uploads
MAX_UPLOAD_SIZE_MB=20
ALLOWED_TELEGRAM_USER_IDS=111111111,222222222
OWNER_TELEGRAM_USER_ID=111111111
DEFAULT_FAMILY_TITLE=Семейные рецепты
USE_LLM_PARSER=false
OPENAI_API_KEY=
OPENAI_MODEL=gpt-5.4-mini
OPENAI_BASE_URL=
```

Переменные:

- `BOT_TOKEN` - токен Telegram-бота от BotFather.
- `DATABASE_URL` - путь к SQLite-базе. Для Docker оставьте `sqlite+aiosqlite:///./data/recipes.db`.
- `UPLOAD_DIR` - директория загруженных изображений/PDF.
- `MAX_UPLOAD_SIZE_MB` - максимальный размер файла.
- `ALLOWED_TELEGRAM_USER_IDS` - список Telegram user ID через запятую.
- `OWNER_TELEGRAM_USER_ID` - Telegram ID владельца.
- `DEFAULT_FAMILY_TITLE` - название семейной базы.
- `USE_LLM_PARSER` - `true`, если нужно подключить LLM-парсер.
- `OPENAI_API_KEY` - ключ OpenAI или совместимого провайдера, если включен LLM.
- `OPENAI_MODEL` - модель для LLM-парсера.
- `OPENAI_BASE_URL` - опциональный base URL для совместимого API.

Права на `.env`:

```bash
chmod 600 .env
```

Создайте директории постоянных данных:

```bash
mkdir -p data uploads backups
```

## 8. Запуск через Docker Compose

Соберите образ, создайте схему через Alembic и только затем запустите контейнер:

```bash
set -euo pipefail
docker compose build
docker compose run --rm bot python -m alembic upgrade head
docker compose up -d
```

Проверьте статус:

```bash
docker compose ps
```

Посмотрите логи:

```bash
docker compose logs -f
```

Если запуск успешен, напишите боту в Telegram команду:

```text
/start
```

Проверьте два сценария:

- пользователь из `ALLOWED_TELEGRAM_USER_IDS` получает доступ;
- пользователь не из списка не получает доступ.

## 9. Управление сервисом

Остановить:

```bash
docker compose down
```

Запустить:

```bash
docker compose up -d
```

Перезапустить:

```bash
docker compose restart
```

Посмотреть последние логи:

```bash
docker compose logs --tail=200
```

Обновить код:

```bash
git pull
```

После `git pull` не запускайте контейнер сразу. Выполните verified backup и
Alembic-процедуру из `docs/vps-update.md`, затем запускайте `docker compose up -d`.

После обновления всегда проверяйте:

```bash
docker compose ps
docker compose logs --tail=100
```

## 10. Важное ограничение Telegram polling

С одним `BOT_TOKEN` должен работать только один экземпляр бота. Нельзя одновременно держать запущенными:

- локальный Python-процесс;
- локальный Docker-контейнер;
- VPS-контейнер;
- другой сервер с тем же токеном.

Иначе Telegram вернет конфликт polling-сессий.

В проекте также используется lock-файл:

```text
data/bot.lock
```

Если бот аварийно завершился и вы уверены, что процесс больше не работает, lock-файл можно удалить:

```bash
rm data/bot.lock
docker compose up -d
```

## 11. Резервное копирование

Критичные данные:

- `data/recipes.db` - SQLite-база;
- `uploads/` - исходные изображения и PDF;
- `.env` - настройки и секреты.

Проверенный online backup (команда использует SQLite Online Backup API, затем открывает копию read-only и запускает `integrity_check` и `foreign_key_check`):

```bash
set -euo pipefail
mkdir -p backups
docker compose run --rm bot python -m app.services.backup_service \
  data/recipes.db "backups/recipes_$(date +%Y-%m-%d_%H-%M).db"
tar -czf "backups/uploads_$(date +%Y-%m-%d_%H-%M).tar.gz" uploads
```

Не копируйте работающий `recipes.db` через `cp`: при WAL или активной транзакции такая копия не является доказанным restore-артефактом.

Cron backup каждый день в 03:00:

```bash
crontab -e
```

Добавьте строку, заменив путь на фактический путь проекта:

```cron
0 3 * * * cd /opt/foodbot/recipe_bot && mkdir -p backups && docker compose run --rm bot python -m app.services.backup_service data/recipes.db "backups/recipes_$(date +\%Y-\%m-\%d_\%H-\%M).db" && tar -czf "backups/uploads_$(date +\%Y-\%m-\%d_\%H-\%M).tar.gz" uploads && find backups -type f -mtime +30 -delete
```

Храните копии не только на этом же VPS. Минимум раз в несколько дней выгружайте `backups/` на локальный компьютер, S3-совместимое хранилище или другой сервер.

## 12. Восстановление из backup

Остановите бота:

```bash
docker compose down
```

Восстановите базу:

```bash
cp backups/recipes_BACKUP_NAME.db data/recipes.db
```

Восстановите uploads при необходимости:

```bash
rm -rf uploads
mkdir uploads
tar -xzf backups/uploads_BACKUP_NAME.tar.gz
```

Запустите:

```bash
docker compose up -d
docker compose logs --tail=100
```

## 13. Нативный запуск без Docker

Используйте этот вариант только если Docker недоступен.

Пакеты:

```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip git tesseract-ocr tesseract-ocr-rus poppler-utils
```

Установка зависимостей:

```bash
set -euo pipefail
cd /opt/foodbot/recipe_bot
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
mkdir -p data uploads backups
python -m alembic upgrade head
python -m app.main
```

Для постоянной работы создайте systemd unit:

```bash
sudo nano /etc/systemd/system/foodbot.service
```

```ini
[Unit]
Description=FoodBot Telegram bot
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=deploy
WorkingDirectory=/opt/foodbot/recipe_bot
EnvironmentFile=/opt/foodbot/recipe_bot/.env
ExecStart=/opt/foodbot/recipe_bot/.venv/bin/python -m app.main
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
```

Включить:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now foodbot
sudo systemctl status foodbot --no-pager
journalctl -u foodbot -f
```

## 14. Проверочный чеклист после развертывания

- `docker compose ps` показывает запущенный контейнер.
- В логах нет ошибок `TelegramConflictError`.
- В логах нет ошибок Tesseract/Poppler.
- Команда `/start` работает для владельца.
- Пользователь вне `ALLOWED_TELEGRAM_USER_IDS` не получает доступ.
- Фото рецепта распознается.
- PDF рецепта распознается.
- В `data/recipes.db` появляются данные.
- В `uploads/` сохраняются загруженные файлы.
- Backup создается и его можно скопировать с VPS.

## 15. Рекомендуемая структура на сервере

```text
/opt/foodbot/recipe_bot/
  .env
  Dockerfile
  docker-compose.yml
  requirements.txt
  app/
  data/
    recipes.db
    bot.lock
  uploads/
  backups/
```

## 16. Типовые проблемы

### TelegramConflictError

Причина: где-то уже запущен бот с тем же `BOT_TOKEN`.

Что сделать:

```bash
docker compose ps
docker compose logs --tail=100
```

Остановите лишние локальные процессы или контейнеры с тем же токеном.

### Ошибка доступа к базе или директориям

Проверьте, что директории существуют:

```bash
mkdir -p data uploads backups
ls -la data uploads backups
```

### OCR не распознает русский текст

В Docker-варианте русский пакет `tesseract-ocr-rus` уже ставится в образе. Пересоберите образ:

```bash
docker compose build --no-cache
docker compose up -d
```

### Бот не отвечает

Проверьте:

```bash
docker compose ps
docker compose logs --tail=200
```

Также убедитесь, что VPS имеет исходящий доступ в интернет и токен в `.env` актуален.
