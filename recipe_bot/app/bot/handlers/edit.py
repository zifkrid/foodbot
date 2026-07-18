from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from app.bot.keyboards import recipe_card_keyboard, recipe_edit_keyboard
from app.bot.states import EditStates
from app.db.database import session_maker
from app.services.recipe_service import CATEGORY_WORDS, RecipeService

router = Router()

EDIT_FIELD_LABELS = {
    "title": "название",
    "ingredients": "ингредиенты",
    "steps": "шаги",
}


def parse_edit_command_text(text: str) -> tuple[str, int]:
    parts = text.split(maxsplit=2)
    if parts and parts[0].lower() in {"/edit", "edit"}:
        parts = parts[1:]
    if len(parts) != 2:
        raise ValueError("Для редактирования напишите: /edit категория номер, например /edit завтрак 3")
    category_word = parts[0].lower()
    try:
        number = int(parts[1])
    except ValueError as exc:
        raise ValueError("Номер рецепта должен быть числом.") from exc
    return category_word, number


def parse_rename_command_text(text: str) -> tuple[str, int, str]:
    parts = text.split(maxsplit=3)
    if parts and parts[0].lower() in {"/rename", "rename"}:
        parts = parts[1:]
    if len(parts) != 3:
        raise ValueError("Для переименования напишите: /rename категория номер Новое название")
    category_word = parts[0].lower()
    try:
        number = int(parts[1])
    except ValueError as exc:
        raise ValueError("Номер рецепта должен быть числом.") from exc
    value = parts[2].strip()
    if not value:
        raise ValueError("Новое название не должно быть пустым.")
    return category_word, number, value


@router.message(Command("edit"))
async def edit_recipe_command(message: Message, state: FSMContext, family_id: int) -> None:
    try:
        category_word, number = parse_edit_command_text(message.text or "")
    except ValueError as exc:
        await message.answer(str(exc))
        return
    await _open_recipe_for_edit(message, state, family_id, category_word, number)


@router.message(F.text.regexp(r"(?i)^edit\s+"))
async def edit_recipe_text_command(message: Message, state: FSMContext, family_id: int) -> None:
    try:
        category_word, number = parse_edit_command_text(message.text or "")
    except ValueError as exc:
        await message.answer(str(exc))
        return
    await _open_recipe_for_edit(message, state, family_id, category_word, number)


@router.message(Command("rename"))
async def rename_recipe_command(message: Message, state: FSMContext, family_id: int) -> None:
    try:
        category_word, number, title = parse_rename_command_text(message.text or "")
    except ValueError as exc:
        await message.answer(str(exc))
        return
    await _rename_recipe(message, state, family_id, category_word, number, title)


@router.message(F.text.regexp(r"(?i)^rename\s+"))
async def rename_recipe_text_command(message: Message, state: FSMContext, family_id: int) -> None:
    try:
        category_word, number, title = parse_rename_command_text(message.text or "")
    except ValueError as exc:
        await message.answer(str(exc))
        return
    await _rename_recipe(message, state, family_id, category_word, number, title)


async def _recipe_by_category_number(family_id: int, category_word: str, number: int):
    slug = CATEGORY_WORDS.get(category_word)
    if slug is None:
        raise ValueError("Категория должна быть: завтрак, обед или ужин.")

    async with session_maker() as session:
        service = RecipeService(session)
        category = await service.categories.by_slug(slug)
        recipe = None if category is None else await service.recipes.by_category_number(family_id, category.id, number)
        card = None if recipe is None else service.format_recipe_card(recipe)
    return recipe, card


async def _open_recipe_for_edit(message: Message, state: FSMContext, family_id: int, category_word: str, number: int) -> None:
    try:
        recipe, card = await _recipe_by_category_number(family_id, category_word, number)
    except ValueError as exc:
        await message.answer(str(exc))
        return
    if recipe is None or card is None:
        await message.answer("Рецепт не найден в вашей семейной базе.")
        return
    await state.clear()
    await message.answer(card, reply_markup=recipe_card_keyboard(recipe.id, recipe.category_id))


async def _rename_recipe(
    message: Message,
    state: FSMContext,
    family_id: int,
    category_word: str,
    number: int,
    title: str,
) -> None:
    slug = CATEGORY_WORDS.get(category_word)
    if slug is None:
        await message.answer("Категория должна быть: завтрак, обед или ужин.")
        return
    async with session_maker() as session:
        service = RecipeService(session)
        category = await service.categories.by_slug(slug)
        recipe = None if category is None else await service.recipes.by_category_number(family_id, category.id, number)
        if recipe is not None:
            recipe = await service.update_recipe_title(family_id, recipe.id, title)
            await session.commit()
        card = None if recipe is None else service.format_recipe_card(recipe)
    if recipe is None or card is None:
        await message.answer("Рецепт не найден в вашей семейной базе.")
        return
    await state.clear()
    await message.answer("Название изменено.\n\n" + card, reply_markup=recipe_card_keyboard(recipe.id, recipe.category_id))


@router.callback_query(F.data.startswith("edit:title:"))
async def request_recipe_title(call: CallbackQuery, state: FSMContext, family_id: int) -> None:
    await _request_edit(call, state, family_id, "title", EditStates.editing_title)


@router.callback_query(F.data.startswith("edit:menu:"))
async def show_edit_menu(call: CallbackQuery, family_id: int) -> None:
    recipe_id = int((call.data or "").rsplit(":", 1)[1])
    async with session_maker() as session:
        recipe = await RecipeService(session).get_recipe(family_id, recipe_id)
    if recipe is None:
        await call.answer("Рецепт не найден", show_alert=True)
        return
    await call.message.edit_text(
        f"Что изменить в рецепте {recipe.category.title} #{recipe.number_in_category} - {recipe.title}?",
        reply_markup=recipe_edit_keyboard(recipe_id),
    )


@router.callback_query(F.data.startswith("edit:ingredients:"))
async def request_recipe_ingredients(call: CallbackQuery, state: FSMContext, family_id: int) -> None:
    await _request_edit(call, state, family_id, "ingredients", EditStates.editing_ingredients)


@router.callback_query(F.data.startswith("edit:steps:"))
async def request_recipe_steps(call: CallbackQuery, state: FSMContext, family_id: int) -> None:
    await _request_edit(call, state, family_id, "steps", EditStates.editing_steps)


async def _request_edit(call: CallbackQuery, state: FSMContext, family_id: int, field: str, next_state) -> None:
    recipe_id = int((call.data or "").rsplit(":", 1)[1])
    async with session_maker() as session:
        recipe = await RecipeService(session).get_recipe(family_id, recipe_id)
    if recipe is None:
        await call.answer("Рецепт не найден", show_alert=True)
        return
    await state.set_state(next_state)
    await state.update_data(recipe_id=recipe_id)
    if field == "title":
        text = "Отправьте новое название рецепта одним сообщением."
    elif field == "ingredients":
        text = "Отправьте новый список ингредиентов. Каждый ингредиент с новой строки."
    else:
        text = "Отправьте новые шаги приготовления. Каждый шаг с новой строки."
    await call.message.edit_text(text)


@router.message(EditStates.editing_title, F.text)
async def update_recipe_title(message: Message, state: FSMContext, family_id: int) -> None:
    data = await state.get_data()
    async with session_maker() as session:
        service = RecipeService(session)
        recipe = await service.update_recipe_title(family_id, int(data["recipe_id"]), message.text or "")
        await session.commit()
        card = None if recipe is None else service.format_recipe_card(recipe)
    await _finish_edit(message, state, card, int(data["recipe_id"]))


@router.message(EditStates.editing_ingredients, F.text)
async def update_recipe_ingredients(message: Message, state: FSMContext, family_id: int) -> None:
    data = await state.get_data()
    async with session_maker() as session:
        service = RecipeService(session)
        recipe = await service.update_recipe_ingredients(family_id, int(data["recipe_id"]), message.text or "")
        await session.commit()
        card = None if recipe is None else service.format_recipe_card(recipe)
    await _finish_edit(message, state, card, int(data["recipe_id"]))


@router.message(EditStates.editing_steps, F.text)
async def update_recipe_steps(message: Message, state: FSMContext, family_id: int) -> None:
    data = await state.get_data()
    async with session_maker() as session:
        service = RecipeService(session)
        recipe = await service.update_recipe_steps(family_id, int(data["recipe_id"]), message.text or "")
        await session.commit()
        card = None if recipe is None else service.format_recipe_card(recipe)
    await _finish_edit(message, state, card, int(data["recipe_id"]))


async def _finish_edit(message: Message, state: FSMContext, card: str | None, recipe_id: int) -> None:
    await state.clear()
    if card is None:
        await message.answer("Рецепт не найден. Изменения не сохранены.")
        return
    await message.answer("Изменения сохранены.\n\n" + card, reply_markup=recipe_card_keyboard(recipe_id))
