from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from app.bot.keyboards import (
    MENU_PLAN,
    plan_category_keyboard,
    plan_mode_keyboard,
    plan_recipe_keyboard,
    plan_text_cancel_keyboard,
)
from app.bot.states import PlanningStates
from app.db.database import session_maker
from app.services.plan_state_service import plan_state_service
from app.services.recipe_service import RecipeService
from app.services.shopping_list_service import ShoppingListService, parse_plan_text
from app.services.telegram_renderer import TelegramRenderer, answer_pages, edit_pages

router = Router()


@router.message(Command("plan"))
async def plan_help(message: Message) -> None:
    await message.answer("Выберите режим планирования:", reply_markup=plan_mode_keyboard())


@router.message(F.text == MENU_PLAN)
async def plan_button(message: Message) -> None:
    await plan_help(message)


@router.callback_query(F.data == "plan:menu")
async def plan_menu(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await call.message.edit_text("Выберите режим планирования:", reply_markup=plan_mode_keyboard())


async def selected_plan_summary(family_id: int, user_id: int) -> str:
    selected_ids = plan_state_service.selection(user_id)
    if not selected_ids:
        return "Выбрано: пока ничего"
    async with session_maker() as session:
        recipes = await RecipeService(session).recipes_by_ids(family_id, set(selected_ids))
    if not recipes:
        return "Выбрано: пока ничего"
    grouped: dict[str, list[str]] = {}
    for recipe in recipes:
        grouped.setdefault(recipe.category.title, []).append(f"#{recipe.number_in_category}")
    parts = [f"{category} {', '.join(numbers)}" for category, numbers in grouped.items()]
    return "Выбрано: " + "; ".join(parts)


@router.callback_query(F.data == "plan:text")
async def plan_text_mode(call: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(PlanningStates.waiting_for_text_plan)
    await call.message.edit_text(
        "Напишите план номерами. Можно указать только нужные категории:\n"
        "завтраки: 1, 2, 3, обеды: 3, 4, 7, ужины: 6, 3, 8\n\n"
        "Например только завтраки:\n"
        "завтраки: 1, 2",
        reply_markup=plan_text_cancel_keyboard(),
    )


@router.callback_query(F.data == "plan:text_cancel")
async def cancel_text_plan(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await call.message.edit_text("Текстовое планирование отменено.", reply_markup=plan_mode_keyboard())


@router.callback_query(F.data == "plan:buttons")
async def plan_buttons_mode(call: CallbackQuery, family_id: int) -> None:
    plan_state_service.selection(call.from_user.id)
    async with session_maker() as session:
        service = RecipeService(session)
        categories = await service.list_categories()
        warnings = []
        for category in categories:
            recipes = await service.list_recipes(family_id, category.id)
            if not recipes:
                warnings.append(f"{category.title}: пока нет рецептов")

    text = "Выберите категорию, затем отметьте рецепты."
    text += "\n" + await selected_plan_summary(family_id, call.from_user.id)
    if warnings:
        text += "\n\nПустые категории:\n" + "\n".join(f"- {warning}" for warning in warnings)
    await call.message.edit_text(text, reply_markup=plan_category_keyboard(categories))


@router.callback_query(F.data == "plan:clear")
async def plan_clear(call: CallbackQuery, family_id: int) -> None:
    plan_state_service.clear(call.from_user.id)
    await plan_buttons_mode(call, family_id)
    await call.answer("Выбор очищен")


@router.callback_query(F.data.startswith("plan:category:"))
async def plan_show_category(call: CallbackQuery, family_id: int) -> None:
    category_id = int(call.data.rsplit(":", 1)[1])
    async with session_maker() as session:
        recipes = await RecipeService(session).list_recipes(family_id, category_id)
    if not recipes:
        await call.answer("В этой категории пока нет рецептов. Можно выбрать другие категории.", show_alert=True)
        return
    selected = plan_state_service.selection(call.from_user.id)
    text = "Отметьте рецепты для плана.\n" + await selected_plan_summary(family_id, call.from_user.id)
    await call.message.edit_text(text, reply_markup=plan_recipe_keyboard(recipes, selected))


@router.callback_query(F.data.startswith("plan:toggle:"))
async def plan_toggle_recipe(call: CallbackQuery, family_id: int) -> None:
    recipe_id = int(call.data.rsplit(":", 1)[1])
    async with session_maker() as session:
        service = RecipeService(session)
        recipe = await service.get_recipe(family_id, recipe_id)
        if recipe is None:
            await call.answer("Рецепт не найден", show_alert=True)
            return
        recipes = await service.list_recipes(family_id, recipe.category_id)
    selected, is_selected = plan_state_service.toggle(call.from_user.id, recipe_id)
    if not is_selected:
        await call.answer("Убрано из плана")
    else:
        await call.answer("Добавлено в план")
    text = "Отметьте рецепты для плана.\n" + await selected_plan_summary(family_id, call.from_user.id)
    await call.message.edit_text(text, reply_markup=plan_recipe_keyboard(recipes, selected))


@router.callback_query(F.data == "plan:finish")
async def plan_finish(call: CallbackQuery, family_id: int) -> None:
    snapshot = plan_state_service.snapshot(call.from_user.id)
    if not snapshot.recipe_ids:
        await call.answer("Выберите хотя бы один рецепт.", show_alert=True)
        return
    async with session_maker() as session:
        recipes = await RecipeService(session).recipes_by_ids(family_id, set(snapshot.recipe_ids))
        shopping_list = ShoppingListService().build(recipes)
    if not recipes:
        await call.message.edit_text("Выбранные рецепты не найдены в семейной базе.")
        plan_state_service.clear_snapshot(snapshot)
        return
    await edit_pages(call.message, TelegramRenderer().shopping_list_pages(shopping_list))
    plan_state_service.clear_snapshot(snapshot)


@router.message(PlanningStates.waiting_for_text_plan, F.text)
async def build_plan(message: Message, state: FSMContext, family_id: int) -> None:
    try:
        plan = parse_plan_text(message.text or "")
        async with session_maker() as session:
            recipes, warnings = await RecipeService(session).recipes_for_plan(family_id, plan)
            shopping_list = ShoppingListService().build(recipes)
        pages = TelegramRenderer().shopping_list_pages(shopping_list, warnings)
        await answer_pages(message, pages)
        await state.clear()
    except ValueError as exc:
        await message.answer(f"Не удалось разобрать план: {exc}")
