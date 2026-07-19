# Graph Report - FoodBot  (2026-07-19)

## Corpus Check
- Corpus is ~30,744 words - fits in a single context window. You may not need a graph.

## Summary
- 375 nodes · 807 edges · 26 communities (22 shown, 4 thin omitted)
- Extraction: 77% EXTRACTED · 23% INFERRED · 0% AMBIGUOUS · INFERRED: 184 edges (avg confidence: 0.73)
- Token cost: 0 input · 0 output

## Community Hubs (Navigation)
- Recipe Domain Service
- Configuration and Authorization
- Planning and Recipe Navigation
- Upload and Draft Workflow
- Ingredient Parsing Normalization
- Shopping List Aggregation
- Recipe Editing Workflow
- Configuration and Authorization
- Configuration and Authorization
- Recipe Capture Architecture
- Product Planning Loop
- Security and OCR Safety
- Product Expansion Roadmap
- Draft Quality UX
- Stabilization Backlog
- VPS Backup Updates
- Container Runtime
- Schema Migration Authority
- Product Readiness
- Testing Coverage

## God Nodes (most connected - your core abstractions)
1. `RecipeService` - 65 edges
2. `Recipe` - 18 edges
3. `ParsedRecipe` - 16 edges
4. `IngredientNormalizer` - 16 edges
5. `RecipeParser` - 16 edges
6. `_process_upload_messages()` - 13 edges
7. `Category` - 13 edges
8. `CategoryRepository` - 13 edges
9. `RecipeRepository` - 12 edges
10. `ParsedIngredient` - 12 edges

## Surprising Connections (you probably didn't know these)
- `Stable Shopping-List Names` --conceptually_related_to--> `Shopping-List Aggregation Pipeline`  [INFERRED]
  .codex/skills/russian-ingredient-normalizer/SKILL.md → recipe_bot/docs/audit/foodbot-architecture.md
- `Tracked Secret Pattern Scan` --conceptually_related_to--> `Secret and Data Exposure Risk`  [INFERRED]
  .github/workflows/security-hygiene.yml → recipe_bot/docs/audit/foodbot-security-review.md
- `delete_recipe()` --calls--> `RecipeService`  [INFERRED]
  recipe_bot/app/bot/handlers/delete.py → recipe_bot/app/services/recipe_service.py
- `confirm_delete_recipe()` --calls--> `RecipeService`  [INFERRED]
  recipe_bot/app/bot/handlers/delete.py → recipe_bot/app/services/recipe_service.py
- `delete_recipe_confirmed()` --calls--> `RecipeService`  [INFERRED]
  recipe_bot/app/bot/handlers/delete.py → recipe_bot/app/services/recipe_service.py

## Import Cycles
- None detected.

## Hyperedges (group relationships)
- **Recipe Capture to Purchase Flow** — recipe_bot_readme_recipe_capture_review_flow, recipe_bot_docs_audit_foodbot_architecture_upload_ocr_parse_pipeline, recipe_bot_docs_audit_foodbot_architecture_shopping_list_pipeline, recipe_bot_docs_audit_foodbot_product_analysis_recipe_plan_purchase_loop [INFERRED 0.95]
- **Safe Production Baseline** — recipe_bot_docs_audit_foodbot_code_review_safe_ocr_execution_boundary, recipe_bot_docs_audit_foodbot_security_review_secret_and_data_exposure, recipe_bot_docs_audit_foodbot_security_review_ocr_resource_exhaustion, recipe_bot_docs_audit_foodbot_testing_report_coverage_gap_37_percent, recipe_bot_docs_vps_deployment_backup_restore_operations [INFERRED 0.95]
- **Reliable Weekly Household Cycle** — recipe_bot_docs_audit_foodbot_ideas_reliable_family_cycle, recipe_bot_docs_ux_priorities_p1_add_recipe_to_plan, recipe_bot_docs_ux_priorities_p3_interactive_shopping_checklist, recipe_bot_docs_ux_priorities_p4_weekly_menu [INFERRED 0.85]

## Communities (26 total, 4 thin omitted)

### Community 0 - "Recipe Domain Service"
Cohesion: 0.07
Nodes (22): datetime, DeclarativeBase, Base, Category, Family, Ingredient, IngredientAlias, IngredientGroup (+14 more)

### Community 1 - "Configuration and Authorization"
Cohesion: 0.06
Nodes (28): aiogram, aiogram.fsm.storage.memory, asyncio, atexit, BaseSettings, collections.abc, functools, os (+20 more)

### Community 2 - "Planning and Recipe Navigation"
Cohesion: 0.09
Nodes (42): aiogram.filters, aiogram.fsm.context, InlineKeyboardMarkup, cancel_delete_recipe(), confirm_delete_recipe(), delete_recipe(), delete_recipe_confirmed(), CallbackQuery (+34 more)

### Community 3 - "Upload and Draft Workflow"
Cohesion: 0.10
Nodes (38): aiogram.fsm.state, aiogram.types, back_to_main_menu(), backup_command(), help_command(), CallbackQuery, Message, start() (+30 more)

### Community 4 - "Ingredient Parsing Normalization"
Cohesion: 0.11
Nodes (24): pydantic, re, ParsedIngredient, ParsedRecipe, BaseModel, IngredientNormalizer, LLMIngredient, LLMRecipe (+16 more)

### Community 5 - "Shopping List Aggregation"
Cohesion: 0.12
Nodes (24): dataclasses, math, BaseModel, ShoppingList, ShoppingListItem, parse_plan_text(), ShoppingListService, convert_to_base() (+16 more)

### Community 6 - "Recipe Editing Workflow"
Cohesion: 0.18
Nodes (28): pytest, edit_recipe_command(), edit_recipe_text_command(), _finish_edit(), _open_recipe_for_edit(), parse_edit_command_text(), parse_rename_command_text(), CallbackQuery (+20 more)

### Community 7 - "Configuration and Authorization"
Cohesion: 0.25
Nodes (3): alembic, logging.config, sqlalchemy

### Community 8 - "Configuration and Authorization"
Cohesion: 0.32
Nodes (5): Any, async_sessionmaker, AuthMiddleware, Message, TelegramObject

### Community 9 - "Recipe Capture Architecture"
Cohesion: 0.29
Nodes (7): Russian Ingredient Normalizer, Stable Shopping-List Names, FoodBot Actual Architecture, Shopping-List Aggregation Pipeline, Upload OCR and Parse Pipeline, Family Recipe Telegram Bot, Recipe Capture and Review Flow

### Community 10 - "Product Planning Loop"
Cohesion: 0.29
Nodes (7): FoodBot Product Analysis, Recipe to Plan to Purchase Loop, Shopping-List Trust Risk, Add Recipe to Plan from Recipe Card, P1 Daily Usage Flow, Interactive Shopping Checklist, P3 Shopping List Improvements

### Community 11 - "Security and OCR Safety"
Cohesion: 0.33
Nodes (6): Tracked Secret Pattern Scan, Security Hygiene Workflow, Safe OCR Execution Boundary, FoodBot Security Review, OCR and PDF Resource Exhaustion, Secret and Data Exposure Risk

### Community 12 - "Product Expansion Roadmap"
Cohesion: 0.33
Nodes (6): FoodBot Development Ideas, Reliable Family Cycle, Recipe Search by Title and Ingredients, P2 Scaling the Recipe Database, P4 Product Expansion, Weekly Menu

### Community 13 - "Draft Quality UX"
Cohesion: 0.50
Nodes (4): Draft Identity and Idempotency Risk, FoodBot Code Review, P0 Critical UX and Data Quality, OCR Draft Confirmation Before Saving

### Community 14 - "Stabilization Backlog"
Cohesion: 0.50
Nodes (4): FoodBot Prioritized Backlog, P0 Safe Stabilization, Family MVP Stabilization, FoodBot Stabilization and Next Product Stage

### Community 15 - "VPS Backup Updates"
Cohesion: 0.50
Nodes (4): VPS Backup and Restore Operations, FoodBot VPS Deployment Guide, FoodBot VPS Update Guide, Pre-Update Backup

## Knowledge Gaps
- **22 isolated node(s):** `Russian Ingredient Normalizer`, `Security Hygiene Workflow`, `Family Recipe Telegram Bot`, `Bot Container Service`, `Persistent Runtime Volumes` (+17 more)
  These have ≤1 connection - possible missing edges or undocumented components.
- **4 thin communities (<3 nodes) omitted from report** — run `graphify query` to explore isolated nodes.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `RecipeService` connect `Recipe Domain Service` to `Planning and Recipe Navigation`, `Upload and Draft Workflow`, `Ingredient Parsing Normalization`, `Recipe Editing Workflow`?**
  _High betweenness centrality (0.275) - this node is a cross-community bridge._
- **Why does `_process_upload_messages()` connect `Upload and Draft Workflow` to `Recipe Domain Service`, `Configuration and Authorization`, `Planning and Recipe Navigation`, `Ingredient Parsing Normalization`?**
  _High betweenness centrality (0.044) - this node is a cross-community bridge._
- **Why does `ShoppingListService` connect `Shopping List Aggregation` to `Planning and Recipe Navigation`?**
  _High betweenness centrality (0.041) - this node is a cross-community bridge._
- **Are the 41 inferred relationships involving `RecipeService` (e.g. with `cancel_delete_recipe()` and `confirm_delete_recipe()`) actually correct?**
  _`RecipeService` has 41 INFERRED edges - model-reasoned connections that need verification._
- **Are the 5 inferred relationships involving `Recipe` (e.g. with `CategoryRepository` and `FamilyRepository`) actually correct?**
  _`Recipe` has 5 INFERRED edges - model-reasoned connections that need verification._
- **Are the 5 inferred relationships involving `ParsedRecipe` (e.g. with `LLMIngredient` and `LLMRecipe`) actually correct?**
  _`ParsedRecipe` has 5 INFERRED edges - model-reasoned connections that need verification._
- **Are the 13 inferred relationships involving `IngredientNormalizer` (e.g. with `ParsedIngredient` and `LLMIngredient`) actually correct?**
  _`IngredientNormalizer` has 13 INFERRED edges - model-reasoned connections that need verification._