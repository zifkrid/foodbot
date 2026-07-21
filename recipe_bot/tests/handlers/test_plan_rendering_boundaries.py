import ast
import asyncio
from contextlib import AbstractAsyncContextManager
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from app.bot import keyboards
from app.bot.handlers import edit, planning, recipes
from app.services.plan_state_service import plan_state_service


class SessionContext(AbstractAsyncContextManager[object]):
    async def __aenter__(self) -> object:
        return object()

    async def __aexit__(self, *args: object) -> None:
        return None


class TelegramMessage:
    def __init__(self) -> None:
        self.edits: list[tuple[str, Any]] = []
        self.answers: list[tuple[str, Any]] = []

    async def edit_text(self, text: str, reply_markup: Any = None) -> None:
        self.edits.append((text, reply_markup))

    async def answer(self, text: str, reply_markup: Any = None) -> None:
        self.answers.append((text, reply_markup))


def test_navigation_callback_payloads_remain_compatible() -> None:
    card = keyboards.recipe_card_keyboard(17, 5)
    callbacks = [button.callback_data for row in card.inline_keyboard for button in row]
    assert callbacks == [
        "category:5",
        "recipes:categories",
        "plan:add:17",
        "edit:menu:17",
        "delete:confirm:17",
    ]
    plan = keyboards.plan_category_keyboard([SimpleNamespace(id=5, title="Завтраки")])
    assert [button.callback_data for row in plan.inline_keyboard for button in row] == [
        "plan:category:5",
        "plan:finish",
        "plan:clear",
        "plan:menu",
    ]


@pytest.mark.asyncio
async def test_long_recipe_card_edits_first_page_and_sends_remaining_pages_in_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recipe = SimpleNamespace(
        id=17,
        category_id=5,
        category=SimpleNamespace(title="Завтраки"),
        number_in_category=3,
        title="Очень длинный рецепт",
        ingredients=[SimpleNamespace(raw_text="я" * 9000)],
        steps=[SimpleNamespace(text="Смешать")],
    )

    class Service:
        def __init__(self, _session: object) -> None:
            pass

        async def get_recipe(self, _family_id: int, _recipe_id: int) -> object:
            return recipe

    message = TelegramMessage()
    call = SimpleNamespace(data="recipe:17:5", message=message, answer=AsyncMock())
    monkeypatch.setattr(recipes, "session_maker", lambda: SessionContext())
    monkeypatch.setattr(recipes, "RecipeService", Service)

    await recipes.show_recipe(call, family_id=9)

    emitted = [*message.edits, *message.answers]
    assert len(emitted) > 1
    assert all(len(text) <= 4096 for text, _markup in emitted)
    assert message.edits[0][1] is not None
    assert all(markup is None for _text, markup in message.answers)
    assert [text for text, _markup in emitted] == sorted(
        [text for text, _markup in emitted],
        key=lambda text: int(text.split("/", 1)[0].rsplit(" ", 1)[1]),
    )


@pytest.mark.asyncio
async def test_finished_plan_pages_are_bounded_and_success_clears_only_its_snapshot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_id = 808
    plan_state_service.clear(user_id)
    plan_state_service.add(user_id, 17)

    class Service:
        def __init__(self, _session: object) -> None:
            pass

        async def recipes_by_ids(self, _family_id: int, _recipe_ids: set[int]) -> list[object]:
            return [object()]

    class Shopping:
        def build(self, _recipes: list[object]) -> object:
            return SimpleNamespace(to_text=lambda: "Список закупок:\n" + "товар\n" * 1800)

    message = TelegramMessage()
    call = SimpleNamespace(
        from_user=SimpleNamespace(id=user_id),
        message=message,
        answer=AsyncMock(),
    )
    monkeypatch.setattr(planning, "session_maker", lambda: SessionContext())
    monkeypatch.setattr(planning, "RecipeService", Service)
    monkeypatch.setattr(planning, "ShoppingListService", Shopping)

    await planning.plan_finish(call, family_id=9)

    emitted = [*message.edits, *message.answers]
    assert len(emitted) > 1
    assert all(len(text) <= 4096 for text, _markup in emitted)
    assert plan_state_service.selection(user_id) == frozenset()


@pytest.mark.asyncio
async def test_toggle_validates_recipe_before_atomic_state_mutation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_id = 909
    plan_state_service.clear(user_id)
    observed_during_lookup: list[frozenset[int]] = []
    recipe = SimpleNamespace(id=17, category_id=5, number_in_category=1, title="Test")

    class Service:
        def __init__(self, _session: object) -> None:
            pass

        async def get_recipe(self, _family_id: int, _recipe_id: int) -> object:
            observed_during_lookup.append(plan_state_service.selection(user_id))
            return recipe

        async def list_recipes(self, _family_id: int, _category_id: int) -> list[object]:
            return [recipe]

        async def recipes_by_ids(self, _family_id: int, _recipe_ids: set[int]) -> list[object]:
            return []

    message = TelegramMessage()
    call = SimpleNamespace(
        data="plan:toggle:17",
        from_user=SimpleNamespace(id=user_id),
        message=message,
        answer=AsyncMock(),
    )
    monkeypatch.setattr(planning, "session_maker", lambda: SessionContext())
    monkeypatch.setattr(planning, "RecipeService", Service)

    await planning.plan_toggle_recipe(call, family_id=9)

    assert observed_during_lookup == [frozenset()]
    assert plan_state_service.selection(user_id) == frozenset({17})


@pytest.mark.asyncio
async def test_plan_finish_does_not_clear_selection_recreated_while_suspended(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_id = 1001
    plan_state_service.clear(user_id)
    plan_state_service.add(user_id, 17)
    lookup_started = asyncio.Event()
    release_lookup = asyncio.Event()

    class Service:
        def __init__(self, _session: object) -> None:
            pass

        async def recipes_by_ids(self, _family_id: int, _recipe_ids: set[int]) -> list[object]:
            lookup_started.set()
            await release_lookup.wait()
            return [object()]

    class Shopping:
        def build(self, _recipes: list[object]) -> object:
            return SimpleNamespace(to_text=lambda: "Список закупок:\n- тест")

    message = TelegramMessage()
    call = SimpleNamespace(
        from_user=SimpleNamespace(id=user_id),
        message=message,
        answer=AsyncMock(),
    )
    monkeypatch.setattr(planning, "session_maker", lambda: SessionContext())
    monkeypatch.setattr(planning, "RecipeService", Service)
    monkeypatch.setattr(planning, "ShoppingListService", Shopping)

    finishing = asyncio.create_task(planning.plan_finish(call, family_id=9))
    await lookup_started.wait()
    plan_state_service.clear(user_id)
    plan_state_service.add(user_id, 99)
    release_lookup.set()
    await finishing

    assert plan_state_service.selection(user_id) == frozenset({99})
    plan_state_service.clear(user_id)


@pytest.mark.asyncio
async def test_plan_buttons_uses_batched_category_boundary(monkeypatch: pytest.MonkeyPatch) -> None:
    categories: list[object] = [SimpleNamespace(id=5, title="Завтраки")]

    class Service:
        def __init__(self, _session: object) -> None:
            pass

        async def plan_categories(self, _family_id: int) -> tuple[list[object], list[str]]:
            return categories, ["Завтраки: пока нет рецептов"]

    message = TelegramMessage()
    call = SimpleNamespace(
        from_user=SimpleNamespace(id=1111),
        message=message,
    )
    monkeypatch.setattr(planning, "session_maker", lambda: SessionContext())
    monkeypatch.setattr(planning, "RecipeService", Service)
    monkeypatch.setattr(planning, "selected_plan_summary", AsyncMock(return_value="Выбрано: пока ничего"))

    await planning.plan_buttons_mode(call, family_id=9)

    assert message.edits[0][0] == (
        "Выберите категорию, затем отметьте рецепты.\n"
        "Выбрано: пока ничего\n\n"
        "Пустые категории:\n- Завтраки: пока нет рецептов"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["edit", "rename"])
async def test_invalid_category_preserves_exact_edit_output(
    operation: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    message = TelegramMessage()
    state = SimpleNamespace(clear=AsyncMock())
    monkeypatch.setattr(edit, "session_maker", lambda: SessionContext())

    if operation == "edit":
        await edit._open_recipe_for_edit(message, state, 9, "перекус", 1)  # type: ignore[arg-type]
    else:
        await edit._rename_recipe(message, state, 9, "перекус", 1, "Новое")  # type: ignore[arg-type]

    assert message.answers == [
        ("Категория должна быть: завтрак, обед или ужин.", None)
    ]


def test_handlers_use_service_boundaries_without_repository_or_mutable_state_reachthrough() -> None:
    handlers = Path(__file__).resolve().parents[2] / "app" / "bot" / "handlers"
    for name in ("recipes.py", "planning.py", "edit.py", "delete.py"):
        source = (handlers / name).read_text(encoding="utf-8")
        reached_attributes = {
            node.attr for node in ast.walk(ast.parse(source)) if isinstance(node, ast.Attribute)
        }
        assert "recipes" not in reached_attributes
        assert "categories" not in reached_attributes
    recipes_source = (handlers / "recipes.py").read_text(encoding="utf-8")
    planning_source = (handlers / "planning.py").read_text(encoding="utf-8")
    assert "from app.bot.handlers.planning import" not in recipes_source
    assert "PLAN_SELECTIONS" not in recipes_source
    assert "PLAN_SELECTIONS" not in planning_source
