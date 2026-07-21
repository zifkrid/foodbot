# Family Recipe Telegram Bot

Release verification and the supported Windows commands are documented in
[`docs/quality-gate.md`](docs/quality-gate.md).

## Security and runtime files

Keep runtime secrets and data outside version control. From this project directory,
copy `.env.example` to the untracked `.env` file (`recipe_bot/.env` relative to the
repository root) and supply deployment values through that file or the deployment
platform's secret store. SQLite data, uploads, backups, logs, Python
caches, and local worktrees are intentionally excluded from Git and Docker build
contexts.

SQLite runtime policy: every SQLAlchemy SQLite connection enables
`PRAGMA foreign_keys=ON` and uses a 5,000 ms `busy_timeout`. Write boundaries
map exhausted lock/conflict handling to a stable application error. Alembic
temporarily suspends FK enforcement only while rebuilding SQLite tables and
restores it before releasing the migration connection.

Rotation decision (2026-07-18): the repository owner must rotate the Telegram bot
token and OpenAI API credential before any production deployment. Status: pending.
The available checkout has no historical repository or remote to inspect, so past
VCS/archive exposure cannot be verified.

Telegram-бот для семейной базы рецептов. MVP принимает фото или PDF рецепта, распознает текст через OCR, показывает черновик перед сохранением, сохраняет подтвержденный рецепт в общей семейной базе SQLite и умеет собирать список закупок по плану меню.

## Возможности

- aiogram 3.x, SQLAlchemy 2.x, SQLite через aiosqlite.
- Семейный доступ: все Telegram ID из `ALLOWED_TELEGRAM_USER_IDS` автоматически попадают в одну семью.
- Все запросы к рецептам фильтруются по `family_id`.
- Рецепт хранит категорию, номер внутри категории и семьи, автора, OCR-текст и путь к исходному файлу.
- Поддерживаются `.jpg`, `.jpeg`, `.png`, `.pdf`.
- Можно отправить несколько фото рецепта одним Telegram-альбомом с одним хештегом в подписи.
- Многостраничный `.pdf` распознается постранично как один рецепт.
- Перед сохранением бот показывает черновик рецепта с кнопками сохранения, редактирования и отмены.
- Сохраненные рецепты можно редактировать командой `/edit категория номер`.
- Категории доступны через inline-кнопки.
- План меню вида `завтраки: 1, 2, 3, обеды: 3, 4, 7, ужины: 6, 3, 8`.
- Список закупок суммирует совместимые единицы: г/кг, мл/л, шт.

## Локальный запуск

1. Установите Python 3.11+, Tesseract OCR и Poppler.
2. Создайте окружение:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

3. Создайте `.env`:

```bash
cp .env.example .env
```

4. Заполните:

```env
BOT_TOKEN=telegram_bot_token
DATABASE_URL=sqlite+aiosqlite:///./data/recipes.db
UPLOAD_DIR=./uploads
MAX_UPLOAD_SIZE_MB=20
SOURCE_DELETE_RETENTION_DAYS=7
ALLOWED_TELEGRAM_USER_IDS=telegram_id_1,telegram_id_2
OWNER_TELEGRAM_USER_ID=telegram_id_1
DEFAULT_FAMILY_TITLE=Семейные рецепты
USE_LLM_PARSER=false
OPENAI_API_KEY=
OPENAI_MODEL=gpt-5.4-mini
OPENAI_BASE_URL=
```

5. Создайте директории и запустите:

```bash
set -euo pipefail
mkdir -p data uploads backups
python -m alembic upgrade head
python -m app.main
```

Тесты:

```bash
pytest
```

Docker:

```bash
set -euo pipefail
docker compose build
docker compose run --rm bot python -m alembic upgrade head
docker compose up -d
docker compose logs -f
```

## LLM-парсер

По умолчанию бот использует OCR и локальный rule-based parser. Для более точного извлечения названия, ингредиентов, количеств и шагов можно включить LLM-парсер через OpenAI API:

```env
USE_LLM_PARSER=true
OPENAI_API_KEY=sk-...
OPENAI_MODEL=gpt-5.4-mini
OPENAI_BASE_URL=
```

Схема ответа валидируется через Pydantic Structured Outputs. Если LLM временно недоступен или ключ не задан, бот не падает: он использует локальный parser и сообщает об этом при сохранении рецепта.

## Команды бота

После `/start` бот показывает постоянное меню с кнопками:

- `Рецепты` - открыть категории и список рецептов;
- `План меню` - выбрать режим планирования.

Команды также остаются доступны:

- `/start` - старт и проверка доступа.
- `/help` - справка.
- `/recipes` - категории и карточки рецептов.
- `/plan` - пример формата планирования.
- `/edit завтрак 3` - открыть карточку рецепта с кнопками редактирования.
- `/rename завтрак 3 Новое название` - быстро изменить название рецепта.
- `/delete` - подсказка по удалению.
- `/backup` - создать проверенную SQLite-копию (только владелец).

## Навигация по рецептам и плану

В карточке рецепта доступны inline-кнопки:

- `Назад к рецептам` - вернуться к списку текущей категории;
- `Категории` - открыть список категорий;
- `Добавить в план` - добавить рецепт в текущий выбор для списка закупок;
- `Редактировать` - выбрать редактирование названия, ингредиентов или шагов;
- `Удалить` - открыть подтверждение удаления.

В разделе `Рецепты` есть кнопки возврата:

- из списка рецептов - `Назад к категориям`;
- из списка категорий - `Назад в меню`.

В разделе `План меню` есть кнопки возврата:

- из выбора категорий - `Назад к выбору режима`;
- из списка рецептов категории - `Назад к категориям`;
- из текстового режима - `Назад к выбору режима`;
- из выбора режима - `Назад в меню`.

Удаление по кнопке всегда требует подтверждения: `Да, удалить` или `Отмена`.

В планировании кнопками бот показывает краткую сводку выбранных рецептов, например:

```text
Выбрано: Завтраки #1, #3; Ужины #2
```

Текстовый план теперь разбирается только после явного выбора режима `Ввести номера текстом` в `/plan`. Обычные сообщения с словами `завтрак`, `обед`, `ужин` больше не запускают парсер плана сами по себе.

## Черновик и редактирование

После загрузки файла бот выполняет OCR и парсинг, но не сохраняет рецепт сразу. Сначала он показывает черновик:

- название;
- категорию;
- ингредиенты;
- шаги приготовления.

Доступные действия:

- `Сохранить` - записать рецепт в базу;
- `Изменить название` - отправить новое название одним сообщением;
- `Изменить ингредиенты` - отправить ингредиенты списком, каждый с новой строки;
- `Изменить шаги` - отправить шаги списком, каждый с новой строки;
- `Отменить` - не сохранять рецепт.

Загруженные файлы сначала находятся в карантине и переходят в постоянное
хранилище только после успешной записи рецепта в базу. Отмена и ошибки ставят
файлы в очередь очистки. После удаления рецепта исходники сохраняются ещё
`SOURCE_DELETE_RETENTION_DAYS` дней (по умолчанию 7), затем становятся доступны
для контролируемой очистки; проверку можно выполнять в режиме dry-run.

Для редактирования уже сохраненного рецепта:

```bash
/edit завтрак 3
/edit обед 2
/edit ужин 5
/rename завтрак 3 Сырники с творогом
```

Все изменения ограничены текущей семейной базой через `family_id`.

## Контролируемая очистка исходных файлов

Команда очистки сама загружает полный снимок владельцев из всех активных
рецептов и незавершённых черновиков. Сначала всегда запускайте просмотр без
изменений:

```bash
python -m app.services.file_cleanup_service --dry-run --max-age-hours 24
```

После проверки предупреждений примените тот же план. Для удалённых рецептов
срок хранения отсчитывается от обнаружения удаления, а не от даты загрузки:

```bash
python -m app.services.file_cleanup_service --apply --max-age-hours 24 --retention-days 7
```

Режим `--apply` использует общий межпроцессный lifecycle-lock; не запускайте
очистку обходным скриптом с вручную собранным или частичным списком рецептов.

## Один запущенный экземпляр

Telegram polling допускает только один активный экземпляр бота на один `BOT_TOKEN`. Если одновременно запустить локальный Python-процесс, Docker-контейнер или VPS-инстанс с тем же токеном, Telegram вернет `TelegramConflictError`.

Для локального запуска приложение создает lock-файл `data/bot.lock`. Если бот завершился аварийно и больше не запущен, но lock-файл остался, удалите его вручную:

```bash
rm data/bot.lock
```

На Windows PowerShell:

```powershell
Remove-Item data\bot.lock
```

Перед запуском убедитесь, что нет другого процесса или контейнера с тем же токеном:

```bash
docker compose ps
```

Для production используйте один managed service/container instance.

## Развёртывание на VPS с нуля

1. Купите или подготовьте VPS с Ubuntu 22.04 или Ubuntu 24.04. Для MVP достаточно 1 CPU, 1 GB RAM и 10-20 GB SSD.

2. Подключитесь к серверу по SSH:

```bash
ssh root@SERVER_IP
```

3. Обновите систему:

```bash
apt update && apt upgrade -y
```

4. Установите базовые пакеты:

```bash
apt install -y git curl ufw
```

5. Установите Docker:

```bash
curl -fsSL https://get.docker.com | sh
```

6. Установите Docker Compose plugin, если он не установлен автоматически:

```bash
apt update
apt install -y docker-compose-plugin
docker compose version
```

7. Включите Docker при старте системы:

```bash
systemctl enable docker
systemctl start docker
```

8. Настройте firewall:

```bash
ufw allow OpenSSH
ufw allow 80
ufw allow 443
ufw enable
```

9. Склонируйте проект на сервер:

```bash
git clone REPOSITORY_URL recipe_bot
cd recipe_bot
```

10. Создайте `.env` на сервере:

```bash
cp .env.example .env
nano .env
```

11. Заполните переменные в `.env`:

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

12. Узнайте Telegram user ID через специальных Telegram-ботов или через временный лог в приложении при первом сообщении пользователя.

13. Создайте директории для данных:

```bash
mkdir -p data uploads backups
```

14. Соберите образ, примените Alembic-миграции и запустите приложение:

```bash
set -euo pipefail
docker compose build
docker compose run --rm bot python -m alembic upgrade head
docker compose up -d
```

15. Посмотрите логи:

```bash
docker compose logs -f
```

16. Остановите приложение:

```bash
docker compose down
```

17. Перезапустите приложение:

```bash
docker compose restart
```

18. Обновите приложение после изменений в коде:

```bash
git pull
```

Затем выполните verified backup и Alembic-процедуру из `docs/vps-update.md`;
не запускайте новый образ напрямую на непроверенной revision базы.

19. Проверьте, что бот работает: откройте Telegram, напишите боту `/start`, убедитесь, что доступ разрешен только пользователям из `.env`.

20. Сделайте backup базы данных SQLite:

```bash
set -euo pipefail
docker compose run --rm bot python -m app.services.backup_service \
  data/recipes.db backups/recipes_$(date +%Y-%m-%d_%H-%M).db
```

21. Восстановите backup:

```bash
docker compose down
cp backups/recipes_BACKUP_NAME.db data/recipes.db
docker compose up -d
```

22. Настройте автоматический backup через cron:

```bash
crontab -e
```

Добавьте строку:

```cron
0 3 * * * cd /root/recipe_bot && mkdir -p backups && docker compose run --rm bot python -m app.services.backup_service data/recipes.db backups/recipes_$(date +\%Y-\%m-\%d_\%H-\%M).db && find backups -name 'recipes_*.db' -type f -mtime +14 -delete
```

Так cron будет ежедневно создавать и проверять online backup `recipes.db`, хранить последние 14 дней и удалять старые backup-файлы. Для полной защиты также копируйте папку `uploads`.

23. Проверьте состояние контейнера:

```bash
docker compose ps
```

24. Перезапустите сервер:

```bash
reboot
```

25. После перезагрузки убедитесь, что бот снова поднялся:

```bash
docker compose ps
docker compose logs -f
```

## Production-рекомендации

1. Для MVP можно использовать SQLite.
2. Для долгосрочного использования лучше предусмотреть миграцию на PostgreSQL.
3. Не храните `.env` в git.
4. Не публикуйте `BOT_TOKEN`.
5. Регулярно делайте backup базы данных и папки `uploads`.
6. Ограничьте доступ к серверу по SSH-ключу.
7. Отключите вход root по паролю после первичной настройки.
8. Используйте fail2ban для защиты SSH.
9. При необходимости добавьте nginx и HTTPS, если позже появится web-интерфейс.
