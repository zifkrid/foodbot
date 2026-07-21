import json
import logging
import re
from contextlib import AbstractAsyncContextManager
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.bot.handlers import upload
from app.observability import (
    OperationalMiddleware,
    PublicError,
    current_correlation_id,
    metric_registry,
    record_event,
    reset_correlation_id,
    set_correlation_id,
)
from app.schemas.recipe import ParsedRecipe
from app.services.file_storage import UploadHandle
from app.services.ocr_executor import OCRUnavailable
from app.services.upload_policy import UploadRejected


class _SessionContext(AbstractAsyncContextManager):
    async def __aenter__(self):
        return object()

    async def __aexit__(self, exc_type, exc, tb):
        return None


class _State:
    async def get_data(self) -> dict:
        return {}

    async def set_state(self, _state) -> None:
        return None

    async def update_data(self, **_kwargs) -> None:
        return None


@pytest.mark.asyncio
async def test_boundary_maps_unhandled_failure_without_logging_pii(
    caplog: pytest.LogCaptureFixture,
) -> None:
    secrets = (
        "token-123-secret",
        "OCR text: private family recipe",
        "Ivan Petrov",
        r"C:\private\uploads\recipe.jpg",
        "provider said raw failure",
    )
    answers: list[str] = []

    async def answer(text: str, **_kwargs) -> None:
        answers.append(text)

    async def handler(_event, data):
        assert re.fullmatch(r"[0-9a-f]{32}", data["correlation_id"])
        raise RuntimeError(" | ".join(secrets))

    caplog.set_level(logging.INFO)
    middleware = OperationalMiddleware()
    await middleware(handler, SimpleNamespace(answer=answer), {})

    assert len(answers) == 1
    assert "Код обращения:" in answers[0]
    assert all(secret not in answers[0] for secret in secrets)
    metric_payloads = [
        json.loads(record.getMessage())
        for record in caplog.records
        if record.name == "foodbot.metrics"
    ]
    payload = metric_payloads[-1]
    assert set(payload) == {
        "correlation_id",
        "operation",
        "duration",
        "outcome",
        "error_code",
    }
    assert payload["error_code"] == "internal_error"
    protected = [record for record in caplog.records if record.name == "foodbot.protected"][-1]
    protected_payload = json.loads(protected.getMessage())
    assert protected_payload["exception_type"] == "RuntimeError"
    assert all(secret not in record.getMessage() for record in caplog.records for secret in secrets)
    assert all(record.exc_info is None for record in caplog.records)


@pytest.mark.asyncio
async def test_boundary_preserves_stable_public_error() -> None:
    answers: list[str] = []

    async def answer(text: str, **_kwargs) -> None:
        answers.append(text)

    async def handler(_event, _data):
        raise PublicError("db_busy", "База временно занята.", retryable=True)

    await OperationalMiddleware()(handler, SimpleNamespace(answer=answer), {})

    assert answers[0].startswith("База временно занята.")
    assert "db_busy" not in answers[0]
    assert "Код обращения:" in answers[0]


@pytest.mark.asyncio
async def test_callback_failure_sends_message_and_acknowledges_spinner() -> None:
    sent: list[str] = []
    acknowledgements: list[tuple[tuple, dict]] = []

    async def message_answer(text: str, **_kwargs) -> None:
        sent.append(text)

    async def callback_answer(*args, **kwargs) -> None:
        acknowledgements.append((args, kwargs))

    callback = SimpleNamespace(
        message=SimpleNamespace(answer=message_answer), answer=callback_answer
    )
    event = SimpleNamespace(callback_query=callback)

    async def handler(_event, _data):
        raise RuntimeError("raw callback secret")

    await OperationalMiddleware()(handler, event, {})

    assert len(sent) == 1
    assert "Код обращения:" in sent[0]
    assert acknowledgements == [((), {})]
    assert "raw callback secret" not in sent[0]


@pytest.mark.asyncio
async def test_inaccessible_callback_failure_uses_bounded_alert() -> None:
    acknowledgements: list[tuple[tuple, dict]] = []

    async def callback_answer(*args, **kwargs) -> None:
        acknowledgements.append((args, kwargs))

    callback = SimpleNamespace(message=None, answer=callback_answer)

    async def handler(_event, _data):
        raise PublicError("callback_failed", "X" * 300, retryable=True)

    await OperationalMiddleware()(
        handler, SimpleNamespace(callback_query=callback), {}
    )

    assert len(acknowledgements) == 1
    args, kwargs = acknowledgements[0]
    assert "Код обращения:" in args[0]
    assert len(args[0]) <= 200
    assert kwargs == {"show_alert": True}


@pytest.mark.asyncio
async def test_callback_response_failures_are_controlled_and_restore_context(
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret = "telegram raw token secret"

    async def fail(*_args, **_kwargs) -> None:
        raise RuntimeError(secret)

    callback = SimpleNamespace(message=SimpleNamespace(answer=fail), answer=fail)

    async def handler(_event, _data):
        raise RuntimeError("handler raw secret")

    caplog.set_level(logging.INFO)
    token = set_correlation_id("f" * 32)
    try:
        await OperationalMiddleware()(
            handler, SimpleNamespace(callback_query=callback), {}
        )
        assert current_correlation_id() == "f" * 32
    finally:
        reset_correlation_id(token)

    protected = [
        json.loads(record.getMessage())
        for record in caplog.records
        if record.name == "foodbot.protected"
    ]
    assert protected[-1]["error_code"] == "telegram_failure"
    assert all(secret not in record.getMessage() for record in caplog.records)


def test_metric_registry_is_bounded_and_has_fixed_event_schema() -> None:
    metric_registry.clear()
    for index in range(metric_registry.capacity + 3):
        record_event(
            correlation_id=f"{index:032x}",
            operation="upload",
            duration=0.25,
            outcome="success",
            error_code="none",
        )

    snapshot = metric_registry.snapshot()
    assert len(snapshot) == metric_registry.capacity
    assert set(snapshot[-1]) == {
        "correlation_id",
        "operation",
        "duration",
        "outcome",
        "error_code",
    }


@pytest.mark.asyncio
async def test_real_download_partial_failure_leaves_no_debris_and_finishes_status(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    upload_dir = tmp_path / "uploads"
    status = SimpleNamespace(edits=[])

    async def edit_text(text: str, **_kwargs) -> None:
        status.edits.append(text)

    status.edit_text = edit_text
    answers: list[str] = []

    class Bot:
        async def get_file(self, _file_id):
            return SimpleNamespace(file_path="remote/file.jpg")

        async def download_file(self, _path, destination, **_kwargs):
            destination.write(b"partial-private-bytes")
            raise RuntimeError("download provider raw secret")

    class Message:
        document = SimpleNamespace(
            file_name="recipe.jpg",
            mime_type="image/jpeg",
            file_size=100,
            file_id="file-id",
        )
        photo = None
        bot = Bot()

        async def answer(self, text: str, **_kwargs):
            answers.append(text)
            return status

    class RecipeService:
        def __init__(self, _session) -> None:
            pass

        async def category_from_caption(self, _caption: str):
            return SimpleNamespace(id=1)

    monkeypatch.setattr(upload, "session_maker", lambda: _SessionContext())
    monkeypatch.setattr(upload, "RecipeService", RecipeService)
    monkeypatch.setattr(upload.settings, "upload_dir", upload_dir)

    await upload._process_upload_messages([Message()], "#dinner", _State(), 3, 7)

    assert len(answers) == 1
    assert status.edits and "Код обращения:" in status.edits[-1]
    assert "download provider raw secret" not in status.edits[-1]
    assert list(upload_dir.rglob("*.*")) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["download", "ocr", "db"])
async def test_upload_fault_finishes_status_and_schedules_cleanup(
    monkeypatch: pytest.MonkeyPatch,
    stage: str,
) -> None:
    handle = UploadHandle("a" * 32, ".jpg", Path("quarantine.jpg"), Path("source.jpg"))
    cleanup_calls: list[list[UploadHandle]] = []

    class Status:
        chat = SimpleNamespace(id=1)
        message_id = 2

        def __init__(self) -> None:
            self.edits: list[str] = []

        async def edit_text(self, text: str, **_kwargs) -> None:
            self.edits.append(text)

    status = Status()

    class Message:
        async def answer(self, _text: str, **_kwargs):
            return status

    class RecipeService:
        def __init__(self, _session) -> None:
            pass

        async def category_from_caption(self, _caption: str):
            return SimpleNamespace(id=1, title="Dinner")

        def parsed_recipe_to_data(self, parsed) -> dict:
            return parsed.model_dump()

        def format_parsed_recipe_draft(self, _category, _parsed) -> str:
            return "draft"

    class Executor:
        async def extract(self, _paths, deadline):
            if stage == "ocr":
                raise OCRUnavailable("OCR text: secret")
            return "OCR text: family secret"

    class DraftService:
        def __init__(self, _session) -> None:
            pass

        async def create_draft(self, **_kwargs):
            if stage == "db":
                raise RuntimeError("database path secret")
            return SimpleNamespace(id="b" * 22)

    async def save(_storage, _message):
        return handle

    async def validate(*_args, **_kwargs):
        if stage == "download":
            raise UploadRejected("token-123")

    async def cleanup(_storage, handles):
        cleanup_calls.append(list(handles))

    monkeypatch.setattr(upload, "session_maker", lambda: _SessionContext())
    monkeypatch.setattr(upload, "RecipeService", RecipeService)
    monkeypatch.setattr(upload, "DraftService", DraftService)
    monkeypatch.setattr(upload, "FileStorage", lambda *_args: SimpleNamespace(upload_dir=Path(".")))
    monkeypatch.setattr(upload, "_save_quarantined", save)
    monkeypatch.setattr(upload, "_validate_saved_upload", validate)
    monkeypatch.setattr(upload, "_schedule_incomplete_uploads", cleanup)
    monkeypatch.setattr(upload, "OCR_EXECUTOR", Executor())
    monkeypatch.setattr(
        upload,
        "RecipeParser",
        lambda: SimpleNamespace(parse=lambda _text: ParsedRecipe(title="Soup", ingredients=[], steps=[])),
    )
    monkeypatch.setattr(upload.settings, "use_llm_parser", False)

    await upload._process_upload_messages([Message()], "#dinner", _State(), 3, 7)

    assert cleanup_calls == [[handle]]
    assert status.edits
    assert "Код обращения:" in status.edits[-1]
    assert "secret" not in status.edits[-1]


@pytest.mark.asyncio
async def test_llm_fallback_warning_is_stable_and_observable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    warning = upload.LLM_FALLBACK_WARNING

    assert "{" not in warning
    assert "локальный парсер" in warning.lower()

    metric_registry.clear()
    upload.record_llm_fallback(RuntimeError("provider raw secret"), started_at=0.0)
    event = metric_registry.snapshot()[-1]
    assert event["operation"] == "fallback"
    assert event["outcome"] == "fallback"
    assert event["error_code"] == "llm_unavailable"


@pytest.mark.asyncio
async def test_llm_failure_in_upload_persists_local_fallback_without_cleanup(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    handle = UploadHandle("c" * 32, ".jpg", Path("q.jpg"), Path("s.jpg"))
    cleanup_calls: list[list[UploadHandle]] = []
    persisted: list[dict] = []
    status = SimpleNamespace(edits=[], chat=SimpleNamespace(id=1), message_id=2)

    async def edit_text(text: str, **_kwargs) -> None:
        status.edits.append(text)

    status.edit_text = edit_text

    class Message:
        bot = None

        async def answer(self, _text: str, **_kwargs):
            return status

    class RecipeService:
        def __init__(self, _session) -> None:
            pass

        async def category_from_caption(self, _caption):
            return SimpleNamespace(id=1, title="Dinner")

        def parsed_recipe_to_data(self, parsed):
            return parsed.model_dump()

        def format_parsed_recipe_draft(self, _category, parsed):
            return parsed.title

    class DraftService:
        def __init__(self, _session) -> None:
            pass

        async def create_draft(self, **kwargs):
            persisted.append(kwargs["payload"])
            return SimpleNamespace(id="d" * 22)

    class Executor:
        async def extract(self, _paths, deadline):
            return "private OCR family text"

    class FailingLLM:
        async def parse(self, _text):
            raise RuntimeError("provider raw secret")

    async def save(*_args):
        return handle

    async def noop(*_args, **_kwargs):
        return None

    async def cleanup(_storage, handles):
        cleanup_calls.append(list(handles))

    caplog.set_level(logging.INFO)
    metric_registry.clear()
    monkeypatch.setattr(upload, "session_maker", lambda: _SessionContext())
    monkeypatch.setattr(upload, "RecipeService", RecipeService)
    monkeypatch.setattr(upload, "DraftService", DraftService)
    monkeypatch.setattr(upload, "FileStorage", lambda *_args: SimpleNamespace(upload_dir=Path(".")))
    monkeypatch.setattr(upload, "_save_quarantined", save)
    monkeypatch.setattr(upload, "_validate_saved_upload", noop)
    monkeypatch.setattr(upload, "_schedule_incomplete_uploads", cleanup)
    monkeypatch.setattr(upload, "OCR_EXECUTOR", Executor())
    monkeypatch.setattr(upload, "LLMRecipeParser", FailingLLM)
    monkeypatch.setattr(
        upload,
        "RecipeParser",
        lambda: SimpleNamespace(
            parse=lambda _text: ParsedRecipe(title="Local soup", ingredients=[], steps=[])
        ),
    )
    monkeypatch.setattr(upload.settings, "use_llm_parser", True)

    await upload._process_upload_messages([Message()], "#dinner", _State(), 3, 7)

    assert persisted and cleanup_calls == []
    assert "Local soup" in status.edits[-1]
    assert upload.LLM_FALLBACK_WARNING in status.edits[-1]
    assert "Код обращения:" in status.edits[-1]
    assert "provider raw secret" not in status.edits[-1]
    fallback = [event for event in metric_registry.snapshot() if event["operation"] == "fallback"][-1]
    protected = [
        json.loads(record.getMessage())
        for record in caplog.records
        if record.name == "foodbot.protected"
    ][-1]
    assert fallback["correlation_id"] == protected["correlation_id"]


@pytest.mark.asyncio
async def test_telegram_status_failure_falls_back_once_and_cleans_handle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    handle = UploadHandle("e" * 32, ".jpg", Path("q.jpg"), Path("s.jpg"))
    fallback_answers: list[str] = []
    cleanup_calls: list[list[UploadHandle]] = []

    class Status:
        async def edit_text(self, *_args, **_kwargs):
            raise RuntimeError("telegram edit raw secret")

    status = Status()

    class Message:
        async def answer(self, text: str, **_kwargs):
            if not fallback_answers:
                fallback_answers.append("status-created")
                return status
            fallback_answers.append(text)
            return None

    class RecipeService:
        def __init__(self, _session):
            pass

        async def category_from_caption(self, _caption):
            return SimpleNamespace(id=1)

    async def save(*_args):
        return handle

    async def validate(*_args, **_kwargs):
        return None

    async def cleanup(_storage, handles):
        cleanup_calls.append(list(handles))

    monkeypatch.setattr(upload, "session_maker", lambda: _SessionContext())
    monkeypatch.setattr(upload, "RecipeService", RecipeService)
    monkeypatch.setattr(upload, "FileStorage", lambda *_args: SimpleNamespace(upload_dir=Path(".")))
    monkeypatch.setattr(upload, "_save_quarantined", save)
    monkeypatch.setattr(upload, "_validate_saved_upload", validate)
    monkeypatch.setattr(upload, "_schedule_incomplete_uploads", cleanup)

    await upload._process_upload_messages([Message()], "#dinner", _State(), 3, 7)

    assert len(fallback_answers) == 2
    assert "Код обращения:" in fallback_answers[-1]
    assert "telegram edit raw secret" not in fallback_answers[-1]
    assert cleanup_calls == [[handle]]


@pytest.mark.asyncio
async def test_upload_response_failures_reach_protected_middleware_and_cleanup(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    handle = UploadHandle("f" * 32, ".jpg", Path("q.jpg"), Path("s.jpg"))
    cleanup_calls: list[list[UploadHandle]] = []
    answer_calls = 0

    class Status:
        async def edit_text(self, *_args, **_kwargs):
            raise RuntimeError("telegram edit raw secret")

    class Message:
        async def answer(self, _text: str, **_kwargs):
            nonlocal answer_calls
            answer_calls += 1
            if answer_calls == 1:
                return Status()
            raise RuntimeError("telegram answer raw secret")

    message = Message()

    class RecipeService:
        def __init__(self, _session):
            pass

        async def category_from_caption(self, _caption):
            return SimpleNamespace(id=1)

    async def save(*_args):
        return handle

    async def validate(*_args, **_kwargs):
        return None

    async def cleanup(_storage, handles):
        cleanup_calls.append(list(handles))

    monkeypatch.setattr(upload, "session_maker", lambda: _SessionContext())
    monkeypatch.setattr(upload, "RecipeService", RecipeService)
    monkeypatch.setattr(upload, "FileStorage", lambda *_args: SimpleNamespace(upload_dir=Path(".")))
    monkeypatch.setattr(upload, "_save_quarantined", save)
    monkeypatch.setattr(upload, "_validate_saved_upload", validate)
    monkeypatch.setattr(upload, "_schedule_incomplete_uploads", cleanup)
    caplog.set_level(logging.INFO)

    async def handler(_event, _data):
        await upload._process_upload_messages([message], "#dinner", _State(), 3, 7)

    await OperationalMiddleware()(handler, message, {})

    assert answer_calls == 3
    assert cleanup_calls == [[handle]]
    protected = [
        json.loads(record.getMessage())
        for record in caplog.records
        if record.name == "foodbot.protected"
    ]
    assert protected[-1]["error_code"] == "telegram_failure"
    assert all(
        "telegram edit raw secret" not in record.getMessage()
        and "telegram answer raw secret" not in record.getMessage()
        for record in caplog.records
    )
