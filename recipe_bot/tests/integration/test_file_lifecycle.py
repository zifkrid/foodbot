from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.bot.handlers import delete as delete_handler
from app.bot.handlers import upload
from app.services.file_cleanup_service import FileCleanupService
from app.services.file_storage import FileStorage


class _Bot:
    def __init__(self, content: bytes) -> None:
        self.content = content

    async def get_file(self, _file_id: str):
        return SimpleNamespace(file_path="remote/file")

    async def download_file(self, _path: str, destination, **_kwargs) -> None:
        destination.write(self.content)


def _message(content: bytes = b"jpeg"):
    return SimpleNamespace(
        document=SimpleNamespace(
            file_name="recipe.jpg",
            mime_type="image/jpeg",
            file_size=len(content),
            file_id="id",
        ),
        photo=None,
        bot=_Bot(content),
    )


@pytest.mark.asyncio
async def test_quarantine_handle_has_stable_final_path_and_persistent_owner_record(
    tmp_path: Path,
) -> None:
    storage = FileStorage(tmp_path, max_size_bytes=100)

    handle = await storage.save_quarantined(_message())

    assert handle.quarantine_path.read_bytes() == b"jpeg"
    assert handle.final_path == tmp_path / "sources" / f"{handle.source_id}.jpg"
    assert not handle.final_path.exists()
    assert storage.handle_from_data(handle.to_data()) == handle
    marker = json.loads((tmp_path / "lifecycle" / f"{handle.source_id}.json").read_text())
    assert marker["status"] == "quarantined"
    assert marker["source_id"] == handle.source_id


@pytest.mark.asyncio
async def test_partial_album_and_disk_failure_leave_every_created_file_cleanup_eligible(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    storage = FileStorage(tmp_path, max_size_bytes=100)
    first = await storage.save_quarantined(_message(b"first"))
    cleanup = FileCleanupService(tmp_path, default_grace=timedelta(0))
    cleanup.schedule_cleanup(first.source_id, "partial-album")

    original_replace = os.replace

    def fail_download_publish(source, destination):
        if Path(destination).parent.name == "quarantine":
            raise OSError(28, "disk full")
        return original_replace(source, destination)

    monkeypatch.setattr(os, "replace", fail_download_publish)
    with pytest.raises(OSError, match="disk full"):
        await storage.save_quarantined(_message(b"second"))

    assert cleanup.scan_orphans(max_age=timedelta(0), dry_run=True) == [first.source_id]
    assert not list(tmp_path.rglob("*.part"))


@pytest.mark.asyncio
async def test_promote_is_idempotent_and_recoverable_after_marker_write_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    storage = FileStorage(tmp_path, max_size_bytes=100)
    handle = await storage.save_quarantined(_message())
    original_write = storage._write_record
    calls = 0

    def fail_once(record):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise OSError(28, "metadata disk full")
        return original_write(record)

    monkeypatch.setattr(storage, "_write_record", fail_once)
    with pytest.raises(OSError, match="metadata disk full"):
        storage.promote(handle, recipe_id=42)

    assert handle.quarantine_path.read_bytes() == b"jpeg"
    stored = storage.promote(handle, recipe_id=42)
    assert stored.path == handle.final_path
    assert stored.recipe_id == 42
    assert storage.promote(handle, recipe_id=42) == stored


@pytest.mark.asyncio
async def test_cleanup_dry_run_respects_age_then_removes_expired_quarantine(
    tmp_path: Path,
) -> None:
    storage = FileStorage(tmp_path, max_size_bytes=100)
    handle = await storage.save_quarantined(_message())
    old = datetime.now(UTC) - timedelta(days=2)
    record_path = tmp_path / "lifecycle" / f"{handle.source_id}.json"
    record = json.loads(record_path.read_text())
    record["created_at"] = old.isoformat()
    record_path.write_text(json.dumps(record))
    cleanup = FileCleanupService(tmp_path)

    assert cleanup.scan_orphans(max_age=timedelta(days=3), dry_run=True, active_sources={}) == []
    assert cleanup.scan_orphans(max_age=timedelta(days=1), dry_run=True, active_sources={}) == [handle.source_id]
    assert handle.quarantine_path.exists()
    assert cleanup.scan_orphans(max_age=timedelta(days=1), dry_run=False, active_sources={}) == [handle.source_id]
    assert not handle.quarantine_path.exists()
    assert not record_path.exists()


@pytest.mark.asyncio
async def test_cancel_error_and_delete_retention_are_explicit(tmp_path: Path) -> None:
    storage = FileStorage(tmp_path, max_size_bytes=100)
    cancel = await storage.save_quarantined(_message(b"cancel"))
    error = await storage.save_quarantined(_message(b"error"))
    deleted = await storage.save_quarantined(_message(b"deleted"))
    storage.promote(deleted, recipe_id=7)
    now = datetime.now(UTC)
    cleanup = FileCleanupService(tmp_path, default_grace=timedelta(0))

    cleanup.schedule_cleanup(cancel.source_id, "draft-cancelled", now=now)
    cleanup.schedule_cleanup(error.source_id, "ocr-error", now=now)
    cleanup.schedule_cleanup(
        deleted.source_id,
        "recipe-deleted",
        grace=timedelta(days=7),
        now=now,
    )

    assert set(cleanup.scan_orphans(max_age=timedelta(0), dry_run=True, now=now)) == {
        cancel.source_id,
        error.source_id,
    }
    assert set(cleanup.scan_orphans(
        max_age=timedelta(0), dry_run=True, now=now + timedelta(days=8)
    )) == {cancel.source_id, error.source_id, deleted.source_id}


def test_upload_handle_rejects_tampered_source_id(tmp_path: Path) -> None:
    storage = FileStorage(tmp_path, max_size_bytes=100)

    with pytest.raises(ValueError, match="source"):
        storage.handle_from_data({"source_id": "../escape", "suffix": ".jpg"})


class _SessionContext:
    def __init__(self, events: list[str] | None = None) -> None:
        self.events = events

    async def __aenter__(self):
        return object()

    async def __aexit__(self, exc_type, exc, tb):
        if self.events is not None:
            self.events.append("session-exit")


class _State:
    def __init__(self, draft_id: str = "draft") -> None:
        self.data = {"draft_id": draft_id}
        self.cleared = False

    async def get_data(self):
        return self.data

    async def clear(self):
        self.cleared = True


class _CallbackMessage:
    def __init__(self) -> None:
        self.edits: list[dict] = []
        self.answers: list[str] = []

    async def edit_text(self, text: str, **kwargs) -> None:
        self.edits.append({"text": text, **kwargs})

    async def answer(self, text: str, **_kwargs) -> None:
        self.answers.append(text)


@pytest.mark.asyncio
async def test_save_handler_commits_before_promoting_and_retries_partial_album(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[str] = []
    attempts = {"a": 0, "b": 0}
    draft = SimpleNamespace(
        payload={
            "source_handles": [
                {"source_id": "a", "suffix": ".jpg"},
                {"source_id": "b", "suffix": ".jpg"},
            ]
        }
    )
    recipe = SimpleNamespace(
        id=9,
        title="Soup",
        number_in_category=1,
        category=SimpleNamespace(title="Dinner"),
    )

    class DraftService:
        def __init__(self, _session) -> None:
            pass

        async def get_owned_draft(self, **_kwargs):
            return draft

        async def get_reviewing_draft(self, **_kwargs):
            return draft

        async def save_draft(self, **_kwargs):
            events.append("save-returned")
            return recipe

    class Storage:
        def __init__(self, *_args) -> None:
            pass

        def handle_from_data(self, item):
            return SimpleNamespace(source_id=item["source_id"])

        def handles_from_payload(self, payload):
            return [self.handle_from_data(item) for item in payload["source_handles"]]

        def acquire_lifecycle_lock(self):
            return SimpleNamespace(release=lambda: None)

        def request_promotion(self, handle):
            events.append(f"request-{handle.source_id}")

        def promote(self, handle, recipe_id):
            events.append(f"promote-{handle.source_id}")
            assert "session-exit" in events
            assert recipe_id == 9
            attempts[handle.source_id] += 1
            if handle.source_id == "b" and attempts["b"] == 1:
                raise OSError(28, "disk full")

    monkeypatch.setattr(upload, "DraftService", DraftService)
    monkeypatch.setattr(upload, "FileStorage", Storage)
    monkeypatch.setattr(upload, "session_maker", lambda: _SessionContext(events))
    state = _State()
    message = _CallbackMessage()
    call = SimpleNamespace(data="upload:save:draft", message=message)

    await upload.save_draft(call, state, family_id=1, db_user_id=2)
    assert not state.cleared
    assert message.edits[-1]["reply_markup"] is not None

    await upload.save_draft(call, state, family_id=1, db_user_id=2)
    assert state.cleared
    assert attempts == {"a": 2, "b": 2}


@pytest.mark.asyncio
async def test_first_file_validation_failure_schedules_quarantine_cleanup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class RecipeService:
        def __init__(self, _session) -> None:
            pass

        async def category_from_caption(self, _caption):
            return SimpleNamespace(id=1)

    class Status:
        chat = SimpleNamespace(id=1)
        message_id = 1

        async def edit_text(self, *_args, **_kwargs):
            pass

    class Message:
        document = _message().document
        photo = None
        caption = ""
        bot = _Bot(b"jpeg")

        def __init__(self) -> None:
            self.answers: list[str] = []

        async def answer(self, text, **_kwargs):
            self.answers.append(text)
            return Status()

    async def reject(*_args, **_kwargs):
        from app.services.upload_policy import UploadRejected

        raise UploadRejected("bad")

    monkeypatch.setattr(upload.settings, "upload_dir", tmp_path)
    monkeypatch.setattr(upload, "RecipeService", RecipeService)
    monkeypatch.setattr(upload, "session_maker", lambda: _SessionContext())
    monkeypatch.setattr(upload, "_validate_saved_upload", reject)

    await upload._process_upload_messages([Message()], "", SimpleNamespace(), 1, 2)

    records = list((tmp_path / "lifecycle").glob("*.json"))
    assert len(records) == 1
    assert json.loads(records[0].read_text())["status"] == "cleanup_pending"


@pytest.mark.asyncio
async def test_disk_full_upload_is_mapped_without_leaking_details(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class RecipeService:
        def __init__(self, _session) -> None:
            pass

        async def category_from_caption(self, _caption):
            return SimpleNamespace(id=1)

    class Storage:
        def __init__(self, *_args) -> None:
            pass

        async def save_quarantined(self, _message):
            raise OSError(28, "secret-volume-name disk full")

    class Status:
        async def edit_text(self, *_args, **_kwargs):
            pass

    class Message:
        caption = ""

        def __init__(self) -> None:
            self.answers: list[str] = []

        async def answer(self, text, **_kwargs):
            self.answers.append(text)
            return Status()

    message = Message()
    monkeypatch.setattr(upload, "RecipeService", RecipeService)
    monkeypatch.setattr(upload, "FileStorage", Storage)
    monkeypatch.setattr(upload, "session_maker", lambda: _SessionContext())

    await upload._process_upload_messages([message], "", SimpleNamespace(), 1, 2)

    assert message.answers
    assert all("secret-volume-name" not in text for text in message.answers)


def test_delete_source_parser_ignores_legacy_and_outside_paths(tmp_path: Path) -> None:
    cleanup = FileCleanupService(tmp_path)
    managed = tmp_path / "sources" / ("a" * 32 + ".jpg")
    outside = tmp_path.parent / "sources" / ("b" * 32 + ".jpg")

    assert cleanup.source_ids_from_paths(
        "\n".join([str(managed), str(outside), "legacy.jpg", str(tmp_path / "sources" / "../escape.jpg")])
    ) == ["a" * 32]


@pytest.mark.asyncio
async def test_active_owner_reconciliation_recovers_failed_delete_schedule(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    storage = FileStorage(tmp_path, max_size_bytes=100)
    handle = await storage.save_quarantined(_message())
    storage.promote(handle, recipe_id=7)
    cleanup = FileCleanupService(tmp_path)

    original_write_record = cleanup.storage._write_record
    original_write = cleanup.storage._write_record
    monkeypatch.setattr(cleanup.storage, "_write_record", lambda _record: (_ for _ in ()).throw(OSError("full")))
    with pytest.raises(OSError):
        cleanup.schedule_cleanup(handle.source_id, "recipe-deleted")
    monkeypatch.setattr(cleanup.storage, "_write_record", original_write)
    monkeypatch.setattr(cleanup.storage, "_write_record", original_write_record)

    assert cleanup.scan_orphans(max_age=timedelta(0), dry_run=True) == []
    detected = cleanup.scan_orphans(
        max_age=timedelta(0),
        dry_run=False,
        now=datetime.now(UTC) + timedelta(days=8),
        active_sources={},
    )
    assert detected == [handle.source_id]
    assert cleanup.storage._read_record(handle.source_id)["status"] == "orphaned"


@pytest.mark.asyncio
async def test_cancel_handler_schedules_all_draft_sources(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    storage = FileStorage(tmp_path, max_size_bytes=100)
    handles = [
        await storage.save_quarantined(_message(b"one")),
        await storage.save_quarantined(_message(b"two")),
    ]
    persisted = SimpleNamespace(payload={"source_handles": [item.to_data() for item in handles]})

    class DraftService:
        def __init__(self, _session) -> None:
            pass

        async def get_reviewing_draft(self, **_kwargs):
            return persisted

        async def cancel_draft(self, **_kwargs):
            return True

    monkeypatch.setattr(upload.settings, "upload_dir", tmp_path)
    monkeypatch.setattr(upload, "DraftService", DraftService)
    monkeypatch.setattr(upload, "session_maker", lambda: _SessionContext())
    state = _State()
    message = _CallbackMessage()
    call = SimpleNamespace(data="upload:cancel:draft", message=message)

    await upload.cancel_draft(call, state, family_id=1, db_user_id=2)

    assert state.cleared
    for handle in handles:
        record = json.loads((tmp_path / "lifecycle" / f"{handle.source_id}.json").read_text())
        assert record["status"] == "cleanup_pending"
        assert record["cleanup_reason"] == "draft-cancelled"


@pytest.mark.asyncio
async def test_second_album_file_failure_schedules_first_and_never_creates_draft(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_storage = FileStorage(tmp_path, max_size_bytes=100)
    first = await real_storage.save_quarantined(_message(b"first"))

    class Storage:
        calls = 0

        def __init__(self, *_args) -> None:
            self.upload_dir = tmp_path

        async def save_quarantined(self, _message):
            Storage.calls += 1
            if Storage.calls == 1:
                return first
            raise OSError(28, "disk full")

    class RecipeService:
        def __init__(self, _session) -> None:
            pass

        async def category_from_caption(self, _caption):
            return SimpleNamespace(id=1)

    class DraftServiceMustNotRun:
        def __init__(self, _session) -> None:
            raise AssertionError("partial album must not create a draft")

    class Status:
        async def edit_text(self, *_args, **_kwargs):
            pass

    class Message:
        caption = ""

        def __init__(self) -> None:
            self.answers: list[str] = []

        async def answer(self, text, **_kwargs):
            self.answers.append(text)
            return Status()

    async def valid(*_args, **_kwargs):
        return None

    messages = [Message(), Message()]
    monkeypatch.setattr(upload.settings, "upload_dir", tmp_path)
    monkeypatch.setattr(upload, "FileStorage", Storage)
    monkeypatch.setattr(upload, "RecipeService", RecipeService)
    monkeypatch.setattr(upload, "DraftService", DraftServiceMustNotRun)
    monkeypatch.setattr(upload, "session_maker", lambda: _SessionContext())
    monkeypatch.setattr(upload, "_validate_saved_upload", valid)

    await upload._process_upload_messages(messages, "", SimpleNamespace(), 1, 2)

    record = json.loads((tmp_path / "lifecycle" / f"{first.source_id}.json").read_text())
    assert record["status"] == "cleanup_pending"
    assert record["cleanup_reason"] == "upload-failed-or-incomplete"


@pytest.mark.asyncio
async def test_recipe_delete_handler_schedules_managed_source_with_grace(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    storage = FileStorage(tmp_path, max_size_bytes=100)
    handle = await storage.save_quarantined(_message())
    storage.promote(handle, recipe_id=7)
    recipe = SimpleNamespace(
        id=7,
        title="Soup",
        number_in_category=1,
        category=SimpleNamespace(title="Dinner"),
        source_file_path=str(handle.final_path),
    )

    class RecipeService:
        def __init__(self, _session) -> None:
            pass

        async def delete_recipe_by_id(self, family_id, recipe_id):
            assert (family_id, recipe_id) == (3, 7)
            return recipe

        async def get_recipe(self, family_id, recipe_id):
            assert (family_id, recipe_id) == (3, 7)
            return recipe

    monkeypatch.setattr(delete_handler.settings, "upload_dir", tmp_path)
    monkeypatch.setattr(delete_handler.settings, "source_delete_retention_days", 7)
    monkeypatch.setattr(delete_handler, "RecipeService", RecipeService)
    monkeypatch.setattr(delete_handler, "session_maker", lambda: _SessionContext())
    message = _CallbackMessage()
    call = SimpleNamespace(data="delete:yes:7", message=message)

    await delete_handler.delete_recipe_confirmed(call, family_id=3)

    record = json.loads((tmp_path / "lifecycle" / f"{handle.source_id}.json").read_text())
    scheduled = datetime.fromisoformat(record["cleanup_scheduled_at"])
    eligible = datetime.fromisoformat(record["cleanup_eligible_at"])
    assert record["status"] == "cleanup_pending"
    assert record["cleanup_reason"] == "recipe-deleted"
    assert eligible - scheduled == timedelta(days=7)
