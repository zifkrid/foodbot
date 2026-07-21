import asyncio
import importlib
import importlib.util
import json
import sqlite3
from pathlib import Path
from types import ModuleType

from alembic import command
from alembic.config import Config
import pytest


PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _health_module() -> ModuleType:
    spec = importlib.util.find_spec("app.healthcheck")
    assert spec is not None, "fail-closed healthcheck module is not implemented"
    return importlib.import_module("app.healthcheck")


def _migrate_to_head(database: Path) -> None:
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "app/db/migrations"))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database.as_posix()}")
    command.upgrade(config, "head")


def test_health_probe_fails_closed_and_reports_only_machine_safe_reasons(
    tmp_path: Path,
) -> None:
    health = _health_module()
    heartbeat = tmp_path / "heartbeat.json"
    missing_database = tmp_path / "missing.db"

    result = health.check_health(
        f"sqlite+aiosqlite:///{missing_database.as_posix()}",
        heartbeat,
        max_age_seconds=30,
        now=100,
    )
    assert result == {"status": "error", "reason": "database_missing"}

    unversioned_database = tmp_path / "unversioned.db"
    sqlite3.connect(unversioned_database).close()
    health.write_heartbeat(heartbeat, now=100)
    result = health.check_health(
        f"sqlite+aiosqlite:///{unversioned_database.as_posix()}",
        heartbeat,
        max_age_seconds=30,
        now=100,
    )
    assert result == {"status": "error", "reason": "schema_not_at_head"}

    database = tmp_path / "ready.db"
    _migrate_to_head(database)
    database_url = f"sqlite+aiosqlite:///{database.as_posix()}"
    heartbeat.unlink()
    assert health.check_health(database_url, heartbeat, 30, now=100) == {
        "status": "error",
        "reason": "heartbeat_missing",
    }

    heartbeat.write_text("not-json", encoding="utf-8")
    assert health.check_health(database_url, heartbeat, 30, now=100) == {
        "status": "error",
        "reason": "heartbeat_invalid",
    }

    health.write_heartbeat(heartbeat, now=60)
    assert health.check_health(database_url, heartbeat, 30, now=100) == {
        "status": "error",
        "reason": "heartbeat_stale",
    }

    health.write_heartbeat(heartbeat, now=100)
    assert health.check_health(database_url, heartbeat, 30, now=100) == {
        "status": "ok",
        "reason": "ready",
    }

    serialized = json.dumps(result, sort_keys=True)
    assert str(tmp_path) not in serialized
    assert "sqlite" not in serialized.lower()


@pytest.mark.parametrize(
    ("published_at", "observed_at"),
    [
        (10_000.0, 100.0),
        (100.0, 99.0),
    ],
    ids=["corrupt-future-timestamp", "clock-moved-backward"],
)
def test_health_probe_rejects_heartbeat_from_the_future(
    tmp_path: Path,
    published_at: float,
    observed_at: float,
) -> None:
    health = _health_module()
    database = tmp_path / "ready.db"
    heartbeat = tmp_path / "heartbeat.json"
    _migrate_to_head(database)
    health.write_heartbeat(heartbeat, now=published_at)

    result = health.check_health(
        f"sqlite+aiosqlite:///{database.as_posix()}",
        heartbeat,
        max_age_seconds=60,
        now=observed_at,
    )

    assert result == {"status": "error", "reason": "heartbeat_in_future"}


@pytest.mark.asyncio
async def test_heartbeat_supervisor_removes_readiness_on_clean_shutdown(
    tmp_path: Path,
) -> None:
    health = _health_module()
    heartbeat = tmp_path / "heartbeat.json"
    polling_stopped = asyncio.Event()

    async def polling() -> None:
        await polling_stopped.wait()

    task = asyncio.create_task(
        health.supervise_with_heartbeat(polling(), heartbeat, interval_seconds=0.01)
    )
    for _ in range(100):
        if heartbeat.exists():
            break
        await asyncio.sleep(0.001)
    assert heartbeat.exists()
    assert list(tmp_path.glob(".heartbeat.json.*.tmp")) == []

    polling_stopped.set()
    await asyncio.wait_for(task, timeout=1)

    assert not heartbeat.exists()


@pytest.mark.asyncio
async def test_heartbeat_write_failure_stops_polling(tmp_path: Path) -> None:
    health = _health_module()
    non_directory = tmp_path / "not-a-directory"
    non_directory.write_text("occupied", encoding="utf-8")
    heartbeat = non_directory / "heartbeat.json"
    polling_cancelled = asyncio.Event()

    async def polling() -> None:
        try:
            await asyncio.Event().wait()
        finally:
            polling_cancelled.set()

    with pytest.raises(OSError):
        await health.supervise_with_heartbeat(
            polling(), heartbeat, interval_seconds=0.01
        )

    assert polling_cancelled.is_set()
    assert not heartbeat.exists()
