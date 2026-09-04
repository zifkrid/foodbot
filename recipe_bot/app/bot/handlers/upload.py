import asyncio
from dataclasses import dataclass, field
from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery
from aiogram.types import Message

from app.bot.keyboards import main_menu_keyboard, upload_draft_keyboard
from app.bot.states import UploadStates
from app.config import settings
from app.db.database import session_maker
from app.services.file_storage import (
    StoredFile,
    UnsupportedFileTypeError,
    cleanup_stored_files,
    create_file_storage,
)
from app.services.hybrid_recipe_parser import HybridRecipeParser
from app.services.llm_recipe_parser import LLMRecipeParser
from app.services.ocr_service import OCRService
from app.services.recipe_parser import RecipeParser
from app.services.recipe_service import RecipeService

router = Router()


@dataclass
class MediaGroupDraft:
    messages: list[Message] = field(default_factory=list)
    family_id: int = 0
    db_user_id: int = 0
    state: FSMContext | None = None
    task: asyncio.Task | None = None


MEDIA_GROUPS: dict[str, MediaGroupDraft] = {}
MEDIA_GROUP_DELAY_SECONDS = 1.2


@router.message(F.document | F.photo)
async def upload_recipe(message: Message, state: FSMContext, family_id: int, db_user_id: int) -> None:
    if message.media_group_id:
        await _collect_media_group(message, state, family_id, db_user_id)
        return
    await _process_upload_messages([message], message.caption or "", state, family_id, db_user_id)


async def _collect_media_group(message: Message, state: FSMContext, family_id: int, db_user_id: int) -> None:
    key = f"{message.chat.id}:{message.media_group_id}"
    draft = MEDIA_GROUPS.setdefault(key, MediaGroupDraft(family_id=family_id, db_user_id=db_user_id, state=state))
    draft.messages.append(message)
    draft.family_id = family_id
    draft.db_user_id = db_user_id
    draft.state = state
    if draft.task and not draft.task.done():
        draft.task.cancel()
    draft.task = asyncio.create_task(_process_media_group_after_delay(key))


async def _process_media_group_after_delay(key: str) -> None:
    try:
        await asyncio.sleep(MEDIA_GROUP_DELAY_SECONDS)
        draft = MEDIA_GROUPS.pop(key, None)
        if draft is None or draft.state is None or not draft.messages:
            return
        messages = sorted(draft.messages, key=lambda item: item.message_id)
        caption = next((message.caption for message in messages if message.caption), "")
        await _process_upload_messages(messages, caption, draft.state, draft.family_id, draft.db_user_id)
    except asyncio.CancelledError:
        return


async def _process_upload_messages(
    messages: list[Message],
    caption: str,
    state: FSMContext,
    family_id: int,
    db_user_id: int,
) -> None:
    message = messages[0]
    stored_files: list[StoredFile] = []
    try:
        async with session_maker() as session:
            service = RecipeService(session)
            category = await service.category_from_caption(caption)
            if category is None:
                await message.answer(
                    "Укажите категорию в подписи: #завтрак, #обед или #ужин.",
                    reply_markup=main_menu_keyboard(),
                )
                return

            status = await message.answer("Сохраняю файл...")
            storage = create_file_storage(settings)
            for upload_message in messages:
                stored_files.append(await storage.save_from_message(upload_message))
            await status.edit_text("Распознаю рецепт...")
            ocr_text = OCRService().extract_texts([item.local_path for item in stored_files])

            await status.edit_text("Разбираю ингредиенты и шаги...")
            outcome = await HybridRecipeParser(
                local=RecipeParser(),
                llm=LLMRecipeParser(),
                enabled=settings.use_llm_parser,
            ).parse(ocr_text)
            parsed = outcome.recipe
            parser_warning = f"\n\n{outcome.warning}" if outcome.warning else None

            await status.edit_text("Готовлю черновик...")
            await state.set_state(UploadStates.reviewing_draft)
            await state.update_data(
                category_id=category.id,
                parsed_recipe=service.parsed_recipe_to_data(parsed),
                source_file_path=_format_source_file_paths(stored_files),
                ocr_text=ocr_text,
                parser_warning=parser_warning,
                db_user_id=db_user_id,
            )
            draft = service.format_parsed_recipe_draft(category, parsed)

        await status.edit_text(draft + (parser_warning or ""), reply_markup=upload_draft_keyboard())
    except UnsupportedFileTypeError:
        await message.answer("Поддерживаются только файлы .jpg, .jpeg, .png и .pdf.", reply_markup=main_menu_keyboard())
    except ValueError as exc:
        await message.answer(f"Не удалось сохранить рецепт: {exc}", reply_markup=main_menu_keyboard())
    finally:
        cleanup_stored_files(stored_files)


def _format_source_file_paths(files: list[StoredFile]) -> str:
    return "\n".join(item.source_uri for item in files)


@router.callback_query(UploadStates.reviewing_draft, F.data == "upload:save")
async def save_draft(call: CallbackQuery, state: FSMContext, family_id: int, db_user_id: int) -> None:
    data = await state.get_data()
    await call.message.edit_text("Сохраняю рецепт...")
    async with session_maker() as session:
        service = RecipeService(session)
        category = await service.category_by_id(int(data["category_id"]))
        if category is None:
            await call.message.edit_text("Категория не найдена. Загрузите рецепт заново.")
            await call.message.answer("Меню доступно ниже.", reply_markup=main_menu_keyboard())
            await state.clear()
            return
        parsed = service.parsed_recipe_from_data(data["parsed_recipe"])
        recipe = await service.create_recipe(
            family_id=family_id,
            created_by_user_id=int(data.get("db_user_id") or db_user_id),
            category=category,
            parsed_recipe=parsed,
            source_file_path=data["source_file_path"],
            ocr_text=data["ocr_text"],
        )
        await session.commit()
    await state.clear()
    await call.message.edit_text(f"Рецепт сохранен: {recipe.category.title} #{recipe.number_in_category} - {recipe.title}")
    await call.message.answer("Меню доступно ниже.", reply_markup=main_menu_keyboard())


@router.callback_query(UploadStates.reviewing_draft, F.data == "upload:cancel")
async def cancel_draft(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await call.message.edit_text("Сохранение отменено. Рецепт не добавлен в базу.")
    await call.message.answer("Меню доступно ниже.", reply_markup=main_menu_keyboard())


@router.callback_query(UploadStates.reviewing_draft, F.data == "upload:edit_title")
async def request_draft_title(call: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    async with session_maker() as session:
        parsed = RecipeService(session).parsed_recipe_from_data(data["parsed_recipe"])
    await state.set_state(UploadStates.editing_title)
    await call.message.edit_text(
        "Отправьте новое название рецепта одним сообщением.\n\n"
        f"Текущее предложенное название: {parsed.title}"
    )


@router.callback_query(UploadStates.reviewing_draft, F.data == "upload:edit_ingredients")
async def request_draft_ingredients(call: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(UploadStates.editing_ingredients)
    await call.message.edit_text("Отправьте ингредиенты списком. Каждый ингредиент с новой строки.")


@router.callback_query(UploadStates.reviewing_draft, F.data == "upload:edit_steps")
async def request_draft_steps(call: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(UploadStates.editing_steps)
    await call.message.edit_text("Отправьте шаги приготовления списком. Каждый шаг с новой строки.")


async def _show_updated_draft(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    async with session_maker() as session:
        service = RecipeService(session)
        category = await service.category_by_id(int(data["category_id"]))
        parsed = service.parsed_recipe_from_data(data["parsed_recipe"])
        if category is None:
            await message.answer("Категория не найдена. Загрузите рецепт заново.", reply_markup=main_menu_keyboard())
            await state.clear()
            return
        draft = service.format_parsed_recipe_draft(category, parsed)
    await state.set_state(UploadStates.reviewing_draft)
    await message.answer(draft, reply_markup=upload_draft_keyboard())


@router.message(UploadStates.editing_title, F.text)
async def update_draft_title(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    async with session_maker() as session:
        service = RecipeService(session)
        parsed = service.parsed_recipe_from_data(data["parsed_recipe"])
        service.replace_title(parsed, message.text or "")
        await state.update_data(parsed_recipe=service.parsed_recipe_to_data(parsed))
    await _show_updated_draft(message, state)


@router.message(UploadStates.editing_ingredients, F.text)
async def update_draft_ingredients(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    async with session_maker() as session:
        service = RecipeService(session)
        parsed = service.parsed_recipe_from_data(data["parsed_recipe"])
        service.replace_ingredients_from_text(parsed, message.text or "")
        await state.update_data(parsed_recipe=service.parsed_recipe_to_data(parsed))
    await _show_updated_draft(message, state)


@router.message(UploadStates.editing_steps, F.text)
async def update_draft_steps(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    async with session_maker() as session:
        service = RecipeService(session)
        parsed = service.parsed_recipe_from_data(data["parsed_recipe"])
        service.replace_steps_from_text(parsed, message.text or "")
        await state.update_data(parsed_recipe=service.parsed_recipe_to_data(parsed))
    await _show_updated_draft(message, state)
