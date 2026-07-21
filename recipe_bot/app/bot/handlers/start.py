import asyncio
import time
from datetime import datetime
from pathlib import Path

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from app.bot.keyboards import main_menu_keyboard
from app.config import settings
from app.observability import PublicError, report_failure
from app.services.backup_service import (
    BackupVerificationError,
    create_verified_backup,
    sqlite_path_from_url,
)

router = Router()


HELP_TEXT = (
    "Я храню семейные рецепты.\n\n"
    "Загрузите .jpg, .jpeg, .png или .pdf с подписью #завтрак, #обед или #ужин.\n"
    "Команды:\n"
    "/recipes - категории и рецепты\n"
    "/plan - пример планирования меню\n"
    "/edit завтрак 3 - открыть редактирование рецепта\n"
    "/rename завтрак 3 Новое название - быстро изменить название\n"
    "/delete - удаление рецепта\n"
    "/backup - как сделать резервную копию\n"
    "/help - справка"
)


@router.message(Command("start"))
async def start(message: Message) -> None:
    await message.answer(
        "Доступ разрешен. Добро пожаловать в семейную базу рецептов.\n\n" + HELP_TEXT,
        reply_markup=main_menu_keyboard(),
    )


@router.message(Command("help"))
async def help_command(message: Message) -> None:
    await message.answer(HELP_TEXT, reply_markup=main_menu_keyboard())


@router.callback_query(F.data == "menu:main")
async def back_to_main_menu(call: CallbackQuery) -> None:
    await call.message.edit_text("Выберите действие в меню ниже.")
    await call.answer()


@router.message(Command("backup"))
async def backup_command(message: Message) -> None:
    started_at = time.monotonic()
    if message.from_user is None or message.from_user.id != settings.owner_telegram_user_id:
        await message.answer(
            "Резервную копию может создавать только владелец семейной базы.",
            reply_markup=main_menu_keyboard(),
        )
        return

    timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    destination = Path("backups") / f"recipes_{timestamp}.db"
    try:
        result = await asyncio.to_thread(
            create_verified_backup,
            sqlite_path_from_url(settings.database_url),
            destination,
        )
    except (BackupVerificationError, OSError, ValueError) as exc:
        error = PublicError(
            "backup_failed", "Резервная копия не создана. Попробуйте позже.", True
        )
        await message.answer(
            report_failure(error, operation="failure", started_at=started_at, exc=exc),
            reply_markup=main_menu_keyboard(),
        )
        return

    await message.answer(
        f"Проверенная резервная копия создана: {result.destination}\n"
        f"integrity_check={result.integrity_check}; "
        f"foreign_key_violations={result.foreign_key_violations}",
        reply_markup=main_menu_keyboard(),
    )
