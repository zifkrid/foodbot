# FoodBot: идеи развития

## 1. Дивергентный этап

На этом этапе идеи намеренно не оцениваются.

1. Confidence-aware import: подсвечивать сомнительные amounts/units/sections до сохранения.
2. Учиться на исправлениях семьи: предлагать aliases и rules из повторяющихся edit.
3. Поиск по названию, ингредиенту и русским словоформам.
4. Похожие/дублирующиеся рецепты при импорте.
5. Сохранённое недельное меню по дням и приёмам пищи.
6. Масштабирование ингредиентов по числу порций.
7. Интерактивный shopping checklist с отметками «куплено».
8. Ручные товары и pantry items поверх recipe-derived list.
9. Группировка shopping list по отделам магазина.
10. Персональные исключения, аллергены, предпочтения и blacklist продуктов.
11. AI-предложение меню из доступных рецептов с ограничениями бюджета/времени.
12. Импорт рецепта по URL, forwarded message или voice note.
13. Экспорт рецепта/плана/list в shareable text/PDF.
14. Family roles: owner/editor/viewer и audit trail изменений.
15. Operator dashboard/Telegram admin commands: health, queue, backups, parser fallback.
16. Privacy-safe аналитика funnel и качества OCR/normalization.
17. Семейная подписка: расширенные AI imports, больше storage, совместные планы.
18. B2B-режим для нутрициолога/кулинара: несколько клиентских каталогов и branded plans.

## 2. Три направления

### A. Надёжный семейный цикл — рекомендуется

Стабилизировать capture, затем связать search → weekly plan → interactive shopping list. Это максимизирует ежедневную пользу существующей архитектуры и не требует нового канала.

**Плюсы:** высокая близость к текущему продукту; понятные метрики; малый product risk.  
**Минусы:** монетизация не мгновенная; требует исправить data quality.

### B. AI-first culinary assistant

Сделать главной ценностью автоматический импорт/генерацию меню, персонализацию и conversational recommendations.

**Плюсы:** заметная дифференциация; потенциально высокая perceived value.  
**Минусы:** стоимость, privacy, prompt/quality risk; текущая база и observability ещё не готовы.

### C. Multi-tenant/B2B platform

Развить Family model в tenant platform для специалистов и клиентов.

**Плюсы:** более ясная платёжеспособность; reuse recipe/plan core.  
**Минусы:** роли, tenancy, compliance, billing, support и web/admin резко увеличивают scope; преждевременно для текущего MVP.

Рекомендация: направление A до доказанной weekly retention. AI использовать как enhancer качества, а не отдельный продукт. B2B рассматривать только после стабильной tenancy/auth model.

## 3. Конвергентная группировка

- **Capture и data quality:** 1, 2, 4, 12.
- **Discovery и planning:** 3, 5, 6, 10, 11.
- **Shopping execution:** 7, 8, 9.
- **Sharing/governance:** 13, 14.
- **Operations/analytics:** 15, 16.
- **Business expansion:** 17, 18.

## 4. Конвергентная оценка

Шкала value/fit/MVP: высокая, средняя, низкая. Complexity: S/M/L/XL.

| # | Идея | Ценность | Сложность | Fit | MVP | Главный риск |
|---:|---|---|---|---|---|---|
| 1 | Confidence-aware import | Высокая | M | Высокий | Высокий | ложные предупреждения |
| 2 | Learning from corrections | Высокая | L | Средний | Средний | плохое правило из малого sample |
| 3 | Search | Высокая | M | Высокий | Высокий | русские формы/ranking |
| 4 | Duplicate detection | Средняя | M | Высокий | Средний | false merge |
| 5 | Weekly menu | Очень высокая | L | Высокий | Высокий | сложный state/UX |
| 6 | Portion scaling | Высокая | M | Высокий | Высокий | unit/amount quality |
| 7 | Shopping checklist | Очень высокая | M | Высокий | Высокий | concurrent state |
| 8 | Manual/pantry items | Высокая | M | Высокий | Высокий | смешение generated/manual |
| 9 | Store departments | Средняя | M | Высокий | Средний | taxonomy maintenance |
| 10 | Preferences/allergens | Высокая | L | Средний | Средний | medical expectations/privacy |
| 11 | AI menu suggestion | Высокая | L | Средний | Средний | hallucination/cost |
| 12 | URL/message/voice import | Средняя | L | Средний | Низкий | source variability/copyright |
| 13 | Export/share | Средняя | S/M | Высокий | Высокий | privacy/sharing scope |
| 14 | Roles/audit trail | Средняя сейчас | L | Средний | Низкий | усложнение family UX |
| 15 | Operator health/admin | Высокая для эксплуатации | M | Высокий | Высокий | утечка admin details |
| 16 | Privacy-safe analytics | Высокая для решений | M | Средний | Высокий | PII/event overcollection |
| 17 | Family subscription | Средняя до PMF | L | Средний | Низкий | willingness to pay |
| 18 | B2B mode | Потенциально высокая | XL | Низкий сейчас | Низкий | multi-tenancy/compliance |

## 5. Пять наиболее перспективных идей

### 5.1. Confidence-aware import и quality gate

- **Целевой пользователь:** человек, который оцифровывает рецепт.
- **Проблема:** OCR/parser тихо создаёт неверные amounts, units или ingredient names.
- **Ценность:** исправлять только сомнительные места до попадания ошибки в shopping list.
- **Минимальный MVP:** deterministic warnings: amount без unit, percentage-before-amount, пустые sections, слишком длинные lines, неизвестная unit, возможная instruction among ingredients.
- **Изменения:** parser возвращает `issues`; draft renderer показывает warnings; save требует явного подтверждения high-risk issues; correction events без content logging.
- **Сложность:** M.
- **Главный риск:** warning fatigue.
- **Критерий успеха:** меньше post-save ingredient edits и shopping-list corrections при неухудшившейся save conversion.

### 5.2. Поиск по названию и ингредиентам

- **Целевой пользователь:** семья с десятками/сотнями рецептов.
- **Проблема:** категория/номер не запоминаются.
- **Ценность:** найти блюдо по тому, что хочется приготовить или есть дома.
- **Минимальный MVP:** `/search <text>` + кнопка; casefolded match по title/name/normalized_name; максимум 10 результатов с pagination.
- **Изменения:** batch repository query, search handler/keyboards, indexes/FTS decision, tests русских форм.
- **Сложность:** M.
- **Главный риск:** плохой ranking и morphological mismatch.
- **Критерий успеха:** доля search sessions с открытой карточкой; median time-to-recipe.

### 5.3. Сохранённое недельное меню

- **Целевой пользователь:** человек, планирующий питание семьи.
- **Проблема:** текущий выбор — ephemeral set без дней/приёмов и истории.
- **Ценность:** один раз составить неделю, вернуться после restart и получить актуальный список.
- **Минимальный MVP:** один active plan на family, 7 дней × meal slots, add/remove recipes, clear/archive, build shopping list.
- **Изменения:** Plan/PlanItem schema + migration; service/repository; FSM navigation; idempotency/concurrency.
- **Сложность:** L.
- **Главный риск:** Telegram UX станет громоздким.
- **Критерий успеха:** доля семей, завершивших plan и создавших list; weekly repeat.

### 5.4. Интерактивный shopping checklist + ручные товары

- **Целевой пользователь:** покупатель в магазине.
- **Проблема:** plain text нельзя отметить, дополнить и синхронизировать.
- **Ценность:** FoodBot становится финальным инструментом покупки, а не промежуточным генератором.
- **Минимальный MVP:** сохранённый list snapshot; toggle bought; add/remove manual item; progress; archive.
- **Изменения:** ShoppingListSession/Item schema; renderer/pagination; callback idempotency; family/user ownership decision.
- **Сложность:** M/L.
- **Главный риск:** callback/message limits и concurrent toggles.
- **Критерий успеха:** checklist completion и число manual items; повторное использование.

### 5.5. Operator health, backup verification и alerts

- **Целевой пользователь:** владелец/operator.
- **Проблема:** сейчас он узнаёт о duplicate polling, OCR outage, full disk или плохом backup постфактум.
- **Ценность:** семейная база восстанавливаема и бот предсказуемо работает.
- **Минимальный MVP:** safe `/admin_status` только owner; DB integrity/size, disk headroom, last successful backup/restore-check, parser fallback count, process uptime; alert по failure thresholds.
- **Изменения:** реальная owner role, metrics/logging, backup service, health state, redaction.
- **Сложность:** M.
- **Главный риск:** admin output сам раскрывает sensitive operational details.
- **Критерий успеха:** backup restore drill проходит; incidents обнаруживаются до user report.

## 6. Порядок продуктового развития

1. Исправить data quality, draft identity и production baseline.
2. Добавить search и измерение funnel.
3. Спроектировать persisted weekly plan.
4. Поверх plan добавить persisted shopping checklist/manual items.
5. После retention evidence — personalization/AI suggestions.
6. Монетизацию/B2B обсуждать после доказанной ценности и tenancy design.

