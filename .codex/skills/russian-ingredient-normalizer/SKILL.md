---
name: russian-ingredient-normalizer
description: Use when working on Russian recipe ingredient normalization, OCR/LLM ingredient cleanup, shopping-list aggregation, Russian product declensions, plural/singular forms, measurement noise, or package/to-taste grouping in recipe applications.
metadata:
  short-description: Normalize Russian recipe ingredient names
---

# Russian Ingredient Normalizer

## Goal

Normalize Russian recipe ingredient names into stable shopping-list names. Treat each input as a food/product phrase, not as arbitrary Russian text. The output should be readable for a person buying groceries and stable enough for aggregation.

## Core Workflow

1. Lowercase text and replace `ё` with `е`.
2. Remove amounts, percentages, calories, measurement units, and OCR punctuation before name normalization.
3. Normalize known product phrases before applying generic suffix rules.
4. Use an explicit food lexicon for nouns that are often damaged by naive stemming.
5. Apply generic singular/plural/declension heuristics only when no phrase or noun rule matches.
6. Re-normalize stored `normalized_name` values when building shopping lists, because older database rows may contain names produced by previous rules.
7. Add regression tests for every malformed shopping-list item reported by a user.

## Target Form Rules

- Prefer natural grocery-list Russian, not dictionary-perfect morphology.
- Preserve meaningful descriptors when they affect what to buy: `дижонская горчица`, `греческий йогурт`, `красная фасоль`, `рисовая мука`.
- Drop preparation/state words when they do not affect purchase: `средняя`, `отварная`, `нарезанная`, `очищенная`.
- Preserve state words when they define the product: `маринованные огурцы`, `консервированная фасоль`, `копченая паприка`.
- Normalize ingredient order consistently. Use common grocery phrasing:
  - `рисовая мука` rather than `мука рисовая` unless the project already chose the opposite convention.
  - `дижонская горчица` rather than `горчица дижонская`.
  - `маринованные огурцы` rather than `огурец маринованный`.
- Do not strip final `а` from known food nouns or common food suffixes: `-ица`, `-шка`, `-ола`, `-ика`.

## Product Lexicon

Use explicit mappings before generic suffix rules:

| Input examples | Normalized name |
|---|---|
| `горчица`, `горчицы`, `горчиц` | `горчица` |
| `дижонская горчица`, `дижонской горчицы`, `дижонская горчиц` | `дижонская горчица` |
| `картошка`, `картошки`, `картошк`, `картофель`, `картофеля` | `картошка` |
| `руккола`, `рукколы`, `руккол` | `руккола` |
| `корица`, `корицы`, `кориц` | `корица` |
| `соль`, `соли` | `соль` |
| `сода`, `соды` | `сода` |
| `мука`, `муки`, `мук` | `мука` |
| `рисовая мука`, `рисовой муки`, `мука рисовая` | `рисовая мука` |
| `творог`, `творога`, `творог 5%` | `творог` |
| `сыр`, `сыра` | `сыр` |
| `яйцо`, `яйца`, `яиц` | `яйцо` |
| `молоко`, `молока` | `молоко` |
| `йогурт`, `йогурта`, `греческий йогурт`, `греческого йогурта` | `греческий йогурт` when descriptor exists, otherwise `йогурт` |
| `огурец`, `огурца`, `огурцы`, `огурцов` | `огурец` |
| `маринованные огурцы`, `маринованных огурцов`, `маринованные огурца` | `маринованные огурцы` |
| `помидор`, `помидоры`, `томаты`, `томатов` | `помидор` |
| `болгарский перец`, `болгарского перца`, `красный болгарский перец` | preserve color if present: `красный болгарский перец` |
| `фасоль`, `фасоли`, `красная консервированная фасоль` | preserve color/state if present |
| `лук`, `лука`, `красный лук`, `зеленый лук` | preserve color/type if present |
| `куриное филе`, `куриного филе`, `филе курицы` | `куриное филе` |
| `овсянка`, `овсяные хлопья`, `геркулес` | choose one project convention and keep it stable |
| `семечки`, `тыквенные семечки`, `тыквенных семечек` | `тыквенные семечки` when descriptor exists |
| `изюм`, `изюма`, `светлый изюм`, `светлого изюма` | `изюм` unless color is important for the family |
| `прованские травы`, `прованских трав`, `прованские трава` | `прованские травы` |
| `масло`, `растительное масло`, `оливковое масло`, `масло для жарки` | preserve oil type/use |

## Approximate Or Package Items

Use `упаковка (по необходимости)` for ingredients that are commonly bought as a package or used in tiny/approximate amounts. This applies even if OCR/LLM extracts a small gram amount.

Examples:

| Input examples | Shopping-list output |
|---|---|
| `соль по вкусу`, `щепотка соли`, `0.5 ч.л. соли` | `- соль: упаковка (по необходимости)` |
| `черный перец по вкусу`, `щепотка перца` | `- черный перец: упаковка (по необходимости)` |
| `корица 0.5 ч.л.` | `- корица: упаковка (по необходимости)` |
| `разрыхлитель 0.5 ч.л.` | `- разрыхлитель: упаковка (по необходимости)` |
| `сода 1/3 ч.л.` | `- сода: упаковка (по необходимости)` |
| `сахарозаменитель 1 г`, `подсластитель по вкусу` | `- сахарозаменитель: упаковка (по необходимости)` or `- подсластитель: упаковка (по необходимости)` |
| `прованские травы по вкусу` | `- прованские травы: упаковка (по необходимости)` |

## Aggregation Rules

- Sum compatible units only:
  - `г` + `кг` -> grams
  - `мл` + `л` -> milliliters
  - `шт` + `шт` -> pieces
- Do not sum incompatible units. Keep separate rows if the same ingredient appears as `г` and `шт`.
- Approximate/package items should appear once per normalized name.
- If both exact and approximate versions exist for the same product, prefer the exact amount only when it is meaningful for purchase. For spices and sweeteners, prefer package output.

## Generic Heuristics

Use heuristics after phrase and lexicon lookup:

- Convert common genitive forms to nominative: `сыра -> сыр`, `творога -> творог`, `молока -> молоко`.
- Convert common plurals to singular only for countable base products: `помидоры -> помидор`, `огурцы -> огурец`, `яйца -> яйцо`.
- Do not singularize protected plural product phrases: `маринованные огурцы`, `прованские травы`, `овсяные хлопья`.
- Avoid blind suffix stripping for final `а`. This caused bad outputs like `горчиц`, `картошк`, `руккол`.

## Validation Checklist

When changing normalization:

- Add unit tests for exact user examples.
- Add at least one test for already-stored bad `normalized_name` values being repaired during shopping-list generation.
- Verify no duplicate approximate rows appear, especially `соль`.
- Verify descriptors that matter for shopping are preserved.
- Run:

```powershell
python -m pytest
python -m compileall app
```
