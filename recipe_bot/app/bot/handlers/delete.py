from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from app.bot.keyboards import delete_confirmation_keyboard, recipe_card_keyboard
from app.db.database import session_maker
from app.services.recipe_service import RecipeService

router = Router()


@router.message(Command("delete"))
async def delete_recipe(message: Message, family_id: int) -> None:
    parts = (message.text or "").split()
    if len(parts) != 3:
        await message.answer("Для удаления напишите: /delete категория номер, например /delete завтрак 3")
        return
    try:
        async with session_maker() as session:
            deleted = await RecipeService(session).delete_recipe(family_id, parts[1], int(parts[2]))
            await session.commit()
        if deleted:
            await message.answer("Рецепт удален.")
        else:
            await message.answer("Рецепт не найден в вашей семейной базе.")
    except ValueError as exc:
        await message.answer(f"Не удалось удалить рецепт: {exc}")


@router.callback_query(F.data.startswith("delete:confirm:"))
async def confirm_delete_recipe(call: CallbackQuery, family_id: int) -> None:
    recipe_id = int(call.data.rsplit(":", 1)[1])
    async with session_maker() as session:
        recipe = await RecipeService(session).get_recipe(family_id, recipe_id)
    if recipe is None:
        await call.answer("Рецепт не найден", show_alert=True)
        return
    await call.message.edit_text(
        f"Удалить рецепт {recipe.category.title} #{recipe.number_in_category} - {recipe.title}?",
        reply_markup=delete_confirmation_keyboard(recipe_id),
    )


@router.callback_query(F.data.startswith("delete:yes:"))
async def delete_recipe_confirmed(call: CallbackQuery, family_id: int) -> None:
    recipe_id = int(call.data.rsplit(":", 1)[1])
    async with session_maker() as session:
        service = RecipeService(session)
        recipe = await service.get_recipe(family_id, recipe_id)
        if recipe is None:
            await call.answer("Рецепт не найден", show_alert=True)
            return
        title = f"{recipe.category.title} #{recipe.number_in_category} - {recipe.title}"
        await session.delete(recipe)
        await session.commit()
    await call.message.edit_text(f"Рецепт удален: {title}")


@router.callback_query(F.data.startswith("delete:cancel:"))
async def cancel_delete_recipe(call: CallbackQuery, family_id: int) -> None:
    recipe_id = int(call.data.rsplit(":", 1)[1])
    async with session_maker() as session:
        service = RecipeService(session)
        recipe = await service.get_recipe(family_id, recipe_id)
        card = None if recipe is None else service.format_recipe_card(recipe)
    if card is None:
        await call.message.edit_text("Удаление отменено. Рецепт не найден.")
        return
    await call.message.edit_text(card, reply_markup=recipe_card_keyboard(recipe_id, recipe.category_id))
