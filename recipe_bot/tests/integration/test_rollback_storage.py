import importlib
import importlib.util
import os
from pathlib import Path
import sqlite3
import tarfile
from types import ModuleType

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
import pytest

from app.services.backup_service import create_verified_backup
from app.utils.process_lock import ProcessLock, ProcessLockError
from scripts.restore_drill import RestoreDrillError, run_restore_drill


PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _storage_module() -> ModuleType:
    spec = importlib.util.find_spec("scripts.rollback_storage")
    assert spec is not None, "UID-scoped rollback storage helper is not implemented"
    return importlib.import_module("scripts.rollback_storage")


def _migrated_database(path: Path, sentinel_title: str) -> str:
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "app/db/migrations"))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{path.as_posix()}")
    command.upgrade(config, "head")
    head = ScriptDirectory.from_config(config).get_current_head()
    assert head is not None
    with sqlite3.connect(path) as connection:
        connection.execute("INSERT INTO families (title) VALUES (?)", (sentinel_title,))
        connection.commit()
    return head


def _family_titles(path: Path) -> set[str]:
    with sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True) as connection:
        return {str(row[0]) for row in connection.execute("SELECT title FROM families")}


def test_upload_archive_is_verified_and_atomically_published(tmp_path: Path) -> None:
    storage = _storage_module()
    uploads = tmp_path / "uploads"
    destination = tmp_path / "backups" / "uploads.tar.gz"
    (uploads / "sources").mkdir(parents=True)
    (uploads / "sources" / "recipe.jpg").write_bytes(b"synthetic-jpg")
    (uploads / "manifest.json").write_text("{}", encoding="utf-8")

    result = storage.create_upload_archive(uploads, destination)

    assert result.to_payload() == {
        "status": "ok",
        "operation": "uploads_archive",
        "archive": destination.name,
        "members": 4,
    }
    with tarfile.open(destination, mode="r:gz") as archive:
        assert {member.name for member in archive.getmembers()} == {
            "uploads",
            "uploads/manifest.json",
            "uploads/sources",
            "uploads/sources/recipe.jpg",
        }
        extracted = archive.extractfile("uploads/sources/recipe.jpg")
        assert extracted is not None
        assert extracted.read() == b"synthetic-jpg"
    assert list(destination.parent.glob(".uploads.tar.gz.*.tmp")) == []


def test_database_replace_preserves_live_backup_and_uses_same_directory_os_replace(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    storage = _storage_module()
    data = tmp_path / "data"
    backups = tmp_path / "backups"
    data.mkdir()
    backups.mkdir()
    live = data / "recipes.db"
    restore_source = tmp_path / "restore-source.db"
    source_backup = backups / "previous-release.db"
    preserved = backups / "before-atomic-replace.db"
    head = _migrated_database(live, "live-before-replace")
    _migrated_database(restore_source, "rollback-sentinel")
    create_verified_backup(restore_source, source_backup)
    real_replace = os.replace
    replacements: list[tuple[Path, Path]] = []

    def recording_replace(source: Path, destination: Path) -> None:
        replacements.append((Path(source), Path(destination)))
        real_replace(source, destination)

    monkeypatch.setattr(storage.os, "replace", recording_replace)

    result = storage.replace_live_database(
        live,
        source_backup,
        preserved,
        expected_revision=head,
        sentinel_title="rollback-sentinel",
    )

    assert result.to_payload() == {
        "status": "ok",
        "operation": "database_replace",
        "live_database": live.name,
        "preserved_backup": preserved.name,
        "integrity_check": "ok",
        "foreign_key_violations": 0,
        "sentinel": "present",
        "alembic_revision": head,
    }
    assert _family_titles(live) == {"rollback-sentinel"}
    assert _family_titles(preserved) == {"live-before-replace"}
    assert replacements[-1][1] == live.resolve()
    assert replacements[-1][0].parent == live.resolve().parent
    assert list(data.glob(f".{live.name}.restore.*.tmp")) == []
    run_restore_drill(
        preserved,
        expected_revision=head,
        sentinel_title="live-before-replace",
        scratch_root=tmp_path,
    )


def test_database_replace_fails_closed_when_sqlite_sidecar_exists(
    tmp_path: Path,
) -> None:
    storage = _storage_module()
    live = tmp_path / "data" / "recipes.db"
    source = tmp_path / "source.db"
    backup = tmp_path / "backups" / "source.db"
    preserved = tmp_path / "backups" / "preserved.db"
    live.parent.mkdir()
    backup.parent.mkdir()
    head = _migrated_database(live, "live")
    _migrated_database(source, "rollback")
    create_verified_backup(source, backup)
    (live.parent / f"{live.name}-wal").write_bytes(b"uncheckpointed")

    with pytest.raises(storage.RollbackStorageError, match="sqlite sidecar present"):
        storage.replace_live_database(
            live,
            backup,
            preserved,
            expected_revision=head,
            sentinel_title="rollback",
        )

    assert _family_titles(live) == {"live"}
    assert not preserved.exists()


def test_database_replace_treats_sidecar_permission_error_as_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    storage = _storage_module()
    live = tmp_path / "data" / "recipes.db"
    source = tmp_path / "source.db"
    backup = tmp_path / "backups" / "source.db"
    preserved = tmp_path / "backups" / "preserved.db"
    live.parent.mkdir()
    backup.parent.mkdir()
    head = _migrated_database(live, "live")
    _migrated_database(source, "rollback")
    create_verified_backup(source, backup)
    real_stat = storage.os.stat

    def permission_denied_for_sidecars(path, *args, **kwargs):
        if str(path).endswith(("-wal", "-shm")):
            raise PermissionError("synthetic mode-750 denial")
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(storage.os, "stat", permission_denied_for_sidecars)

    with pytest.raises(storage.RollbackStorageError, match="sidecar inspection failed"):
        storage.replace_live_database(
            live,
            backup,
            preserved,
            expected_revision=head,
            sentinel_title="rollback",
        )

    assert _family_titles(live) == {"live"}
    assert not preserved.exists()


def test_failed_candidate_verification_keeps_live_and_verified_preservation(
    tmp_path: Path,
) -> None:
    storage = _storage_module()
    live = tmp_path / "data" / "recipes.db"
    source = tmp_path / "source.db"
    backup = tmp_path / "backups" / "source.db"
    preserved = tmp_path / "backups" / "preserved.db"
    live.parent.mkdir()
    backup.parent.mkdir()
    head = _migrated_database(live, "live-before-failure")
    _migrated_database(source, "actual-rollback-sentinel")
    create_verified_backup(source, backup)

    with pytest.raises(RestoreDrillError, match="sentinel"):
        storage.replace_live_database(
            live,
            backup,
            preserved,
            expected_revision=head,
            sentinel_title="missing-sentinel",
        )

    assert _family_titles(live) == {"live-before-failure"}
    run_restore_drill(
        preserved,
        expected_revision=head,
        sentinel_title="live-before-failure",
        scratch_root=tmp_path,
    )
    assert list(live.parent.glob(f".{live.name}.restore.*.tmp")) == []


def test_database_replace_refuses_an_active_bot_process_lock(tmp_path: Path) -> None:
    storage = _storage_module()
    live = tmp_path / "data" / "recipes.db"
    source = tmp_path / "source.db"
    backup = tmp_path / "backups" / "source.db"
    preserved = tmp_path / "backups" / "preserved.db"
    live.parent.mkdir()
    backup.parent.mkdir()
    head = _migrated_database(live, "live")
    _migrated_database(source, "rollback")
    create_verified_backup(source, backup)
    lock = ProcessLock(live.parent / "bot.lock")
    lock.acquire()
    try:
        with pytest.raises(ProcessLockError):
            storage.replace_live_database(
                live,
                backup,
                preserved,
                expected_revision=head,
                sentinel_title="rollback",
            )
    finally:
        lock.release()

    assert _family_titles(live) == {"live"}
    assert not preserved.exists()
