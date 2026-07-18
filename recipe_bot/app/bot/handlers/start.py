from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from app.bot.keyboards import main_menu_keyboard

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
    await message.answer(
        "Для backup SQLite скопируйте файл базы данных:\n"
        "cp data/recipes.db backups/recipes_$(date +%Y-%m-%d_%H-%M).db",
        reply_markup=main_menu_keyboard(),
    )
