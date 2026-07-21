from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from app.bot.keyboards import (
    MENU_RECIPES,
    category_keyboard,
    recipe_card_keyboard,
    recipe_category_back_keyboard,
    recipe_list_keyboard,
)
from app.db.database import session_maker
from app.services.plan_state_service import plan_state_service
from app.services.recipe_service import RecipeService
from app.services.telegram_renderer import TelegramRenderer, edit_pages

router = Router()


@router.message(Command("recipes"))
async def recipes(message: Message) -> None:
    async with session_maker() as session:
        categories = await RecipeService(session).list_categories()
    await message.answer("Выберите категорию:", reply_markup=category_keyboard(categories))


@router.message(F.text == MENU_RECIPES)
async def recipes_button(message: Message) -> None:
    await recipes(message)


@router.callback_query(F.data == "recipes:categories")
async def show_categories(call: CallbackQuery) -> None:
    async with session_maker() as session:
        categories = await RecipeService(session).list_categories()
    await call.message.edit_text("Выберите категорию:", reply_markup=category_keyboard(categories))


@router.callback_query(F.data.startswith("category:"))
async def show_category(call: CallbackQuery, family_id: int) -> None:
    category_id = int(call.data.split(":", 1)[1])
    async with session_maker() as session:
        recipes_ = await RecipeService(session).list_recipes(family_id, category_id)
    if not recipes_:
        await call.message.edit_text("В этой категории пока нет рецептов.", reply_markup=recipe_category_back_keyboard())
        return
    await call.message.edit_text("Рецепты:", reply_markup=recipe_list_keyboard(recipes_))


@router.callback_query(F.data.startswith("recipe:"))
async def show_recipe(call: CallbackQuery, family_id: int) -> None:
    recipe_id = int(call.data.split(":")[1])
    async with session_maker() as session:
        recipe = await RecipeService(session).get_recipe(family_id, recipe_id)
    if recipe is None:
        await call.answer("Рецепт не найден", show_alert=True)
        return
    await edit_pages(
        call.message,
        TelegramRenderer().recipe_pages(recipe),
        reply_markup=recipe_card_keyboard(recipe_id, recipe.category_id),
    )


@router.callback_query(F.data.startswith("plan:add:"))
async def add_recipe_to_plan(call: CallbackQuery, family_id: int) -> None:
    recipe_id = int(call.data.rsplit(":", 1)[1])
    async with session_maker() as session:
        recipe = await RecipeService(session).get_recipe(family_id, recipe_id)
    if recipe is None:
        await call.answer("Рецепт не найден", show_alert=True)
        return
    plan_state_service.add(call.from_user.id, recipe_id)
    await call.answer(f"Добавлено в план: {recipe.category.title} #{recipe.number_in_category}", show_alert=False)
