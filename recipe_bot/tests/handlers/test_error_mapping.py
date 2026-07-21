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
    metric_registry,
    record_event,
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
