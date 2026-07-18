# FoodBot: приоритизированный backlog

Размеры: S — до нескольких дней, M — примерно неделя, L — несколько недель, XL — отдельный этап. Это относительная оценка для текущего небольшого codebase, а не календарное обязательство.

## P0 — критические для безопасной стабилизации

### P0-1. Изолировать secrets и data artifacts

- **Описание:** проверить real VCS/remote exposure; ротировать tokens при любом выходе snapshot из trusted boundary; добавить `.gitignore` и secret/data scan; вынести production `.env`, DB, uploads/backups/logs из checkout.
- **Обоснование:** populated `.env` и персональные артефакты находятся рядом с кодом; Git history отсутствует.
- **Компоненты:** root config, deployment, CI.
- **Зависимости:** доступ operator к BotFather/OpenAI/VCS/VPS.
- **Сложность:** S/M.
- **Готово, когда:** secret scan чист; новые credentials не лежат в checkout; old credentials revoked при необходимости; data paths документированы и ACL ограничены.
- **Порядок:** 1.

### P0-2. Исправить amount/product normalization и duplicate plan

- **Описание:** устранить first-number/percentage bug, blind `-а`, descriptor loss; ordered-dedup recipe selection.
- **Обоснование:** воспроизведены неверные amount/names и удвоение списка — прямой дефект core value.
- **Компоненты:** `ingredient_normalizer.py`, `text.py`, `shopping_list_service.py`, `recipe_service.py`, tests.
- **Зависимости:** согласовать natural target forms.
- **Сложность:** M.
- **Готово, когда:** regressions для всех воспроизведённых примеров red→green; старые stored bad names корректируются при build; duplicates не меняют total.
- **Порядок:** 2.

### P0-3. Сделать draft save идентифицированным и идемпотентным

- **Описание:** draft UUID/status/owner, stale callback rejection, atomic save, protection от double-click.
- **Обоснование:** старое сообщение может сохранить новый state; повторный callback может создать дубль/ошибку.
- **Компоненты:** upload handler/keyboards/FSM, новая draft storage abstraction, DB migration при durable варианте.
- **Зависимости:** P0-4 migration authority; решение Memory/DB для draft.
- **Сложность:** M/L.
- **Готово, когда:** stale callback ничего не сохраняет; double-save создаёт один Recipe; UI сообщает состояние; integration concurrency tests проходят.
- **Порядок:** 3.

### P0-4. Установить authoritative schema baseline и безопасный backup

- **Описание:** backup через SQLite API + integrity/restore drill; сравнить working schema с models/migration; создать Alembic baseline/index/FK migration; отказаться от `create_all` как upgrade path.
- **Обоснование:** рабочая DB unversioned; `alembic check` падает; `cp` живой DB небезопасен.
- **Компоненты:** DB bootstrap, Alembic, backup command/docs, deployment.
- **Зависимости:** tested backup до stamp/migration.
- **Сложность:** L.
- **Готово, когда:** current DB backup восстановлен в temp и integrity ok; `alembic current=head`; fresh/upgrade tests проходят; schema comparison чист; polling не стартует на outdated schema.
- **Порядок:** 4.

## P1 — важные проблемы стабильности

### P1-1. Безопасный upload/OCR execution boundary

- **Описание:** MIME/post-size/page/pixel/char limits, page streaming, process worker/semaphore/timeout.
- **Обоснование:** sync unbounded OCR блокирует event loop и может исчерпать RAM.
- **Компоненты:** file storage, OCR service, upload handler, config, Docker.
- **Зависимости:** error model P1-2.
- **Сложность:** L.
- **Готово, когда:** heartbeat/concurrency tests; oversized/corrupt input даёт controlled response; limits configurable; worker termination проверен.
- **Порядок:** 5.

### P1-2. Общая error boundary, rollback и cleanup

- **Описание:** typed operational errors, correlation ID, structured redacted logs, stable user errors, rollback/finally cleanup.
- **Обоснование:** background/download/OCR/DB failures оставляют status/FSM/files.
- **Компоненты:** all handlers, services, logging config.
- **Зависимости:** P1-1 file/job lifecycle.
- **Сложность:** M/L.
- **Готово, когда:** fault-injection matrix проходит; пользователю не показывается raw exception; orphan cleanup и retry policy доказаны tests.
- **Порядок:** 6.

### P1-3. Transaction-safe numbering/provisioning и SQLite policy

- **Описание:** FK ON, atomic numbering/upsert, bounded busy retry, explicit transaction boundaries.
- **Обоснование:** select-then-insert race; DB сама не проверяет FK.
- **Компоненты:** engine, repositories, RecipeService/AuthMiddleware.
- **Зависимости:** P0-4 migrations.
- **Сложность:** M.
- **Готово, когда:** concurrent create tests стабильно проходят; orphan insert отклоняется; lock errors mapped; no silent duplicate.
- **Порядок:** 7.

### P1-4. Интеграционные тесты critical journeys

- **Описание:** async SQLite fixture, auth/family isolation, upload/draft/save/edit/delete/plan, migration, ProcessLock.
- **Обоснование:** coverage 37%; critical modules 0%.
- **Компоненты:** `tests/`, test config/fixtures.
- **Зависимости:** интерфейсы P0/P1 stabilizations.
- **Сложность:** L.
- **Готово, когда:** deterministic unit/integration split; named scenario matrix зелёная; no real secrets/network.
- **Порядок:** 8, но regressions добавляются вместе с каждым предыдущим item.

### P1-5. Reproducible dependencies и CI

- **Описание:** lock+hashes, Ruff/Mypy config, pytest/coverage, Alembic check, secret scan, pip/image audit, Docker build.
- **Обоснование:** local success не воспроизводим, CI отсутствует.
- **Компоненты:** dependency files, `pyproject.toml`, CI workflows.
- **Зависимости:** доступ к целевой VCS/CI.
- **Сложность:** M.
- **Готово, когда:** clean checkout pipeline воспроизводит build/tests; artifacts/SBOM доступны; configured type baseline не ухудшается.
- **Порядок:** 9.

### P1-6. Container/production hardening и health

- **Описание:** non-root, no-new-privileges, cap drop, resource limits, read-only rootfs, writable mounts/tmpfs, process/functional health, alerts.
- **Обоснование:** native parsers root + writable DB/backups; Docker runtime не проверен.
- **Компоненты:** Dockerfile/Compose, deployment docs/monitoring.
- **Зависимости:** P1-1 resource policy, P1-5 CI image build.
- **Сложность:** M.
- **Готово, когда:** container image policy проходит; bot writes only approved mounts; health distinguishes start/ready/failure; rollback documented and tested.
- **Порядок:** 10.

### P1-7. File retention и orphan janitor

- **Описание:** quarantine→permanent lifecycle, cleanup cancel/error/delete, retention, backup consistency.
- **Обоснование:** files бесконечно накапливаются и переживают delete.
- **Компоненты:** FileStorage, upload/delete, DB relation/job.
- **Зависимости:** P1-2 error boundary, P0-4 backup.
- **Сложность:** M.
- **Готово, когда:** orphan scan/report, zero leaks in lifecycle tests, documented retention.
- **Порядок:** 11.

### P1-8. Исправить ProcessLock

- **Описание:** OS lock или PID+liveness+ownership, no age-only deletion.
- **Обоснование:** live process lock становится stale через 24 h.
- **Компоненты:** `process_lock.py`, startup, tests/docs.
- **Зависимости:** platform choice.
- **Сложность:** S/M.
- **Готово, когда:** multi-process tests на supported OS; old owner не удаляет new lock; duplicate instance получает ясную ошибку.
- **Порядок:** 12.

## P2 — качество и сопровождаемость

### P2-1. Telegram renderer limits и pagination

- **Описание:** chunk recipe/draft/list; paginate categories/recipes; callback validation.
- **Обоснование:** подтверждён card >4096.
- **Компоненты:** renderer/service/keyboards/handlers.
- **Зависимости:** draft IDs.
- **Сложность:** M.
- **Готово, когда:** boundary tests 4096; large DB navigation usable.
- **Порядок:** 13.

### P2-2. Durable/TTL plan state и clear-after-finish

- **Описание:** убрать module dict из handlers; TTL, explicit clear/archive; durable active plan позже.
- **Обоснование:** stale/lost state и cross-handler coupling.
- **Компоненты:** planning/recipes, plan state service/storage.
- **Зависимости:** решение weekly plan P3.
- **Сложность:** M.
- **Готово, когда:** restart/expiry/finish semantics tests.
- **Порядок:** 14.

### P2-3. Batch repository queries и category seed

- **Описание:** query recipes by IDs/category-number set; category seed migration/startup once.
- **Обоснование:** N+1 plan and repeated ensure-default queries.
- **Компоненты:** repositories/RecipeService.
- **Зависимости:** P0-4.
- **Сложность:** S/M.
- **Готово, когда:** query-count tests; warnings/result unchanged.
- **Порядок:** 15.

### P2-4. LLM adapter и contract policy

- **Описание:** injected client, lifecycle close, deadlines/retry budget/input limit, fallback metric, recorded contract tests.
- **Обоснование:** SDK behavior implicit and unobservable.
- **Компоненты:** LLM parser/config/telemetry/tests.
- **Зависимости:** logging/metrics P1-2.
- **Сложность:** M.
- **Готово, когда:** success/timeout/invalid/fallback contract suite; no raw content in logs.
- **Порядок:** 16.

### P2-5. Targeted architecture cleanup

- **Описание:** public use-case methods вместо repository exposure; plan state service; renderer; единая category vocabulary.
- **Обоснование:** layer mixing и duplicate maps.
- **Компоненты:** edit/recipes/planning, RecipeService.
- **Зависимости:** выполнять только внутри P0/P1/P2 behavior changes.
- **Сложность:** M.
- **Готово, когда:** behavior unchanged, interfaces typed, no cross-handler mutable import.
- **Порядок:** 17.

### P2-6. Актуализировать документацию

- **Описание:** убрать устаревшие P0/P1 current behavior, согласовать backup/migrations/Git assumptions, добавить troubleshooting/security/privacy.
- **Обоснование:** docs и code расходятся.
- **Компоненты:** README, `docs/ux-priorities`, deployment/update, runbook.
- **Зависимости:** финальные operational decisions.
- **Сложность:** S/M.
- **Готово, когда:** commands проверены в CI/staging; facts/recommendations разделены; no unsafe `cp`.
- **Порядок:** 18.

## P3 — продуктовые гипотезы

### P3-1. Confidence-aware import

- **Компоненты:** parser schemas/draft renderer/analytics.
- **Зависимости:** P0-2, P1-2.
- **Сложность:** M.
- **Готово, когда:** warnings explainable; edit rate/false warning metric.
- **Порядок:** 19.

### P3-2. Search + pagination

- **Компоненты:** repository/search handler/keyboards/indexes.
- **Зависимости:** P0-4, P2-1.
- **Сложность:** M.
- **Готово, когда:** title/ingredient queries return top 10, family-scoped, Russian regression suite.
- **Порядок:** 20.

### P3-3. Persisted weekly menu

- **Компоненты:** Plan/PlanItem migration, service, Telegram UX.
- **Зависимости:** P0/P1 platform baseline, P2-2.
- **Сложность:** L.
- **Готово, когда:** active family plan survives restart; days/slots/edit/archive/list tested.
- **Порядок:** 21.

### P3-4. Interactive shopping checklist/manual items

- **Компоненты:** ShoppingSession/Item, renderer/callback.
- **Зависимости:** P3-3, accurate normalization.
- **Сложность:** M/L.
- **Готово, когда:** persisted toggle/manual item/concurrent update/archive.
- **Порядок:** 22.

### P3-5. Operator health/verified backup

- **Компоненты:** owner role, metrics, backup service, alerting.
- **Зависимости:** P0-4, P1-2, P1-6.
- **Сложность:** M.
- **Готово, когда:** owner-only redacted status; last verified restore; failure alert.
- **Порядок:** 23.

## Рекомендуемая цепочка

```mermaid
flowchart LR
    A["Secrets/data"] --> B["Normalization"]
    B --> C["Draft idempotency"]
    C --> D["Backup + Alembic baseline"]
    D --> E["OCR/error/concurrency"]
    E --> F["Integration CI + production hardening"]
    F --> G["Renderer/state/query quality"]
    G --> H["Search"]
    H --> I["Weekly plan"]
    I --> J["Shopping checklist"]
```

