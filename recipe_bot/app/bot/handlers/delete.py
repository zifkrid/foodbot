import asyncio
import time
from datetime import timedelta

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from app.bot.keyboards import delete_confirmation_keyboard, recipe_card_keyboard
from app.config import settings
from app.db.database import session_maker
from app.observability import PublicError, report_failure
from app.services.file_cleanup_service import FileCleanupService
from app.services.file_storage import FileStorage
from app.services.recipe_service import RecipeService
from app.services.telegram_renderer import TelegramRenderer, edit_pages

router = Router()


@router.message(Command("delete"))
async def delete_recipe(message: Message, family_id: int) -> None:
    started_at = time.monotonic()
    parts = (message.text or "").split()
    if len(parts) != 3:
        await message.answer("Для удаления напишите: /delete категория номер, например /delete завтрак 3")
        return
    lifecycle_lock = None
    try:
        storage = FileStorage(settings.upload_dir, settings.max_upload_size_bytes)
        lifecycle_lock = await asyncio.to_thread(storage.acquire_lifecycle_lock)
        async with session_maker() as session:
            service = RecipeService(session)
            candidate = await service.get_recipe_by_category_number(
                family_id, parts[1], int(parts[2])
            )
            if candidate is not None:
                await _schedule_deleted_sources(candidate.source_file_path, strict=True)
            deleted = await service.delete_recipe_with_source(family_id, parts[1], int(parts[2]))
        if deleted is not None:
            await message.answer("Рецепт удален.")
        else:
            await message.answer("Рецепт не найден в вашей семейной базе.")
    except (OSError, TimeoutError, ValueError) as exc:
        error = PublicError(
            "delete_failed", "Не удалось безопасно удалить рецепт. Рецепт не удалён.", True
        )
        await message.answer(
            report_failure(error, operation="failure", started_at=started_at, exc=exc)
        )
    finally:
        if lifecycle_lock is not None:
            await asyncio.to_thread(lifecycle_lock.release)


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
    started_at = time.monotonic()
    recipe_id = int(call.data.rsplit(":", 1)[1])
    storage = FileStorage(settings.upload_dir, settings.max_upload_size_bytes)
    lifecycle_lock = None
    try:
        lifecycle_lock = await asyncio.to_thread(storage.acquire_lifecycle_lock)
        async with session_maker() as session:
            service = RecipeService(session)
            recipe = await service.get_recipe(family_id, recipe_id)
            if recipe is None:
                await call.answer("Рецепт не найден", show_alert=True)
                return
            await _schedule_deleted_sources(recipe.source_file_path, strict=True)
            recipe = await service.delete_recipe_by_id(family_id, recipe_id)
            if recipe is None:
                await call.answer("Рецепт не найден", show_alert=True)
                return
            title = f"{recipe.category.title} #{recipe.number_in_category} - {recipe.title}"
    except (OSError, TimeoutError, ValueError) as exc:
        error = PublicError(
            "delete_failed",
            "Не удалось безопасно запланировать хранение исходника. Рецепт не удалён.",
            True,
        )
        await call.message.edit_text(
            report_failure(error, operation="failure", started_at=started_at, exc=exc)
        )
        return
    finally:
        if lifecycle_lock is not None:
            await asyncio.to_thread(lifecycle_lock.release)
    await call.message.edit_text(f"Рецепт удален: {title}")


async def _schedule_deleted_sources(source_file_paths: str, *, strict: bool = False) -> None:
    cleanup = FileCleanupService(settings.upload_dir)
    source_ids = cleanup.source_ids_from_paths(source_file_paths)
    if strict and source_file_paths.strip() and not source_ids:
        raise ValueError("Stored source path is not managed by the lifecycle service.")
    for source_id in source_ids:
        try:
            await asyncio.to_thread(
                cleanup.schedule_cleanup,
                source_id,
                "recipe-deleted",
                grace=timedelta(days=settings.source_delete_retention_days),
            )
        except (OSError, ValueError):
            if strict:
                raise


@router.callback_query(F.data.startswith("delete:cancel:"))
async def cancel_delete_recipe(call: CallbackQuery, family_id: int) -> None:
    recipe_id = int(call.data.rsplit(":", 1)[1])
    async with session_maker() as session:
        service = RecipeService(session)
        recipe = await service.get_recipe(family_id, recipe_id)
        card = None if recipe is None else TelegramRenderer().render_recipe_card(recipe)
    if card is None:
        await call.message.edit_text("Удаление отменено. Рецепт не найден.")
        return
    await edit_pages(
        call.message,
        TelegramRenderer().paginate(card),
        reply_markup=recipe_card_keyboard(recipe_id, recipe.category_id),
    )
