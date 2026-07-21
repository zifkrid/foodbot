from __future__ import annotations

import asyncio
import json
import os
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.bot.handlers import delete as delete_handler
from app.bot.handlers import upload
from app.services.file_cleanup_service import FileCleanupService
from app.services.file_storage import FileStorage


class _Bot:
    def __init__(self, content: bytes = b"jpeg") -> None:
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
async def test_promotion_intent_precedes_recipe_commit_and_resets_grace(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    storage = FileStorage(tmp_path, 100)
    handle = await storage.save_quarantined(_message())
    record_path = storage.lifecycle_dir / f"{handle.source_id}.json"
    original = json.loads(record_path.read_text())
    original["promotion_requested_at"] = (datetime.now(UTC) - timedelta(days=3)).isoformat()
    record_path.write_text(json.dumps(original))
    events: list[str] = []

    class DraftService:
        def __init__(self, _session) -> None:
            pass

        async def get_owned_draft(self, **_kwargs):
            return SimpleNamespace(payload={"source_handles": [handle.to_data()]})

        async def get_reviewing_draft(self, **_kwargs):
            raise AssertionError

        async def save_draft(self, **_kwargs):
            marker = json.loads(record_path.read_text())
            assert marker["status"] == "promotion_pending"
            events.append("commit")
            return SimpleNamespace(
                id=41,
                title="Soup",
                number_in_category=1,
                category=SimpleNamespace(title="Dinner"),
            )

    class Session:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, *_args):
            events.append("session-exit")

    class State:
        async def get_data(self):
            return {"draft_id": "draft"}

        async def clear(self):
            pass

    class Message:
        async def edit_text(self, *_args, **_kwargs):
            pass

        async def answer(self, *_args, **_kwargs):
            pass

    monkeypatch.setattr(upload.settings, "upload_dir", tmp_path)
    monkeypatch.setattr(upload.settings, "max_upload_size_mb", 1)
    monkeypatch.setattr(upload, "DraftService", DraftService)
    monkeypatch.setattr(upload, "session_maker", lambda: Session())
    call = SimpleNamespace(data="upload:save:draft", message=Message())

    await upload.save_draft(call, State(), family_id=1, db_user_id=2)

    marker = json.loads(record_path.read_text())
    assert marker["status"] == "promoted"
    assert marker["recipe_id"] == 41
    assert datetime.fromisoformat(marker["promoted_at"]) > datetime.fromisoformat(
        original["promotion_requested_at"]
    )
    assert events == ["commit", "session-exit"]


@pytest.mark.asyncio
async def test_active_quarantine_is_recovered_instead_of_deleted(tmp_path: Path) -> None:
    storage = FileStorage(tmp_path, 100)
    handle = await storage.save_quarantined(_message())
    old = datetime.now(UTC) - timedelta(days=5)
    record = storage._read_record(handle.source_id)
    record["created_at"] = old.isoformat()
    storage._write_record(record)

    cleanup = FileCleanupService(tmp_path)
    changed = cleanup.scan_orphans(
        max_age=timedelta(0),
        dry_run=False,
        active_sources={handle.source_id: 77},
    )

    assert changed == [handle.source_id]
    assert handle.final_path.read_bytes() == b"jpeg"
    marker = storage._read_record(handle.source_id)
    assert marker["status"] == "promoted"
    assert marker["recipe_id"] == 77


@pytest.mark.asyncio
async def test_missing_owner_starts_retention_from_detection_not_promotion(
    tmp_path: Path,
) -> None:
    storage = FileStorage(tmp_path, 100)
    handle = await storage.save_quarantined(_message())
    storage.promote(handle, recipe_id=7)
    record = storage._read_record(handle.source_id)
    record["promoted_at"] = (datetime.now(UTC) - timedelta(days=365)).isoformat()
    storage._write_record(record)
    now = datetime.now(UTC)
    cleanup = FileCleanupService(tmp_path)

    assert cleanup.scan_orphans(
        max_age=timedelta(0),
        dry_run=False,
        now=now,
        active_sources={},
        promoted_retention=timedelta(days=7),
    ) == [handle.source_id]
    marker = storage._read_record(handle.source_id)
    assert marker["status"] == "orphaned"
    assert datetime.fromisoformat(marker["cleanup_eligible_at"]) == now + timedelta(days=7)
    assert handle.final_path.exists()

    assert cleanup.scan_orphans(
        max_age=timedelta(0),
        dry_run=False,
        now=now + timedelta(days=6),
        active_sources={},
        promoted_retention=timedelta(days=7),
    ) == []
    assert handle.final_path.exists()
    assert cleanup.scan_orphans(
        max_age=timedelta(0),
        dry_run=False,
        now=now + timedelta(days=8),
        active_sources={},
        promoted_retention=timedelta(days=7),
    ) == [handle.source_id]
    assert not handle.final_path.exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("move_completed", [False, True])
async def test_both_promotion_pending_crash_states_recover(
    tmp_path: Path,
    move_completed: bool,
) -> None:
    storage = FileStorage(tmp_path, 100)
    handle = await storage.save_quarantined(_message())
    storage.request_promotion(handle)
    if move_completed:
        storage.sources_dir.mkdir(parents=True, exist_ok=True)
        os.replace(handle.quarantine_path, handle.final_path)

    cleanup = FileCleanupService(tmp_path)
    assert cleanup.scan_orphans(
        max_age=timedelta(0),
        dry_run=False,
        active_sources={handle.source_id: 5},
    ) == [handle.source_id]
    assert handle.final_path.exists()
    assert storage._read_record(handle.source_id)["status"] == "promoted"


@pytest.mark.asyncio
async def test_inventory_reports_missing_corrupt_and_partial_records(
    tmp_path: Path,
) -> None:
    storage = FileStorage(tmp_path, 100)
    handle = await storage.save_quarantined(_message())
    storage._record_path(handle.source_id).unlink()
    missing_id = handle.source_id
    corrupt_id = "b" * 32
    storage.lifecycle_dir.mkdir(parents=True, exist_ok=True)
    (storage.lifecycle_dir / f"{corrupt_id}.json").write_text("{broken")
    (storage.lifecycle_dir / ".dangling.json.abc.part").write_text("partial")
    dangling_id = "c" * 32
    storage.quarantine_dir.mkdir(parents=True, exist_ok=True)
    (storage.quarantine_dir / f".{dangling_id}.jpg.part").write_bytes(b"partial")

    cleanup = FileCleanupService(tmp_path)
    cleanup.scan_orphans(
        max_age=timedelta(0),
        dry_run=True,
        active_sources={},
    )

    diagnostics = "\n".join(cleanup.diagnostics)
    assert missing_id in diagnostics
    assert corrupt_id in diagnostics
    assert "dangling.json" in diagnostics
    assert dangling_id in diagnostics


@pytest.mark.asyncio
async def test_apply_removes_stale_recordless_and_partial_debris(
    tmp_path: Path,
) -> None:
    storage = FileStorage(tmp_path, 100)
    recordless = await storage.save_quarantined(_message())
    storage._record_path(recordless.source_id).unlink()
    partial_id = "d" * 32
    partial = storage.quarantine_dir / f".{partial_id}.jpg.part"
    partial.write_bytes(b"partial")
    old = (datetime.now(UTC) - timedelta(days=3)).timestamp()
    os.utime(recordless.quarantine_path, (old, old))
    os.utime(partial, (old, old))
    cleanup = FileCleanupService(tmp_path)

    expected = sorted([recordless.source_id, partial_id])
    assert cleanup.scan_orphans(
        max_age=timedelta(days=1), dry_run=True, active_sources={}
    ) == expected
    assert cleanup.scan_orphans(
        max_age=timedelta(days=1), dry_run=False, active_sources={}
    ) == expected
    assert not recordless.quarantine_path.exists()
    assert not partial.exists()


@pytest.mark.asyncio
async def test_apply_quarantines_stale_corrupt_record_before_file_cleanup(
    tmp_path: Path,
) -> None:
    storage = FileStorage(tmp_path, 100)
    handle = await storage.save_quarantined(_message())
    record_path = storage._record_path(handle.source_id)
    record_path.write_text("{broken")
    old = (datetime.now(UTC) - timedelta(days=3)).timestamp()
    os.utime(record_path, (old, old))
    cleanup = FileCleanupService(tmp_path)

    assert cleanup.scan_orphans(
        max_age=timedelta(days=1), dry_run=True, active_sources={}
    ) == [handle.source_id]
    assert cleanup.scan_orphans(
        max_age=timedelta(days=1), dry_run=False, active_sources={}
    ) == [handle.source_id]
    assert not record_path.exists()
    assert list(storage.lifecycle_dir.glob(f"{handle.source_id}.json.corrupt-*"))
    assert handle.quarantine_path.exists()


@pytest.mark.asyncio
async def test_scan_revalidates_after_concurrent_promotion(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    storage = FileStorage(tmp_path, 100)
    handle = await storage.save_quarantined(_message())
    cleanup = FileCleanupService(tmp_path)
    original_apply = cleanup._apply_source
    selected = threading.Event()
    resume = threading.Event()

    def delayed_apply(*args, **kwargs):
        selected.set()
        assert resume.wait(5)
        return original_apply(*args, **kwargs)

    monkeypatch.setattr(cleanup, "_apply_source", delayed_apply)

    async def run_scan():
        return await asyncio.to_thread(
            cleanup.scan_orphans,
            max_age=timedelta(0),
            dry_run=False,
            active_sources={},
        )

    task = asyncio.create_task(run_scan())
    assert await asyncio.to_thread(selected.wait, 5)
    storage.request_promotion(handle)
    storage.promote(handle, 9)
    resume.set()
    assert await task == []
    assert handle.final_path.exists()


@pytest.mark.asyncio
async def test_two_apply_scans_are_idempotent(tmp_path: Path) -> None:
    storage = FileStorage(tmp_path, 100)
    handle = await storage.save_quarantined(_message())
    FileCleanupService(tmp_path).schedule_cleanup(handle.source_id, "cancelled")
    barrier = threading.Barrier(2)

    def scan():
        barrier.wait()
        return FileCleanupService(tmp_path).scan_orphans(
            max_age=timedelta(0),
            dry_run=False,
            active_sources={},
        )

    first, second = await asyncio.gather(
        asyncio.to_thread(scan), asyncio.to_thread(scan)
    )
    assert sorted([first, second], key=len) == [[], [handle.source_id]]


def test_managed_directory_symlink_is_rejected(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    root = tmp_path / "uploads"
    root.mkdir()
    try:
        (root / "sources").symlink_to(outside, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"symlinks unavailable: {exc}")

    with pytest.raises(ValueError, match="symlink"):
        FileStorage(root, 100)


def test_cleanup_dry_run_on_missing_root_creates_nothing(tmp_path: Path) -> None:
    root = tmp_path / "missing"
    cleanup = FileCleanupService(root)

    assert cleanup.scan_orphans(
        max_age=timedelta(0), dry_run=True, active_sources={}
    ) == []
    assert not root.exists()


@pytest.mark.parametrize(
    "payload",
    [
        {"source_handles": "not-a-list"},
        {"source_handles": ["not-a-dict"]},
        {"source_handles": [{"source_id": "bad", "suffix": ".jpg"}]},
        {"source_handles": [{"source_id": "a" * 32, "suffix": ".exe"}]},
    ],
)
def test_saved_draft_handle_payload_validation(payload: object, tmp_path: Path) -> None:
    storage = FileStorage(tmp_path, 100)
    with pytest.raises(ValueError, match="recovery"):
        storage.handles_from_payload(payload)


def test_legacy_saved_draft_without_lifecycle_handles_remains_usable(tmp_path: Path) -> None:
    storage = FileStorage(tmp_path, 100)
    assert storage.handles_from_payload({"parsed_recipe": {}}) == []


@pytest.mark.asyncio
async def test_cleanup_schedule_failure_aborts_recipe_delete(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recipe = SimpleNamespace(
        id=7,
        title="Soup",
        number_in_category=1,
        category=SimpleNamespace(title="Dinner"),
        source_file_path=str(tmp_path / "sources" / ("a" * 32 + ".jpg")),
    )
    deleted = False

    class RecipeService:
        def __init__(self, _session) -> None:
            pass

        async def get_recipe(self, family_id, recipe_id):
            assert (family_id, recipe_id) == (3, 7)
            return recipe

        async def delete_recipe_by_id(self, *_args):
            nonlocal deleted
            deleted = True
            return recipe

    class Cleanup:
        def __init__(self, *_args, **_kwargs):
            pass

        def source_ids_from_paths(self, _paths):
            return ["a" * 32]

        def schedule_cleanup(self, *_args, **_kwargs):
            raise OSError("disk full")

    class CallbackMessage:
        def __init__(self) -> None:
            self.edits: list[str] = []

        async def edit_text(self, text, **_kwargs):
            self.edits.append(text)

    class SessionContext:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, *_args):
            return None

    monkeypatch.setattr(delete_handler.settings, "upload_dir", tmp_path)
    monkeypatch.setattr(delete_handler, "RecipeService", RecipeService)
    monkeypatch.setattr(delete_handler, "FileCleanupService", Cleanup)
    monkeypatch.setattr(delete_handler, "session_maker", lambda: SessionContext())
    message = CallbackMessage()
    call = SimpleNamespace(data="delete:yes:7", message=message)

    await delete_handler.delete_recipe_confirmed(call, family_id=3)

    assert not deleted
    assert message.edits


@pytest.mark.asyncio
async def test_real_multifile_handler_retry_keeps_committed_sources(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    storage = FileStorage(tmp_path, 100)
    handles = [
        await storage.save_quarantined(_message(b"one")),
        await storage.save_quarantined(_message(b"two")),
    ]
    recipe = SimpleNamespace(
        id=91,
        title="Soup",
        number_in_category=1,
        category=SimpleNamespace(title="Dinner"),
    )
    attempts = 0
    original_promote = FileStorage.promote

    def fail_second_once(self, handle, recipe_id):
        nonlocal attempts
        attempts += 1
        if handle.source_id == handles[1].source_id and attempts == 2:
            raise OSError("publish failed")
        return original_promote(self, handle, recipe_id)

    class DraftService:
        def __init__(self, _session) -> None:
            pass

        async def get_owned_draft(self, **_kwargs):
            return SimpleNamespace(payload={"source_handles": [h.to_data() for h in handles]})

        async def get_reviewing_draft(self, **_kwargs):
            raise AssertionError

        async def save_draft(self, **_kwargs):
            return recipe

    class SessionContext:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, *_args):
            return None

    class State:
        def __init__(self) -> None:
            self.cleared = False

        async def get_data(self):
            return {"draft_id": "draft"}

        async def clear(self):
            self.cleared = True

    class Message:
        def __init__(self) -> None:
            self.edits: list[dict[str, object]] = []

        async def edit_text(self, text, **kwargs):
            self.edits.append({"text": text, **kwargs})

        async def answer(self, *_args, **_kwargs):
            return None

    monkeypatch.setattr(upload.settings, "upload_dir", tmp_path)
    monkeypatch.setattr(upload, "DraftService", DraftService)
    monkeypatch.setattr(upload, "session_maker", lambda: SessionContext())
    monkeypatch.setattr(FileStorage, "promote", fail_second_once)
    state = State()
    message = Message()
    call = SimpleNamespace(data="upload:save:draft", message=message)

    await upload.save_draft(call, state, family_id=1, db_user_id=2)
    assert not state.cleared
    assert handles[0].final_path.exists()
    assert handles[1].quarantine_path.exists()

    await upload.save_draft(call, state, family_id=1, db_user_id=2)
    assert state.cleared
    assert all(handle.final_path.exists() for handle in handles)
    assert all(storage._read_record(handle.source_id)["recipe_id"] == 91 for handle in handles)
