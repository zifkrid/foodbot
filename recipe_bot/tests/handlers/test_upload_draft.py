from contextlib import AbstractAsyncContextManager
import threading
from types import SimpleNamespace

import pytest

from app.bot.handlers import upload
from app.bot.keyboards import upload_draft_keyboard
from app.services.ocr_executor import OCRTimeout
from app.services.upload_policy import UploadMetadata, UploadRejected, ValidatedUpload


class _SessionContext(AbstractAsyncContextManager):
    async def __aenter__(self):
        return SimpleNamespace(commit=self._commit)

    async def __aexit__(self, exc_type, exc, tb):
        return None

    async def _commit(self) -> None:
        return None


class _State:
    def __init__(self, data: dict | None = None) -> None:
        self.cleared = False
        self.data = data
        self.current_state = "reviewing-draft-b"

    async def get_data(self) -> dict:
        return self.data or {
            "category_id": 2,
            "parsed_recipe": {"title": "Draft B", "ingredients": [], "steps": []},
            "source_file_path": "b.jpg",
            "ocr_text": "draft b",
            "db_user_id": 7,
            "draft_id": "draft_B_token",
        }

    async def clear(self) -> None:
        self.cleared = True

    async def update_data(self, **kwargs) -> None:
        self.data = {**(await self.get_data()), **kwargs}

    async def set_state(self, state) -> None:
        self.current_state = state


class _Message:
    def __init__(self) -> None:
        self.edits: list[str] = []
        self.edit_calls: list[tuple[str, dict]] = []
        self.answers: list[str] = []
        self.bot = SimpleNamespace()

    async def edit_text(self, text: str, **kwargs) -> None:
        self.edits.append(text)
        self.edit_calls.append((text, kwargs))

    async def answer(self, text: str, **kwargs) -> None:
        self.answers.append(text)


class _LegacyRecipeService:
    def __init__(self, session) -> None:
        pass

    async def category_by_id(self, category_id: int):
        return SimpleNamespace(id=category_id, title="Dinner")

    def parsed_recipe_from_data(self, data: dict):
        return SimpleNamespace(title=data["title"])

    async def create_recipe(self, **kwargs):
        return SimpleNamespace(
            id=202,
            title=kwargs["parsed_recipe"].title,
            number_in_category=2,
            category=kwargs["category"],
        )


@pytest.mark.asyncio
async def test_saved_download_is_validated_with_telegram_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    metadata = UploadMetadata("recipe.pdf", "application/pdf", 123)
    path = type("Path", (), {})()
    storage = SimpleNamespace(metadata_from_message=lambda _message: metadata)
    captured: list[tuple[object, UploadMetadata, object, float]] = []
    validation_threads: list[int] = []
    event_loop_thread = threading.get_ident()
    limits = object()

    def validate(actual_path, actual_metadata, actual_limits, *, deadline):
        validation_threads.append(threading.get_ident())
        captured.append((actual_path, actual_metadata, actual_limits, deadline))
        return ValidatedUpload(actual_path, "application/pdf", 123, 1, 0)

    monkeypatch.setattr(upload, "validate_download", validate)
    monkeypatch.setattr(upload, "UPLOAD_LIMITS", limits)

    await upload._validate_saved_upload(storage, object(), path, deadline=123.5)

    assert captured == [(path, metadata, limits, 123.5)]
    assert validation_threads != [event_loop_thread]


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [UploadRejected("bad upload"), OCRTimeout("late")])
async def test_upload_failure_preserves_existing_draft_state(
    monkeypatch: pytest.MonkeyPatch,
    failure: Exception,
) -> None:
    active_data = {
        "draft_id": "existing_draft",
        "parsed_recipe": {"title": "Existing", "ingredients": [], "steps": []},
        "draft_message_chat_id": 17,
        "draft_message_id": 29,
    }
    state = _State(dict(active_data))

    class Status:
        chat = SimpleNamespace(id=1)
        message_id = 2

        async def edit_text(self, *_args, **_kwargs) -> None:
            return None

    class UploadMessage(_Message):
        caption = ""

        async def answer(self, text: str, **kwargs):
            self.answers.append(text)
            return Status()

    class RecipeService:
        def __init__(self, _session) -> None:
            pass

        async def category_from_caption(self, _caption: str):
            return SimpleNamespace(id=1, title="Dinner")

    class Storage:
        def __init__(self, *_args) -> None:
            pass

        async def save_from_message(self, _message):
            return SimpleNamespace(suffix=".jpg")

    class Executor:
        async def extract(self, _paths, deadline):
            if isinstance(failure, OCRTimeout):
                raise failure
            return "text"

    class DraftServiceMustNotRun:
        def __init__(self, _session) -> None:
            raise AssertionError("draft service must not be entered on upload/OCR failure")

    async def validate(*_args, **_kwargs):
        if isinstance(failure, UploadRejected):
            raise failure
        return None

    monkeypatch.setattr(upload, "session_maker", lambda: _SessionContext())
    monkeypatch.setattr(upload, "RecipeService", RecipeService)
    monkeypatch.setattr(upload, "FileStorage", Storage)
    monkeypatch.setattr(upload, "_validate_saved_upload", validate)
    monkeypatch.setattr(upload, "OCR_EXECUTOR", Executor())
    monkeypatch.setattr(upload, "DraftService", DraftServiceMustNotRun)

    await upload._process_upload_messages([UploadMessage()], "", state, 3, 7)

    assert state.data == active_data
    assert state.current_state == "reviewing-draft-b"


@pytest.mark.asyncio
async def test_old_callback_saves_bound_draft_a_not_current_fsm_draft_b(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    saved: list[tuple[str, int, int]] = []

    class _DraftService:
        def __init__(self, session) -> None:
            pass

        async def get_reviewing_draft(self, draft_id: str, family_id: int, user_id: int):
            return SimpleNamespace(id=draft_id)

        async def save_draft(self, draft_id: str, family_id: int, user_id: int):
            saved.append((draft_id, family_id, user_id))
            return SimpleNamespace(
                id=101,
                title="Draft A",
                number_in_category=1,
                category=SimpleNamespace(title="Breakfast"),
            )

    monkeypatch.setattr(upload, "session_maker", lambda: _SessionContext())
    monkeypatch.setattr(upload, "DraftService", _DraftService, raising=False)
    monkeypatch.setattr(upload, "RecipeService", _LegacyRecipeService)
    state = _State()
    message = _Message()
    call = SimpleNamespace(data="upload:save:draft_A_token", message=message)

    await upload.save_draft(call, state, family_id=3, db_user_id=7)

    assert saved == [("draft_A_token", 3, 7)]
    assert any("Draft A" in text for text in message.edits)
    assert all("Draft B" not in text for text in message.edits)
    assert state.cleared is False


def test_upload_callbacks_bind_compact_draft_token_within_telegram_limit() -> None:
    token = "A" * 22

    keyboard = upload_draft_keyboard(token)
    callback_data = [
        button.callback_data
        for row in keyboard.inline_keyboard
        for button in row
    ]

    assert len(callback_data) == 5
    assert all(data is not None and data.endswith(f":{token}") for data in callback_data)
    assert all(len(data.encode("utf-8")) <= 64 for data in callback_data if data is not None)


@pytest.mark.asyncio
async def test_replacing_draft_removes_previous_message_keyboard() -> None:
    edits: list[dict] = []

    async def edit_message_reply_markup(**kwargs) -> None:
        edits.append(kwargs)

    message = _Message()
    message.bot.edit_message_reply_markup = edit_message_reply_markup
    state = _State(
        {
            "draft_id": "B" * 22,
            "draft_message_chat_id": 17,
            "draft_message_id": 29,
        }
    )

    await upload._disable_stored_draft_keyboard(message, state)

    assert edits == [{"chat_id": 17, "message_id": 29, "reply_markup": None}]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("action", "handler"),
    [
        ("title", upload.request_draft_title),
        ("items", upload.request_draft_ingredients),
        ("steps", upload.request_draft_steps),
    ],
)
async def test_stale_edit_callback_preserves_active_draft_context(
    monkeypatch: pytest.MonkeyPatch,
    action: str,
    handler,
) -> None:
    class _DraftService:
        def __init__(self, session) -> None:
            pass

        async def get_reviewing_draft(self, draft_id: str, family_id: int, user_id: int):
            return SimpleNamespace(
                id=draft_id,
                payload={
                    "parsed_recipe": {
                        "title": "Draft A",
                        "ingredients": [],
                        "steps": [],
                    }
                },
            )

    active_data = {
        "draft_id": "draft_B_token",
        "parsed_recipe": {
            "title": "Draft B",
            "ingredients": ["B ingredient"],
            "steps": ["B step"],
        },
        "draft_message_chat_id": 17,
        "draft_message_id": 29,
    }
    state = _State(dict(active_data))
    message = _Message()
    call = SimpleNamespace(data=f"upload:{action}:draft_A_token", message=message)

    monkeypatch.setattr(upload, "session_maker", lambda: _SessionContext())
    monkeypatch.setattr(upload, "DraftService", _DraftService)
    monkeypatch.setattr(upload, "RecipeService", _LegacyRecipeService)

    await handler(call, state, family_id=3, db_user_id=7)

    assert state.data == active_data
    assert state.current_state == "reviewing-draft-b"
    assert len(message.edit_calls) == 1
    assert message.edit_calls[0][1]["reply_markup"] is None
