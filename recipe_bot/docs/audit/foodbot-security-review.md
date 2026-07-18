# FoodBot: security review

## Вердикт

**Не готов к безопасному production-развёртыванию.**

Прямой SQL/command/path traversal exploit в реализации не найден. Основные риски практичнее: populated secrets и персональные артефакты находятся в snapshot рядом с кодом; нет гарантии, что они никогда не попадут в архив/VCS; untrusted image/PDF обрабатывается без достаточных resource limits; OCR/LLM exceptions не имеют безопасной централизованной границы; container hardening и security CI отсутствуют.

## 1. Подтверждённые находки

### HIGH — заполненный `.env` и чувствительные данные в дереве проекта

**Доказательство:** `.env:1-11` содержит непустые `BOT_TOKEN`, `OPENAI_API_KEY` и другие значения (значения не приводятся). `.gitignore` отсутствует. В snapshot также находятся `data/recipes.db`, 8 application backup DB, 21 upload и 2 log. `.env.example` прямо предупреждает только примером, а README рекомендует не хранить `.env` в Git: [`README.md:358`](../../README.md#L358).

**Риск:** случайная публикация токенов, Telegram ID/full name, OCR text, recipe images/PDF и historical DB через архив, sync, VCS или support bundle.

**Что уже защищает:** `.dockerignore` исключает `.env`, DB, backups и uploads из Docker build context: [`.dockerignore:4`](../../.dockerignore#L4).

**Рекомендация:** немедленно проверить историю реального VCS/remote вне этого snapshot; если файлы когда-либо покидали доверенное окружение — отозвать Telegram/OpenAI credentials; добавить `.gitignore`, pre-commit/CI secret scan и хранить production secrets вне checkout. DB/uploads/backups вынести в отдельный data root с минимальными ACL.

### HIGH — resource exhaustion через OCR/PDF

**Доказательство:** file policy доверяет расширению и optional `file_size`; после download фактический размер/MIME не проверяется: [`app/services/file_storage.py:20`](../../app/services/file_storage.py#L20). PDF полностью конвертируется `convert_from_path(path)` без page/DPI/time/memory limit: [`app/services/ocr_service.py:17`](../../app/services/ocr_service.py#L17). OCR выполняется в event loop: [`app/bot/handlers/upload.py:94`](../../app/bot/handlers/upload.py#L94).

**Риск:** разрешённый или скомпрометированный пользователь может остановить ответы бота большим/сложным PDF или decompression bomb. Allowlist уменьшает exposure, но не устраняет accidental DoS.

**Рекомендация:** magic/MIME validation; post-download size check; PDF page count/pixel/DPI limits; Pillow limits; per-job timeout; OCR в worker thread/process; bounded concurrency; очистка partial files.

### HIGH — отсутствие общей безопасной обработки ошибок

**Доказательство:** upload ловит только `UnsupportedFileTypeError` и `ValueError`: [`app/bot/handlers/upload.py:120`](../../app/bot/handlers/upload.py#L120). Ошибки Telegram download, Pillow, Poppler, Tesseract, SQLAlchemy, disk full и status editing не преобразуются в безопасный user response и structured log. LLM exception конкатенируется в текст, видимый пользователю: [`app/bot/handlers/upload.py:101`](../../app/bot/handlers/upload.py#L101).

**Риск:** отказ сценария без recovery, internal details в UI, orphan uploads, неопределённый FSM и отсутствие incident evidence.

**Рекомендация:** request correlation ID; safe exception mapping; rollback/cleanup; structured server-side traceback без secrets/content; пользователю — стабильный код ошибки; отдельные policies для transient/permanent failures.

### MEDIUM — персональные данные и source files не имеют retention policy

**Доказательство:** хранятся `telegram_user_id`, `full_name`, полный `ocr_text` и `source_file_path`: [`app/db/models.py:22`](../../app/db/models.py#L22), [`app/db/models.py:46`](../../app/db/models.py#L46). Delete удаляет Recipe, но не source upload: [`app/bot/handlers/delete.py:44`](../../app/bot/handlers/delete.py#L44). Cancel draft также только очищает FSM: [`app/bot/handlers/upload.py:157`](../../app/bot/handlers/upload.py#L157).

**Риск:** накопление данных дольше пользовательского ожидания; backup размножает удалённые/старые данные.

**Рекомендация:** явно определить purpose/retention; транзакционный outbox/cleanup job; безопасное удаление orphan files; backup retention и off-site encryption; документировать передачу OCR content в OpenAI при включении LLM.

### MEDIUM — авторизация только allowlist, owner role не существует

**Доказательство:** `owner_telegram_user_id` только читается config: [`app/config.py:17`](../../app/config.py#L17). Все разрешённые ID получают одинаковый `family_id` и могут edit/delete.

**Риск:** компрометация любого allowlisted account даёт полный write/delete доступ ко всей семейной базе.

**Рекомендация:** либо удалить вводящую в заблуждение owner setting и явно принять равноправную модель, либо использовать роли для destructive/admin операций. Для delete можно потребовать owner или short-lived confirmation context.

### MEDIUM — SQLite foreign keys не включены

**Доказательство:** engine создаётся без connect hook для `PRAGMA foreign_keys=ON`: [`app/db/database.py:6`](../../app/db/database.py#L6). Read-only check показал default `PRAGMA foreign_keys=0`. ORM cascade покрывает текущие загруженные relationships, но DB не гарантирует ссылочную целостность сама.

**Риск:** ошибочный/raw write, migration или изменённый code path может создать orphan rows; current `foreign_key_check` равен 0, то есть дефект пока не материализовался.

**Рекомендация:** включать pragma на каждом connection, проверить cascade semantics и добавить integration test.

### MEDIUM — dependency supply-chain не воспроизводим

**Доказательство:** только широкие диапазоны в [`requirements.txt`](../../requirements.txt), lock/hash отсутствует. Контрольная установка получила конкретные версии только на дату аудита.

**Аудит:** `pip-audit` сообщил 6 advisory для bootstrap `pip 25.0.1`; application packages в этом разрешившемся окружении не были перечислены как уязвимые. Docker/base OS packages не сканировались, deployment versions неизвестны.

**Рекомендация:** lock с hashes; Dependabot/Renovate или аналог; CI `pip-audit`/OSV; image scan и SBOM; план регулярного controlled update.

### MEDIUM — container hardening отсутствует

**Доказательство:** [`Dockerfile`](../../Dockerfile) не создаёт non-root user; Compose не задаёт `read_only`, `cap_drop`, `security_opt`, tmpfs, resource limits или healthcheck: [`docker-compose.yml`](../../docker-compose.yml).

**Риск:** больший blast radius при exploit OCR/parser dependency или ошибке приложения; отсутствие автоматического различения alive/ready.

**Рекомендация:** non-root UID/GID, ownership volumes, drop capabilities, no-new-privileges, read-only rootfs с writable mounts/tmpfs, CPU/memory/PID limits, process/functional health.

## 2. Проверка классов уязвимостей

| Область | Результат | Обоснование |
|---|---|---|
| Secrets | Риск подтверждён | populated `.env` рядом с кодом; history неизвестна |
| Token storage | Частично | env лучше hardcode, но checkout-local secret store и rotation process отсутствуют |
| Authorization | Частично | allowlist + family filter есть; roles/owner нет |
| Input validation | Недостаточно | extension/metadata size; нет content/resource limits |
| SQL injection | Не найдено | SQLAlchemy expressions; raw user SQL отсутствует |
| Command injection | Не найдено | user input не конкатенируется в shell command |
| Path traversal | Не найдено | destination — UUID + allowlisted suffix |
| SSRF | Не найдено в user flow | Telegram/OpenAI endpoints контролируются Bot SDK/admin env, не пользователем |
| Unsafe deserialization | Не найдено | Pydantic model validation; pickle/yaml object loading нет |
| PII leakage | Риск | Telegram identity, OCR text, files/backups; retention/consent отсутствуют |
| Sensitive logging | Частично | content явно не логируется, но raw LLM exception показывается пользователю |
| Known dependency vulns | Не доказаны для deployment | temp resolution audit; lock/image scan отсутствуют |
| Excess container rights | Подтверждено | root/default capabilities |
| Open ports | Хорошо | Compose ports отсутствуют; polling требует только egress |
| Production config | Недостаточно | secrets, health, observability, schema/rollback gates |

## 3. Защитные свойства текущей реализации

- Allowlist применяется как к messages, так и callback queries: [`app/main.py:18`](../../app/main.py#L18).
- Recipe repository всегда требует `family_id` для list/get: [`app/db/repositories.py:86`](../../app/db/repositories.py#L86).
- Callback edit/delete сначала получает family-scoped Recipe.
- SQL строится ORM.
- Имя upload не зависит от original filename.
- Максимальный размер конфигурируется.
- LLM output проходит Pydantic Structured Output и повторную local normalization.
- Docker не публикует network ports.
- `.dockerignore` защищает image context.
- Рабочая DB: `integrity_check=ok`, `foreign_key_check=0`.

## 4. Secret scan: что проверено

- Exact populated env values искались во всех читаемых text files, кроме `.env`; совпадения были только у несекретных config values (`DATABASE_URL`, `UPLOAD_DIR`, default title, model).
- Generic patterns Telegram token, OpenAI-style key, private-key header и credential URL в остальных text files не найдены.
- Значения `.env` нигде в отчёте не приводятся.
- Из-за отсутствия `.git` нельзя проверить историю, remote, deleted blobs, branches и commits.

## 5. Приоритет remediation

1. Изолировать/проверить/при необходимости ротировать secrets; добавить ignore + scan.
2. Ввести upload/OCR resource policy и вынести blocking work.
3. Добавить safe error boundary, structured logging и cleanup.
4. Сделать migration/DB constraints authoritative.
5. Добавить auth/role decision и destructive-operation tests.
6. Зафиксировать dependencies и сканировать image.
7. Harden container и добавить operational health/alerts.

