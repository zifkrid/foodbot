# Обновление FoodBot на VPS

Документ описывает порядок обновления бота на VPS после изменения кода, добавления нового функционала, зависимостей или переменных окружения.

Основной production-вариант для проекта - Docker Compose. Нативный systemd-запуск описан отдельно в конце.

## 1. Общий принцип

Обновление должно проходить в таком порядке:

1. Проверить текущее состояние бота.
2. Сделать backup базы и загруженных файлов.
3. Получить новый код.
4. Проверить изменения в `.env.example`, `requirements.txt`, `Dockerfile`, `docker-compose.yml`.
5. Обновить `.env`, если появились новые переменные.
6. Пересобрать и перезапустить контейнер.
7. Проверить логи и ключевые сценарии в Telegram.
8. При проблемах выполнить rollback.

Важно: с одним `BOT_TOKEN` должен работать только один экземпляр бота. Перед проверкой новой версии не запускайте одновременно локальный бот и VPS-бот с тем же токеном.

## 2. Перед обновлением

Перейдите в директорию проекта на VPS:

```bash
cd /opt/foodbot/recipe_bot
```

Проверьте текущий контейнер:

```bash
docker compose ps
docker compose logs --tail=100
```

Проверьте текущую версию кода:

```bash
git status
git log --oneline -5
```

Если `git status` показывает локальные изменения на VPS, не обновляйтесь вслепую. Сначала выясните, что это за изменения:

```bash
git diff
```

На production-сервере обычно не должно быть ручных правок кода. Исключение - `.env`, локальные данные, логи и backup-файлы.

## 3. Backup перед обновлением

Создайте директорию backup, если ее нет:

```bash
mkdir -p backups
```

Сделайте backup SQLite-базы:

```bash
set -euo pipefail
backup="backups/recipes_before_update_$(date +%Y-%m-%d_%H-%M).db"
sqlite3 data/recipes.db ".backup '$backup'"
test "$(sqlite3 -readonly "$backup" "PRAGMA integrity_check;")" = "ok"
test -z "$(sqlite3 -readonly "$backup" "PRAGMA foreign_key_check;")"
```

Это bootstrap-процедура для обновления со старой версии, в образе которой еще может не быть `backup_service`. Обе read-only проверки обязаны завершиться с кодом `0`. Если `sqlite3` не установлен, сначала выполните `sudo apt update && sudo apt install -y sqlite3`. Не используйте `cp` для копирования работающей SQLite-базы.

Сделайте backup загруженных файлов:

```bash
tar -czf "backups/uploads_before_update_$(date +%Y-%m-%d_%H-%M).tar.gz" uploads
```

Сохраните текущий `.env`:

```bash
cp .env "backups/env_before_update_$(date +%Y-%m-%d_%H-%M)"
```

Для важных обновлений дополнительно скопируйте backup с VPS на локальную машину или во внешнее хранилище.

## 4. Получение новой версии

Если приложение развернуто из Git:

```bash
git fetch --all
git pull
```

Посмотрите, что изменилось в последнем обновлении:

```bash
git log --oneline -5
git diff HEAD@{1}..HEAD --name-only
```

Особенно важны файлы:

```text
.env.example
requirements.txt
Dockerfile
docker-compose.yml
app/db/
app/config.py
```

Если изменился `Dockerfile` или `requirements.txt`, контейнер обязательно нужно пересобрать.

## 5. Обновление `.env`

Сравните пример окружения с текущим `.env`:

```bash
diff -u .env.example .env
```

`diff` покажет также отличия в секретах, поэтому не отправляйте его вывод в публичные чаты и issue.

Если в `.env.example` появились новые переменные, добавьте их в `.env` вручную:

```bash
nano .env
```

Текущие основные переменные проекта:

```env
BOT_TOKEN=telegram_bot_token
DATABASE_URL=sqlite+aiosqlite:///./data/recipes.db
UPLOAD_DIR=./uploads
MAX_UPLOAD_SIZE_MB=20
ALLOWED_TELEGRAM_USER_IDS=telegram_id_1,telegram_id_2
OWNER_TELEGRAM_USER_ID=telegram_id_1
DEFAULT_FAMILY_TITLE=Семейные рецепты
USE_LLM_PARSER=false
OPENAI_API_KEY=
OPENAI_MODEL=gpt-5.4-mini
OPENAI_BASE_URL=
```

После редактирования проверьте права:

```bash
chmod 600 .env
```

## 6. Обновление через Docker Compose

После verified backup из раздела 3 стандартная последовательность обновления:

```bash
set -euo pipefail
docker compose build
docker compose run --rm bot python -m alembic upgrade head
docker compose up -d
```

Для unversioned-базы сначала обязателен операторский stamp gate из раздела 9.

Эта команда:

- пересоберет образ, если изменился код или зависимости;
- пересоздаст контейнер;
- сохранит данные в `data`, `uploads`, `backups`, потому что они смонтированы как volumes из локальных директорий;
- применит `restart: unless-stopped`.

Проверьте статус:

```bash
docker compose ps
```

Проверьте логи:

```bash
docker compose logs --tail=200
```

Если нужно смотреть логи в реальном времени:

```bash
docker compose logs -f
```

## 7. Проверка после обновления

В Telegram проверьте:

- `/start`;
- доступ владельца и разрешенных пользователей;
- список рецептов;
- открытие карточки рецепта;
- загрузку изображения;
- загрузку PDF, если обновление затрагивало OCR;
- редактирование рецепта, если обновление затрагивало editing flow;
- план меню и список покупок, если обновление затрагивало планирование;
- LLM-парсер, если включен `USE_LLM_PARSER=true`.

На сервере проверьте:

```bash
docker compose ps
docker compose logs --tail=200
ls -la data uploads backups
```

В логах не должно быть:

- `TelegramConflictError`;
- ошибок чтения `.env`;
- ошибок доступа к `data/recipes.db`;
- ошибок Tesseract/Poppler;
- бесконечного restart loop.

## 8. Если добавлены новые зависимости

Если изменился `requirements.txt`, достаточно пересобрать Docker-образ:

```bash
docker compose build --no-cache
docker compose up -d
```

`--no-cache` полезен, если есть подозрение, что Docker использует старый слой с Python-зависимостями.

Если изменился `Dockerfile`, также используйте:

```bash
docker compose build --no-cache
docker compose up -d
```

## 9. Если изменена структура базы данных

Приложение не использует `Base.metadata.create_all` как production-upgrade. Перед polling оно только проверяет Alembic revision и отказывается запускаться на unversioned или устаревшей базе.

Если релиз содержит Alembic-миграции, порядок должен быть таким:

```bash
set -euo pipefail
docker compose down
docker compose build
docker compose run --rm bot python -m app.services.backup_service \
  data/recipes.db "backups/recipes_before_migration_$(date +%Y-%m-%d_%H-%M).db"
docker compose run --rm bot python -m alembic upgrade head
docker compose up -d
```

Для существующей unversioned-базы stamp разрешен только через операторский gate:

```bash
set -euo pipefail
docker compose down
docker compose build
docker compose run --rm bot python -m app.services.backup_service \
  data/recipes.db "backups/recipes_before_baseline_$(date +%Y-%m-%d_%H-%M).db"
docker compose run --rm bot python -c \
  "from app.config import settings; from app.db.database import assert_schema_matches_models; assert_schema_matches_models(settings.database_url)"
docker compose run --rm bot python -m alembic stamp 0001_initial
docker compose run --rm bot python -m alembic upgrade head
docker compose run --rm bot python -m alembic current
docker compose run --rm bot python -m alembic check
docker compose up -d
```

Не выполняйте `stamp`, если verified backup или точное сравнение схемы завершилось ошибкой. `stamp` не изменяет структуру и не исправляет несовместимую базу.

После миграции:

```bash
docker compose logs --tail=200
```

Если миграций нет, но код меняет модель данных, сначала проверьте release notes или описание изменения. Для production-данных нельзя полагаться на ручное изменение SQLite без backup.

## 10. Rollback к предыдущей версии

Если после обновления бот не работает, сначала сохраните логи:

```bash
docker compose logs --tail=300 > backups/failed_update_logs_$(date +%Y-%m-%d_%H-%M).log
```

Посмотрите историю Git:

```bash
git log --oneline -10
```

Откатитесь на предыдущий commit:

```bash
git checkout PREVIOUS_COMMIT_HASH
docker compose up -d --build
```

Проверьте:

```bash
docker compose ps
docker compose logs --tail=200
```

Если обновление успело изменить базу и старая версия с ней не работает, восстановите backup.

Остановите контейнер:

```bash
set -euo pipefail
docker compose down
```

Восстановите базу:

```bash
cp backups/recipes_before_update_BACKUP_NAME.db data/recipes.db
```

При необходимости восстановите uploads:

```bash
rm -rf uploads
mkdir uploads
tar -xzf backups/uploads_before_update_BACKUP_NAME.tar.gz
```

Запустите:

```bash
docker compose up -d
docker compose logs --tail=200
```

Когда причина проблемы исправлена, вернитесь на рабочую ветку:

```bash
git checkout main
```

И обновляйтесь повторно только после проверки исправления.

## 11. Обновление при ручной доставке файлов без Git

Если код доставляется архивом:

1. Остановите контейнер.
2. Сделайте backup `data`, `uploads`, `.env`.
3. Замените только файлы приложения.
4. Не удаляйте `data`, `uploads`, `backups`, `.env`.
5. Пересоберите контейнер.

Команды:

```bash
set -euo pipefail
docker compose down
backup="backups/recipes_before_update_$(date +%Y-%m-%d_%H-%M).db"
sqlite3 data/recipes.db ".backup '$backup'"
test "$(sqlite3 -readonly "$backup" "PRAGMA integrity_check;")" = "ok"
test -z "$(sqlite3 -readonly "$backup" "PRAGMA foreign_key_check;")"
cp .env "backups/env_before_update_$(date +%Y-%m-%d_%H-%M)"
docker compose build
docker compose run --rm bot python -m alembic upgrade head
docker compose up -d
docker compose logs --tail=200
```

## 12. Нативный systemd-запуск без Docker

Если бот запущен через systemd и `.venv`:

```bash
set -euo pipefail
cd /opt/foodbot/recipe_bot
sudo systemctl stop foodbot
backup="backups/recipes_before_update_$(date +%Y-%m-%d_%H-%M).db"
sqlite3 data/recipes.db ".backup '$backup'"
test "$(sqlite3 -readonly "$backup" "PRAGMA integrity_check;")" = "ok"
test -z "$(sqlite3 -readonly "$backup" "PRAGMA foreign_key_check;")"
git pull
source .venv/bin/activate
pip install -r requirements.txt
python -m alembic upgrade head
sudo systemctl start foodbot
sudo systemctl status foodbot --no-pager
journalctl -u foodbot -n 200 --no-pager
```

Если изменились системные OCR/PDF-зависимости, установите их отдельно:

```bash
sudo apt update
sudo apt install -y tesseract-ocr tesseract-ocr-rus poppler-utils
```

## 13. Минимальный быстрый сценарий

Для небольшого обновления без миграций:

```bash
set -euo pipefail
cd /opt/foodbot/recipe_bot
docker compose ps
backup="backups/recipes_before_update_$(date +%Y-%m-%d_%H-%M).db"
sqlite3 data/recipes.db ".backup '$backup'"
test "$(sqlite3 -readonly "$backup" "PRAGMA integrity_check;")" = "ok"
test -z "$(sqlite3 -readonly "$backup" "PRAGMA foreign_key_check;")"
git pull
diff -u .env.example .env
docker compose build
docker compose run --rm bot python -m alembic upgrade head
docker compose up -d
docker compose logs --tail=200
```

После этого проверьте `/start` и один основной пользовательский сценарий в Telegram.

## 14. Чеклист релиза

- Backup базы создан.
- Backup `uploads` создан для крупных релизов.
- `.env.example` сравнен с `.env`.
- Новые переменные окружения добавлены.
- Контейнер пересобран.
- Контейнер не перезапускается циклически.
- В логах нет ошибок.
- Бот отвечает на `/start`.
- Новый функционал проверен вручную.
- Старые ключевые сценарии не сломаны.
- Есть понятный commit/hash для rollback.
