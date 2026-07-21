from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.bot.handlers import delete as delete_handler
from app.bot.handlers import upload
from app.services.file_cleanup_service import (
    FileCleanupService,
    SourceOwnershipSnapshot,
)
from app.services.file_storage import FileStorage


class _Bot:
    async def get_file(self, _file_id: str):
        return SimpleNamespace(file_path="remote/file")

    async def download_file(self, _path: str, destination, **_kwargs) -> None:
        destination.write(b"jpeg")


def _message():
    return SimpleNamespace(
        document=SimpleNamespace(
            file_name="recipe.jpg",
            mime_type="image/jpeg",
            file_size=4,
            file_id="id",
        ),
        photo=None,
        bot=_Bot(),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mutation",
    [
        {"status": "unknown"},
        {"created_at": "not-a-timestamp"},
        {"status": "promoted", "recipe_id": 0, "promoted_at": "2026-01-01T00:00:00+00:00"},
        {"status": "promoted", "recipe_id": 7, "promoted_at": "invalid"},
        {"status": "cleanup_pending", "cleanup_reason": "delete"},
        {
            "status": "orphaned",
            "orphan_detected_at": "2026-01-02T00:00:00+00:00",
            "cleanup_eligible_at": "2026-01-01T00:00:00+00:00",
        },
    ],
)
async def test_semantically_invalid_record_is_diagnosed_and_quarantined(
    tmp_path: Path,
    mutation: dict[str, object],
) -> None:
    storage = FileStorage(tmp_path, 100)
    handle = await storage.save_quarantined(_message())
    path = storage._record_path(handle.source_id)
    record = json.loads(path.read_text())
    record.update(mutation)
    path.write_text(json.dumps(record))
    cleanup = FileCleanupService(tmp_path)
    now = datetime.now(UTC) + timedelta(seconds=1)

    with pytest.raises(ValueError):
        storage._read_record(handle.source_id)
    assert cleanup.scan_orphans(
        max_age=timedelta(0), dry_run=True, now=now, active_sources={}
    ) == [handle.source_id]
    assert "invalid lifecycle record" in "\n".join(cleanup.diagnostics)

    assert cleanup.scan_orphans(
        max_age=timedelta(0), dry_run=False, now=now, active_sources={}
    ) == [handle.source_id]
    assert not path.exists()
    assert list(storage.lifecycle_dir.glob(f"{handle.source_id}.json.corrupt-*"))
    assert handle.quarantine_path.exists()


@pytest.mark.asyncio
async def test_save_draft_maps_generic_storage_value_error_and_releases_lock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    released = 0

    class Lock:
        def release(self):
            nonlocal released
            released += 1

    class Storage:
        def __init__(self, *_args):
            pass

        def acquire_lifecycle_lock(self):
            return Lock()

        def handles_from_payload(self, _payload):
            raise ValueError("semantic lifecycle corruption")

    class DraftService:
        def __init__(self, _session):
            pass

        async def get_owned_draft(self, **_kwargs):
            return SimpleNamespace(payload={"source_handles": []})

        async def get_reviewing_draft(self, **_kwargs):
            raise AssertionError

    class Session:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, *_args):
            return None

    message = _CallbackMessage()
    monkeypatch.setattr(upload, "FileStorage", Storage)
    monkeypatch.setattr(upload, "DraftService", DraftService)
    monkeypatch.setattr(upload, "session_maker", lambda: Session())

    await upload.save_draft(
        SimpleNamespace(data="upload:save:draft", message=message),
        _State(),
        family_id=1,
        db_user_id=2,
    )

    assert released == 1
    assert message.edits[-1]["reply_markup"] is not None


@pytest.mark.asyncio
async def test_save_draft_releases_lock_when_session_exit_fails_after_recipe_assignment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    released = 0

    class Lock:
        def release(self):
            nonlocal released
            released += 1

    class Storage:
        def __init__(self, *_args):
            pass

        def acquire_lifecycle_lock(self):
            return Lock()

        def handles_from_payload(self, _payload):
            return []

    class DraftService:
        def __init__(self, _session):
            pass

        async def get_owned_draft(self, **_kwargs):
            return SimpleNamespace(payload={})

        async def get_reviewing_draft(self, **_kwargs):
            raise AssertionError

        async def save_draft(self, **_kwargs):
            return SimpleNamespace(id=9)

    class Session:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, *_args):
            raise RuntimeError("session close failed")

    message = _CallbackMessage()
    state = _State()
    monkeypatch.setattr(upload, "FileStorage", Storage)
    monkeypatch.setattr(upload, "DraftService", DraftService)
    monkeypatch.setattr(upload, "session_maker", lambda: Session())

    await upload.save_draft(
        SimpleNamespace(data="upload:save:draft", message=message),
        state,
        family_id=1,
        db_user_id=2,
    )

    assert released == 1
    assert not state.cleared
    assert message.edits[-1]["reply_markup"] is not None


@pytest.mark.parametrize("location", ["final", "legacy"])
def test_recordless_persistent_source_gets_fresh_retention_before_delete(
    tmp_path: Path,
    location: str,
) -> None:
    storage = FileStorage(tmp_path, 100)
    source_id = "a" * 32
    handle = storage._handle(source_id, ".jpg")
    path = handle.final_path if location == "final" else storage.legacy_path(source_id, ".jpg")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"evidence")
    old = (datetime.now(UTC) - timedelta(days=30)).timestamp()
    os.utime(path, (old, old))
    now = datetime.now(UTC)
    cleanup = FileCleanupService(tmp_path)

    assert cleanup.scan_orphans(
        max_age=timedelta(days=1),
        dry_run=False,
        now=now,
        active_sources={},
        promoted_retention=timedelta(days=7),
    ) == [source_id]
    marker = storage._read_record(source_id)
    assert marker["status"] == "orphaned"
    assert datetime.fromisoformat(marker["orphan_detected_at"]) == now
    assert datetime.fromisoformat(marker["cleanup_eligible_at"]) == now + timedelta(days=7)
    assert path.exists()

    assert cleanup.scan_orphans(
        max_age=timedelta(days=1),
        dry_run=False,
        now=now + timedelta(days=8),
        active_sources={},
        promoted_retention=timedelta(days=7),
    ) == [source_id]
    assert not path.exists()


@pytest.mark.asyncio
async def test_destructive_scan_requires_complete_ownership_snapshot(tmp_path: Path) -> None:
    storage = FileStorage(tmp_path, 100)
    handle = await storage.save_quarantined(_message())
    cleanup = FileCleanupService(tmp_path)
    cleanup.schedule_cleanup(handle.source_id, "cancelled")

    with pytest.raises(ValueError, match="ownership snapshot"):
        cleanup.scan_orphans(max_age=timedelta(0), dry_run=False)
    assert handle.quarantine_path.exists()
    assert storage._record_path(handle.source_id).exists()


@pytest.mark.asyncio
async def test_incomplete_ownership_snapshot_blocks_apply_but_not_dry_run(
    tmp_path: Path,
) -> None:
    storage = FileStorage(tmp_path, 100)
    handle = await storage.save_quarantined(_message())
    cleanup = FileCleanupService(tmp_path)
    cleanup.schedule_cleanup(handle.source_id, "cancelled")
    snapshot = SourceOwnershipSnapshot(
        recipe_owners={},
        draft_owners={},
        diagnostics=("unparsed recipe source paths for recipe 7",),
    )

    assert cleanup.scan_orphans(
        max_age=timedelta(0), dry_run=True, active_sources=snapshot
    ) == [handle.source_id]
    with pytest.raises(ValueError, match="incomplete ownership snapshot"):
        cleanup.scan_orphans(
            max_age=timedelta(0), dry_run=False, active_sources=snapshot
        )
    assert handle.quarantine_path.exists()


class _State:
    def __init__(self) -> None:
        self.cleared = False

    async def get_data(self):
        return {"draft_id": "draft"}

    async def clear(self):
        self.cleared = True


class _CallbackMessage:
    def __init__(self) -> None:
        self.edits: list[dict[str, object]] = []

    async def edit_text(self, text, **kwargs):
        self.edits.append({"text": text, **kwargs})

    async def answer(self, *_args, **_kwargs):
        return None


@pytest.mark.asyncio
async def test_strict_delete_rejects_nonempty_unparseable_source_paths(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tmp_path.mkdir(exist_ok=True)
    monkeypatch.setattr(delete_handler.settings, "upload_dir", tmp_path)

    with pytest.raises(ValueError, match="source path"):
        await delete_handler._schedule_deleted_sources(
            str(tmp_path / "legacy-name-without-source-id.jpg"),
            strict=True,
        )


@pytest.mark.asyncio
async def test_delete_storage_error_does_not_expose_raw_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class BrokenStorage:
        def __init__(self, *_args):
            raise OSError("disk failure at C:\\secret\\recipe.jpg")

    class Message:
        text = "/delete dinner 1"

        def __init__(self) -> None:
            self.answers: list[str] = []

        async def answer(self, text, **_kwargs):
            self.answers.append(text)

    message = Message()
    monkeypatch.setattr(delete_handler, "FileStorage", BrokenStorage)

    await delete_handler.delete_recipe(message, family_id=1)

    assert message.answers
    assert "secret" not in message.answers[-1].lower()
    assert "recipe.jpg" not in message.answers[-1].lower()
