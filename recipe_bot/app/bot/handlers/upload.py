import asyncio
import time
from dataclasses import dataclass, field
from pathlib import Path

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery
from aiogram.types import Message

from app.bot.keyboards import main_menu_keyboard, upload_draft_keyboard
from app.bot.states import UploadStates
from app.config import settings
from app.db.database import session_maker
from app.observability import (
    PublicError,
    current_correlation_id,
    record_event,
    record_protected_failure,
    report_failure,
)
from app.services.draft_service import DraftService, DraftUnavailableError
from app.services.file_cleanup_service import FileCleanupService
from app.services.file_storage import (
    FileStorage,
    InvalidUploadHandleError,
    UnsupportedFileTypeError,
    UploadHandle,
)
from app.services.llm_recipe_parser import LLMRecipeParser
from app.services.ocr_executor import OCRExecutor, OCRTimeout, OCRUnavailable
from app.services.recipe_parser import RecipeParser
from app.services.recipe_service import RecipeService
from app.services.upload_policy import UploadLimits, UploadRejected, validate_download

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
UPLOAD_LIMITS = UploadLimits(
    max_bytes=settings.max_upload_size_bytes,
    max_pdf_pages=settings.max_pdf_pages,
    max_image_pixels=settings.max_image_pixels,
    pdf_dpi=settings.ocr_pdf_dpi,
)
OCR_EXECUTOR = OCRExecutor(
    max_workers=settings.ocr_max_workers,
    max_chars=settings.max_ocr_chars,
    pdf_dpi=settings.ocr_pdf_dpi,
)
LLM_FALLBACK_WARNING = "LLM-парсер недоступен; использован локальный парсер."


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
    started_at = time.monotonic()
    status = None
    file_handles: list[UploadHandle] = []
    draft_persisted = False
    storage: FileStorage | None = None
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
            operation_deadline = time.monotonic() + settings.ocr_timeout_seconds
            storage = FileStorage(settings.upload_dir, settings.max_upload_size_bytes)
            for upload_message in messages:
                handle = await _save_quarantined(storage, upload_message)
                file_handles.append(handle)
                await _validate_saved_upload(
                    storage,
                    upload_message,
                    handle.quarantine_path,
                    operation_deadline,
                )
            await status.edit_text("Распознаю рецепт...")
            loop = asyncio.get_running_loop()
            remaining = max(0.0, operation_deadline - time.monotonic())
            ocr_text = await OCR_EXECUTOR.extract(
                [handle.quarantine_path for handle in file_handles],
                deadline=loop.time() + remaining,
            )
            parser_warning = None

            await status.edit_text("Разбираю ингредиенты и шаги...")
            if settings.use_llm_parser:
                try:
                    parsed = await LLMRecipeParser().parse(ocr_text)
                except Exception as exc:
                    parsed = RecipeParser().parse(ocr_text)
                    record_llm_fallback(exc, started_at=started_at)
                    parser_warning = (
                        f"\n\n{LLM_FALLBACK_WARNING} "
                        f"Код обращения: {current_correlation_id()}"
                    )
            else:
                parsed = RecipeParser().parse(ocr_text)

            await status.edit_text("Готовлю черновик...")
            payload = {
                "category_id": category.id,
                "parsed_recipe": service.parsed_recipe_to_data(parsed),
                "source_file_path": _format_source_file_paths(
                    [handle.final_path for handle in file_handles]
                ),
                "source_handles": [
                    handle.to_data() for handle in file_handles if handle.source_id
                ],
                "ocr_text": ocr_text,
                "parser_warning": parser_warning,
            }
            persisted_draft = await DraftService(session).create_draft(
                family_id=family_id,
                user_id=db_user_id,
                payload=payload,
            )
            draft_persisted = True
            await _disable_stored_draft_keyboard(message, state)
            await state.set_state(UploadStates.reviewing_draft)
            await state.update_data(
                draft_id=persisted_draft.id,
            )
            draft = service.format_parsed_recipe_draft(category, parsed)

        await status.edit_text(
            draft + (parser_warning or ""),
            reply_markup=upload_draft_keyboard(persisted_draft.id),
        )
        await state.update_data(
            draft_message_chat_id=status.chat.id,
            draft_message_id=status.message_id,
        )
        record_event(
            correlation_id=current_correlation_id(),
            operation="upload",
            duration=time.monotonic() - started_at,
            outcome="success",
            error_code="none",
        )
    except UnsupportedFileTypeError as exc:
        await _finish_upload_failure(
            status,
            message,
            PublicError(
                "unsupported_file",
                "Поддерживаются только файлы .jpg, .jpeg, .png и .pdf.",
                False,
            ),
            exc,
            started_at,
        )
    except UploadRejected as exc:
        await _finish_upload_failure(
            status,
            message,
            PublicError(
                "upload_rejected",
                "Файл не прошёл проверку формата или безопасных ограничений.",
                False,
            ),
            exc,
            started_at,
        )
    except OCRTimeout as exc:
        await _finish_upload_failure(
            status,
            message,
            PublicError(
                "ocr_timeout",
                "Распознавание заняло слишком много времени. Попробуйте файл меньшего размера.",
                True,
            ),
            exc,
            started_at,
        )
    except OCRUnavailable as exc:
        await _finish_upload_failure(
            status,
            message,
            PublicError(
                "ocr_unavailable",
                "Не удалось распознать файл. Проверьте его и попробуйте снова.",
                True,
            ),
            exc,
            started_at,
        )
    except OSError as exc:
        await _finish_upload_failure(
            status,
            message,
            PublicError(
                "storage_error",
                "Не удалось надёжно сохранить файл. Попробуйте позже.",
                True,
            ),
            exc,
            started_at,
        )
    except ValueError as exc:
        await _finish_upload_failure(
            status,
            message,
            PublicError(
                "recipe_invalid", "Не удалось сохранить рецепт. Попробуйте позже.", True
            ),
            exc,
            started_at,
        )
    except PublicError as exc:
        await _finish_upload_failure(status, message, exc, exc, started_at)
    except Exception as exc:
        error = PublicError(
            "upload_failed", "Не удалось обработать файл. Попробуйте позже.", True
        )
        await _finish_upload_failure(status, message, error, exc, started_at)
    finally:
        if not draft_persisted:
            await _schedule_incomplete_uploads(storage, file_handles)


async def _finish_upload_failure(
    status,
    message: Message,
    error: PublicError,
    exc: BaseException,
    started_at: float,
) -> None:
    text = report_failure(error, operation="upload", started_at=started_at, exc=exc)
    if status is not None:
        try:
            await status.edit_text(text, reply_markup=main_menu_keyboard())
            return
        except Exception as send_exc:
            record_protected_failure(
                correlation_id=current_correlation_id(),
                error_code="telegram_failure",
                exc=send_exc,
            )
    await message.answer(text, reply_markup=main_menu_keyboard())


def record_llm_fallback(exc: BaseException, *, started_at: float) -> None:
    correlation_id = current_correlation_id()
    record_event(
        correlation_id=correlation_id,
        operation="fallback",
        duration=time.monotonic() - started_at,
        outcome="fallback",
        error_code="llm_unavailable",
    )
    record_protected_failure(
        correlation_id=correlation_id,
        error_code="llm_unavailable",
        exc=exc,
    )


async def _save_quarantined(storage: FileStorage, message: Message) -> UploadHandle:
    save = getattr(storage, "save_quarantined", None)
    if save is not None:
        return await save(message)
    # Compatibility for narrow test doubles predating lifecycle handles.
    path = await storage.save_from_message(message)
    return UploadHandle("", str(getattr(path, "suffix", "")), path, path)


async def _schedule_incomplete_uploads(
    storage: FileStorage | None,
    handles: list[UploadHandle],
) -> None:
    managed = [handle for handle in handles if handle.source_id]
    if storage is None or not managed:
        return
    try:
        cleanup = FileCleanupService(storage.upload_dir)
        for handle in managed:
            await asyncio.to_thread(
                cleanup.schedule_cleanup,
                handle.source_id,
                "upload-failed-or-incomplete",
            )
    except (AttributeError, OSError, ValueError):
        # An intact quarantine record remains eligible for the age scan.
        pass


async def _validate_saved_upload(
    storage: FileStorage,
    message: Message,
    path: Path,
    deadline: float | None = None,
):
    metadata = storage.metadata_from_message(message)
    if deadline is not None:
        return await asyncio.to_thread(
            validate_download,
            path,
            metadata,
            UPLOAD_LIMITS,
            deadline=deadline,
        )
    return await asyncio.to_thread(validate_download, path, metadata, UPLOAD_LIMITS)


def _format_source_file_paths(paths: list[Path]) -> str:
    return "\n".join(str(path) for path in paths)


def _callback_draft_id(call: CallbackQuery, action: str) -> str:
    prefix = f"upload:{action}:"
    data = call.data or ""
    if not data.startswith(prefix) or not data[len(prefix) :]:
        raise DraftUnavailableError("Draft callback is invalid.")
    return data[len(prefix) :]


async def _disable_stored_draft_keyboard(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    chat_id = data.get("draft_message_chat_id")
    message_id = data.get("draft_message_id")
    if chat_id is None or message_id is None:
        return
    bot = getattr(message, "bot", None)
    if bot is None:
        return
    try:
        await bot.edit_message_reply_markup(
            chat_id=int(chat_id),
            message_id=int(message_id),
            reply_markup=None,
        )
    except TelegramAPIError:
        return


async def _clear_state_for_draft(state: FSMContext, draft_id: str) -> None:
    data = await state.get_data()
    if data.get("draft_id") == draft_id:
        await state.clear()


@router.callback_query(F.data.startswith("upload:save:"))
async def save_draft(call: CallbackQuery, state: FSMContext, family_id: int, db_user_id: int) -> None:
    started_at = time.monotonic()
    handles: list[UploadHandle] = []
    lifecycle_lock = None
    draft_id = ""
    try:
        draft_id = _callback_draft_id(call, "save")
        storage = FileStorage(settings.upload_dir, settings.max_upload_size_bytes)
        lifecycle_lock = await asyncio.to_thread(storage.acquire_lifecycle_lock)
        await call.message.edit_text("Сохраняю рецепт...", reply_markup=None)
        async with session_maker() as session:
            service = DraftService(session)
            get_owned = getattr(service, "get_owned_draft", service.get_reviewing_draft)
            persisted_draft = await get_owned(
                draft_id=draft_id,
                family_id=family_id,
                user_id=db_user_id,
            )
            handles = storage.handles_from_payload(
                getattr(persisted_draft, "payload", {})
            )
            for handle in handles:
                await asyncio.to_thread(storage.request_promotion, handle)
            recipe = await service.save_draft(
                draft_id=draft_id,
                family_id=family_id,
                user_id=db_user_id,
            )
        try:
            for handle in handles:
                await asyncio.to_thread(storage.promote, handle, recipe.id)
        except (OSError, ValueError) as exc:
            error = PublicError(
                "source_promotion_pending",
                "Рецепт сохранён, но исходные файлы ещё не готовы. "
                "Нажмите «Сохранить» ещё раз для повтора.",
                True,
            )
            await call.message.edit_text(
                report_failure(error, operation="save", started_at=started_at, exc=exc),
                reply_markup=upload_draft_keyboard(draft_id),
            )
            return
    except DraftUnavailableError as exc:
        error = PublicError(
            "draft_unavailable",
            "Этот черновик уже недоступен. Используйте последнюю карточку черновика.",
            False,
        )
        await call.message.edit_text(
            report_failure(error, operation="save", started_at=started_at, exc=exc),
            reply_markup=None,
        )
        return
    except (InvalidUploadHandleError, OSError, RuntimeError, TimeoutError, ValueError) as exc:
        error = PublicError(
            "save_failed",
            "Не удалось безопасно завершить сохранение рецепта. "
            "Повторите попытку или обратитесь к оператору для восстановления.",
            True,
        )
        await call.message.edit_text(
            report_failure(error, operation="save", started_at=started_at, exc=exc),
            reply_markup=upload_draft_keyboard(draft_id) if draft_id else None,
        )
        return
    finally:
        if lifecycle_lock is not None:
            await asyncio.to_thread(lifecycle_lock.release)
    await _clear_state_for_draft(state, draft_id)
    await call.message.edit_text(
        f"Рецепт сохранен: {recipe.category.title} #{recipe.number_in_category} - {recipe.title}",
        reply_markup=None,
    )
    await call.message.answer("Меню доступно ниже.", reply_markup=main_menu_keyboard())
    record_event(
        correlation_id=current_correlation_id(),
        operation="save",
        duration=time.monotonic() - started_at,
        outcome="success",
        error_code="none",
    )


@router.callback_query(F.data.startswith("upload:cancel:"))
async def cancel_draft(
    call: CallbackQuery,
    state: FSMContext,
    family_id: int,
    db_user_id: int,
) -> None:
    try:
        draft_id = _callback_draft_id(call, "cancel")
        async with session_maker() as session:
            service = DraftService(session)
            persisted_draft = await service.get_reviewing_draft(
                draft_id=draft_id,
                family_id=family_id,
                user_id=db_user_id,
            )
            source_handles = list(
                getattr(persisted_draft, "payload", {}).get("source_handles", [])
            )
            cancelled = await service.cancel_draft(
                draft_id=draft_id,
                family_id=family_id,
                user_id=db_user_id,
            )
    except DraftUnavailableError:
        cancelled = False
    if not cancelled:
        await call.message.edit_text(
            "Этот черновик уже недоступен. Используйте последнюю карточку черновика.",
            reply_markup=None,
        )
        return
    storage = FileStorage(settings.upload_dir, settings.max_upload_size_bytes)
    cleanup = FileCleanupService(settings.upload_dir)
    for item in source_handles:
        try:
            handle = storage.handle_from_data(item)
            await asyncio.to_thread(
                cleanup.schedule_cleanup,
                handle.source_id,
                "draft-cancelled",
            )
        except (OSError, ValueError):
            pass
    await _clear_state_for_draft(state, draft_id)
    await call.message.edit_text(
        "Сохранение отменено. Рецепт не добавлен в базу.",
        reply_markup=None,
    )
    await call.message.answer("Меню доступно ниже.", reply_markup=main_menu_keyboard())


async def _load_callback_draft(
    call: CallbackQuery,
    state: FSMContext,
    family_id: int,
    db_user_id: int,
    action: str,
):
    draft_id = _callback_draft_id(call, action)
    state_data = await state.get_data()
    active_draft_id = state_data.get("draft_id")
    if active_draft_id is not None and str(active_draft_id) != draft_id:
        raise DraftUnavailableError("Draft callback is stale.")
    async with session_maker() as session:
        draft = await DraftService(session).get_reviewing_draft(
            draft_id=draft_id,
            family_id=family_id,
            user_id=db_user_id,
        )
        payload = dict(draft.payload)
    await state.update_data(draft_id=draft_id, parsed_recipe=payload["parsed_recipe"])
    return draft_id, payload


@router.callback_query(F.data.startswith("upload:title:"))
async def request_draft_title(
    call: CallbackQuery,
    state: FSMContext,
    family_id: int,
    db_user_id: int,
) -> None:
    try:
        _, payload = await _load_callback_draft(call, state, family_id, db_user_id, "title")
    except DraftUnavailableError:
        await call.message.edit_text(
            "Этот черновик уже недоступен. Используйте последнюю карточку черновика.",
            reply_markup=None,
        )
        return
    async with session_maker() as session:
        parsed = RecipeService(session).parsed_recipe_from_data(payload["parsed_recipe"])
    await state.set_state(UploadStates.editing_title)
    await call.message.edit_text(
        "Отправьте новое название рецепта одним сообщением.\n\n"
        f"Текущее предложенное название: {parsed.title}",
        reply_markup=None,
    )


@router.callback_query(F.data.startswith("upload:items:"))
async def request_draft_ingredients(
    call: CallbackQuery,
    state: FSMContext,
    family_id: int,
    db_user_id: int,
) -> None:
    try:
        await _load_callback_draft(call, state, family_id, db_user_id, "items")
    except DraftUnavailableError:
        await call.message.edit_text(
            "Этот черновик уже недоступен. Используйте последнюю карточку черновика.",
            reply_markup=None,
        )
        return
    await state.set_state(UploadStates.editing_ingredients)
    await call.message.edit_text(
        "Отправьте ингредиенты списком. Каждый ингредиент с новой строки.",
        reply_markup=None,
    )


@router.callback_query(F.data.startswith("upload:steps:"))
async def request_draft_steps(
    call: CallbackQuery,
    state: FSMContext,
    family_id: int,
    db_user_id: int,
) -> None:
    try:
        await _load_callback_draft(call, state, family_id, db_user_id, "steps")
    except DraftUnavailableError:
        await call.message.edit_text(
            "Этот черновик уже недоступен. Используйте последнюю карточку черновика.",
            reply_markup=None,
        )
        return
    await state.set_state(UploadStates.editing_steps)
    await call.message.edit_text(
        "Отправьте шаги приготовления списком. Каждый шаг с новой строки.",
        reply_markup=None,
    )


async def _show_updated_draft(
    message: Message,
    state: FSMContext,
    family_id: int,
    db_user_id: int,
) -> None:
    data = await state.get_data()
    async with session_maker() as session:
        service = RecipeService(session)
        persisted = await DraftService(session).get_reviewing_draft(
            draft_id=str(data["draft_id"]),
            family_id=family_id,
            user_id=db_user_id,
        )
        payload = dict(persisted.payload)
        category = await service.category_by_id(int(payload["category_id"]))
        parsed = service.parsed_recipe_from_data(payload["parsed_recipe"])
        if category is None:
            await message.answer("Категория не найдена. Загрузите рецепт заново.", reply_markup=main_menu_keyboard())
            await state.clear()
            return
        draft = service.format_parsed_recipe_draft(category, parsed)
    await state.set_state(UploadStates.reviewing_draft)
    sent = await message.answer(draft, reply_markup=upload_draft_keyboard(persisted.id))
    await state.update_data(
        draft_message_chat_id=sent.chat.id,
        draft_message_id=sent.message_id,
    )


@router.message(UploadStates.editing_title, F.text)
async def update_draft_title(
    message: Message,
    state: FSMContext,
    family_id: int,
    db_user_id: int,
) -> None:
    data = await state.get_data()
    async with session_maker() as session:
        service = RecipeService(session)
        persisted = await DraftService(session).get_reviewing_draft(
            str(data["draft_id"]), family_id, db_user_id
        )
        payload = dict(persisted.payload)
        parsed = service.parsed_recipe_from_data(payload["parsed_recipe"])
        service.replace_title(parsed, message.text or "")
        payload["parsed_recipe"] = service.parsed_recipe_to_data(parsed)
        await DraftService(session).update_draft_payload(
            str(data["draft_id"]), family_id, db_user_id, payload
        )
    await _show_updated_draft(message, state, family_id, db_user_id)


@router.message(UploadStates.editing_ingredients, F.text)
async def update_draft_ingredients(
    message: Message,
    state: FSMContext,
    family_id: int,
    db_user_id: int,
) -> None:
    data = await state.get_data()
    async with session_maker() as session:
        service = RecipeService(session)
        persisted = await DraftService(session).get_reviewing_draft(
            str(data["draft_id"]), family_id, db_user_id
        )
        payload = dict(persisted.payload)
        parsed = service.parsed_recipe_from_data(payload["parsed_recipe"])
        service.replace_ingredients_from_text(parsed, message.text or "")
        payload["parsed_recipe"] = service.parsed_recipe_to_data(parsed)
        await DraftService(session).update_draft_payload(
            str(data["draft_id"]), family_id, db_user_id, payload
        )
    await _show_updated_draft(message, state, family_id, db_user_id)


@router.message(UploadStates.editing_steps, F.text)
async def update_draft_steps(
    message: Message,
    state: FSMContext,
    family_id: int,
    db_user_id: int,
) -> None:
    data = await state.get_data()
    async with session_maker() as session:
        service = RecipeService(session)
        persisted = await DraftService(session).get_reviewing_draft(
            str(data["draft_id"]), family_id, db_user_id
        )
        payload = dict(persisted.payload)
        parsed = service.parsed_recipe_from_data(payload["parsed_recipe"])
        service.replace_steps_from_text(parsed, message.text or "")
        payload["parsed_recipe"] = service.parsed_recipe_to_data(parsed)
        await DraftService(session).update_draft_payload(
            str(data["draft_id"]), family_id, db_user_id, payload
        )
    await _show_updated_draft(message, state, family_id, db_user_id)
