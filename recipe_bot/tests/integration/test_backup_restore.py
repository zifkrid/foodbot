import importlib
import importlib.util
import os
import sqlite3
import threading
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.bot.handlers.start import backup_command
from app.config import settings


def _backup_module() -> ModuleType:
    spec = importlib.util.find_spec("app.services.backup_service")
    assert spec is not None, "verified backup service is not implemented"
    return importlib.import_module("app.services.backup_service")


def _create_source_database(path: Path) -> None:
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("CREATE TABLE parents (id INTEGER PRIMARY KEY)")
        connection.execute(
            "CREATE TABLE events ("
            "id INTEGER PRIMARY KEY, "
            "parent_id INTEGER NOT NULL REFERENCES parents(id), "
            "payload BLOB NOT NULL"
            ")"
        )
        connection.execute("INSERT INTO parents (id) VALUES (1)")
        connection.execute(
            "INSERT INTO events (parent_id, payload) VALUES (?, ?)",
            (1, b"committed-before-backup"),
        )
        connection.commit()


def _read_only_connection(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)


def test_online_backup_restores_committed_rows_during_concurrent_writes(tmp_path: Path) -> None:
    source = tmp_path / "source.db"
    destination = tmp_path / "backup.db"
    _create_source_database(source)

    stop = threading.Event()
    first_concurrent_commit = threading.Event()
    write_count = 0

    def write_concurrently() -> None:
        nonlocal write_count
        with sqlite3.connect(source, timeout=5) as connection:
            connection.execute("PRAGMA foreign_keys=ON")
            while not stop.is_set():
                connection.execute(
                    "INSERT INTO events (parent_id, payload) VALUES (?, ?)",
                    (1, b"concurrent-commit"),
                )
                connection.commit()
                write_count += 1
                first_concurrent_commit.set()

    writer = threading.Thread(target=write_concurrently, daemon=True)
    writer.start()
    assert first_concurrent_commit.wait(timeout=5)

    try:
        result = _backup_module().create_verified_backup(source, destination)
    finally:
        stop.set()
        writer.join(timeout=5)

    assert not writer.is_alive()
    assert write_count > 0
    assert result.destination == destination.resolve()
    assert result.integrity_check == "ok"
    assert result.foreign_key_violations == 0

    with _read_only_connection(destination) as restored:
        assert restored.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert restored.execute("PRAGMA foreign_key_check").fetchall() == []
        assert (
            restored.execute(
                "SELECT COUNT(*) FROM events WHERE payload = ?",
                (b"concurrent-commit",),
            ).fetchone()[0]
            >= 1
        )


def test_backup_rejects_foreign_key_violations_and_removes_destination(tmp_path: Path) -> None:
    source = tmp_path / "invalid-source.db"
    destination = tmp_path / "invalid-backup.db"
    with sqlite3.connect(source) as connection:
        connection.execute("CREATE TABLE parents (id INTEGER PRIMARY KEY)")
        connection.execute(
            "CREATE TABLE children ("
            "id INTEGER PRIMARY KEY, "
            "parent_id INTEGER NOT NULL REFERENCES parents(id)"
            ")"
        )
        connection.execute("INSERT INTO children (parent_id) VALUES (999)")
        connection.commit()

    module = _backup_module()
    with pytest.raises(module.BackupVerificationError, match="foreign_key_check"):
        module.create_verified_backup(source, destination)

    assert not destination.exists()


def test_backup_same_destination_race_publishes_once_without_temp_leaks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "source.db"
    destination = tmp_path / "backup.db"
    _create_source_database(source)
    module = _backup_module()
    real_link = os.link
    publish_barrier = threading.Barrier(2)

    def racing_link(source_path: Path, destination_path: Path) -> None:
        publish_barrier.wait(timeout=5)
        real_link(source_path, destination_path)

    monkeypatch.setattr(module.os, "link", racing_link)
    results: list[object] = []

    def create_backup() -> None:
        try:
            results.append(module.create_verified_backup(source, destination))
        except Exception as exc:
            results.append(exc)

    workers = [threading.Thread(target=create_backup) for _ in range(2)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=10)

    assert all(not worker.is_alive() for worker in workers)
    assert sum(isinstance(result, module.BackupResult) for result in results) == 1
    assert sum(isinstance(result, FileExistsError) for result in results) == 1
    assert destination.exists()
    assert list(tmp_path.glob(f".{destination.name}.*.tmp")) == []
    with _read_only_connection(destination) as restored:
        assert restored.execute("PRAGMA integrity_check").fetchone() == ("ok",)


def test_failed_atomic_publish_removes_only_its_temporary_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "source.db"
    destination = tmp_path / "backup.db"
    unrelated = tmp_path / ".backup.db.unrelated.tmp"
    _create_source_database(source)
    unrelated.write_bytes(b"not-owned")
    module = _backup_module()

    def fail_publish(source_path: Path, destination_path: Path) -> None:
        raise RuntimeError("synthetic publish interruption")

    monkeypatch.setattr(module.os, "link", fail_publish)
    with pytest.raises(RuntimeError, match="synthetic publish interruption"):
        module.create_verified_backup(source, destination)

    assert not destination.exists()
    assert unrelated.read_bytes() == b"not-owned"
    assert list(tmp_path.glob(".backup.db.*.tmp")) == [unrelated]


@pytest.mark.asyncio
async def test_backup_command_creates_verified_backup_for_owner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "runtime.db"
    _create_source_database(source)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        settings,
        "database_url",
        f"sqlite+aiosqlite:///{source.as_posix()}",
    )
    message = SimpleNamespace(
        from_user=SimpleNamespace(id=settings.owner_telegram_user_id),
        answer=AsyncMock(),
    )

    await backup_command(message)

    backups = list((tmp_path / "backups").glob("recipes_*.db"))
    assert len(backups) == 1
    with _read_only_connection(backups[0]) as restored:
        assert restored.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert restored.execute("PRAGMA foreign_key_check").fetchall() == []
    reply = message.answer.await_args.args[0]
    assert "integrity_check=ok" in reply
    assert "foreign_key_violations=0" in reply
    assert str(backups[0]) not in reply
    assert backups[0].name not in reply


@pytest.mark.asyncio
async def test_backup_command_refuses_non_owner_without_touching_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    message = SimpleNamespace(
        from_user=SimpleNamespace(id=settings.owner_telegram_user_id + 1),
        answer=AsyncMock(),
    )

    await backup_command(message)

    assert not (tmp_path / "backups").exists()
    reply = message.answer.await_args.args[0]
    assert "только владелец" in reply.lower()
    assert "cp " not in reply


@pytest.mark.asyncio
async def test_backup_command_reports_stable_failure_for_malformed_sqlite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "malformed.db"
    source.write_bytes(b"not a sqlite database")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        settings,
        "database_url",
        f"sqlite+aiosqlite:///{source.as_posix()}",
    )
    message = SimpleNamespace(
        from_user=SimpleNamespace(id=settings.owner_telegram_user_id),
        answer=AsyncMock(),
    )

    await backup_command(message)

    reply = message.answer.await_args.args[0]
    assert reply.startswith("Резервная копия не создана. Попробуйте позже.")
    assert "Код обращения:" in reply
    assert "not a database" not in reply
    assert str(source) not in reply
    assert list((tmp_path / "backups").glob("recipes_*.db")) == []
